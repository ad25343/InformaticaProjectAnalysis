"""
AI-assisted semantic risk analyst.

Detects migration risks in Informatica mappings by reading transformation
expressions and SQL content — going beyond deterministic pattern-matched
risk_flags to find semantic hazards that require human attention.

Usage (from async context or asyncio.run()):
    from app.backend.agents.risk_analyst import analyse_risks
    result = await analyse_risks(parse_results)
    # Returns {"MappingName": ["HARDCODED_DATE: found '2020-01-01' in filter", ...], ...}
    # Only mappings with detected risks are included in the returned dict.
"""
from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from app.backend.agents._client import make_client
from app.backend.agents.retry import claude_with_retry
from app.backend.config import settings

if TYPE_CHECKING:
    from app.backend.models.schemas import MappingParseResult

logger = logging.getLogger(__name__)

_SYSTEM = """You are an expert Informatica PowerCenter migration risk analyst.

For each mapping provided, analyse the transformation expressions and SQL to detect
semantic migration risks. Return ONLY risks that are genuinely present in the content.

Risk categories to detect:
- HARDCODED_DATE: date or year literals embedded in expressions or SQL
  (e.g., '2019-01-01', fiscal_year=2023, DATEADD(day, 0, '2020-06-30'))
- STORED_PROCEDURE: SQL contains EXEC, EXECUTE, or stored procedure calls
- CROSS_DB_REFERENCE: SQL references tables using three-part names
  (database.schema.table or catalog.schema.table notation)
- NULL_UNSAFE: expressions that operate on nullable-looking ports without
  any null guard (no IIF, ISNULL, NVL, COALESCE wrapping the port reference)
- FISCAL_LOGIC: hardcoded fiscal period boundaries, quarter-start offsets,
  or fiscal year cutoff dates baked into filter or expression logic
- CUSTOM_FUNCTION_DEPENDENCY: calls to named custom or reusable functions
  that must be separately migrated before this mapping can run
- DYNAMIC_SQL: SQL built by string concatenation — e.g., using || or +
  to compose a query string dynamically
- SEQUENCE_DEPENDENCY: uses NEXTVAL, a sequence generator transformation,
  or any sequence-based surrogate key generation that requires
  platform-specific handling on the target platform

For each mapping that has at least one risk, return an entry. Omit mappings
with no detected risks entirely.

Return a JSON array of objects with this exact structure:
[
  {
    "mapping": "<mapping_name>",
    "risks": [
      "<RISK_CATEGORY>: <brief description of where/what was found>",
      ...
    ]
  }
]

Output only valid JSON — no markdown, no commentary."""

_BATCH_SIZE = 20
_MAX_EXPRESSIONS_PER_MAPPING = 5
_MAX_EXPR_CHARS = 500
_MAX_SQL_CHARS = 300


def _build_mapping_payload(pr: "MappingParseResult") -> dict:
    """Extract the fields Claude needs to assess risk for one mapping."""
    # Collect expressions from ports across all transformations
    expressions: list[str] = []
    sql_snippets: list[str] = []

    for t in pr.transformations:
        # Gather SQL overrides from Source Qualifier table attributes
        if t.type == "Source Qualifier":
            sq = t.sql_query
            if sq:
                sql_snippets.append(sq[:_MAX_SQL_CHARS])

        # Gather port expressions (skip trivially short ones)
        for p in t.ports:
            expr = (p.expression or "").strip()
            if len(expr) >= 10:
                expressions.append(expr[:_MAX_EXPR_CHARS])
            if len(expressions) >= _MAX_EXPRESSIONS_PER_MAPPING:
                break

        if len(expressions) >= _MAX_EXPRESSIONS_PER_MAPPING:
            break

    payload: dict = {
        "mapping": pr.mapping_name,
        "transformation_types": pr.transformation_types,
    }
    if expressions:
        payload["expressions"] = expressions
    if sql_snippets:
        payload["sql"] = sql_snippets
    return payload


async def analyse_risks(
    parse_results: list["MappingParseResult"],
) -> dict[str, list[str]]:
    """
    Returns {mapping_name: [risk_description, ...]} for all mappings with detected risks.
    Only returns mappings where risks were found (empty dict = no risks detected).
    """
    if not parse_results:
        logger.info("Risk analyst: no parse results to analyse")
        return {}

    # Build per-mapping payloads
    payloads = [_build_mapping_payload(pr) for pr in parse_results]

    # Skip mappings with no expressions or SQL — nothing for Claude to analyse
    payloads = [p for p in payloads if p.get("expressions") or p.get("sql")]

    if not payloads:
        logger.info("Risk analyst: no expressions or SQL found across all mappings")
        return {}

    # Batch into chunks of _BATCH_SIZE mappings per call
    batches = [payloads[i:i + _BATCH_SIZE] for i in range(0, len(payloads), _BATCH_SIZE)]

    client = make_client()
    results: dict[str, list[str]] = {}

    for batch_num, batch in enumerate(batches, 1):
        prompt = (
            f"Analyse these {len(batch)} mappings for migration risks:\n"
            f"{json.dumps(batch, indent=2)}"
        )

        try:
            msg = await claude_with_retry(
                lambda: client.messages.create(
                    model=settings.claude_model,
                    max_tokens=2048,
                    system=_SYSTEM,
                    messages=[{"role": "user", "content": prompt}],
                ),
                label=f"risk_analyst batch {batch_num}/{len(batches)}",
            )
            raw = msg.content[0].text.strip()
            parsed = json.loads(raw)

            for entry in parsed:
                mapping_name = entry.get("mapping", "")
                risks = entry.get("risks", [])
                if mapping_name and isinstance(risks, list) and risks:
                    results[mapping_name] = [str(r) for r in risks]

        except json.JSONDecodeError:
            logger.warning(
                "Risk analyst: JSON parse failed on batch %d/%d",
                batch_num, len(batches),
            )
        except Exception as exc:
            logger.warning(
                "Risk analyst: batch %d/%d failed: %s",
                batch_num, len(batches), exc,
            )

    logger.info(
        "Risk analyst: detected risks in %d/%d mappings analysed",
        len(results), len(payloads),
    )
    return results
