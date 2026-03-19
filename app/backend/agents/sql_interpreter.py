"""
AI-assisted SQL interpreter for Source Qualifier transformations.

Extracts structured metadata from custom SQL queries embedded in
Informatica Source Qualifier transformations.

Usage:
    from app.backend.agents.sql_interpreter import interpret_sql_queries
    result = await interpret_sql_queries(parse_results)
    # Returns {"MappingName": {"transformer_name": {...interpretation...}, ...}, ...}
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

_SYSTEM = """You are an expert SQL analyst specialising in Informatica PowerCenter migrations.

For the SQL query provided, extract:
{
  "source_tables": ["list of table names referenced"],
  "join_conditions": ["list of join condition descriptions"],
  "filter_logic": "human-readable description of WHERE clauses",
  "business_intent": "one-sentence description of what this SQL retrieves"
}

Return only valid JSON. If the SQL is empty or trivial, return an empty object {}.
Do not include markdown fences."""


async def interpret_sql_queries(
    parse_results: list["MappingParseResult"],
) -> dict[str, dict]:
    """
    Interpret custom SQL queries in Source Qualifier transformations.

    Returns a dict: {mapping_name: {transformation_name: interpretation_dict}}.
    """
    client = make_client()
    results: dict[str, dict] = {}

    for pr in parse_results:
        mapping_interps: dict[str, dict] = {}
        for t in pr.transformations:
            if t.type != "Source Qualifier":
                continue
            sql = t.sql_query
            if not sql or len(sql.strip()) < 10:
                continue

            prompt = f"Interpret this Source Qualifier SQL from mapping '{pr.mapping_name}':\n\n{sql}"
            try:
                msg = await claude_with_retry(
                    lambda: client.messages.create(
                        model=settings.claude_model,
                        max_tokens=512,
                        system=_SYSTEM,
                        messages=[{"role": "user", "content": prompt}],
                    ),
                    label=f"sql_interpreter {pr.mapping_name}/{t.name}",
                )
                raw = msg.content[0].text.strip()
                parsed = json.loads(raw)
                if parsed:
                    mapping_interps[t.name] = parsed
            except json.JSONDecodeError:
                logger.debug("SQL interpreter: JSON parse failed for %s/%s", pr.mapping_name, t.name)
            except Exception as exc:
                logger.warning("SQL interpreter: failed for %s/%s: %s", pr.mapping_name, t.name, exc)

        if mapping_interps:
            results[pr.mapping_name] = mapping_interps

    logger.info("SQL interpreter: interpreted %d mappings with custom SQL", len(results))
    return results
