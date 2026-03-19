"""
AI-assisted expression classifier.

Classifies complex port expressions in Informatica mapping transformations
using the Claude API.

Usage (from async context or asyncio.run()):
    from app.backend.agents.expression_classifier import classify_expressions
    result = await classify_expressions(parse_results)
    # Returns {"MappingName::PortName": "LOOKUP_CHAIN", ...}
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

_LABELS = ["SIMPLE_CALC", "LOOKUP_CHAIN", "CUSTOM_FUNCTION", "SQL_OVERRIDE",
           "REGEX_TRANSFORM", "UNKNOWN"]

_SYSTEM = """You are an Informatica PowerCenter expression classifier.

For each expression provided, classify it into exactly one of these labels:
- SIMPLE_CALC: arithmetic, string concatenation, simple conditionals (IIF, DECODE)
- LOOKUP_CHAIN: calls to LKP: functions or chained lookups
- CUSTOM_FUNCTION: calls to named custom/reusable functions
- SQL_OVERRIDE: raw SQL embedded in an expression
- REGEX_TRANSFORM: uses REG_EXTRACT, REG_REPLACE or similar regex functions
- UNKNOWN: cannot be classified with confidence

Return a JSON object mapping "key" to "label" for every expression given.
Use exactly the keys provided. Output only valid JSON, no markdown."""


async def classify_expressions(
    parse_results: list["MappingParseResult"],
) -> dict[str, str]:
    """
    Classify expressions from all parse results.

    Returns a dict keyed by "MappingName::PortName" → classification label.
    Expressions shorter than 20 chars or containing only simple field refs are skipped.
    """
    # Collect non-trivial expressions
    to_classify: dict[str, str] = {}  # key → expression text
    for pr in parse_results:
        for t in pr.transformations:
            for p in t.ports:
                expr = (p.expression or "").strip()
                if len(expr) < 20:
                    continue
                key = f"{pr.mapping_name}::{p.name}"
                to_classify[key] = expr

    if not to_classify:
        logger.info("Expression classifier: no non-trivial expressions found")
        return {}

    # Batch into chunks of 50
    items = list(to_classify.items())
    batches = [items[i:i + 50] for i in range(0, len(items), 50)]

    client = make_client()
    results: dict[str, str] = {}

    for batch_num, batch in enumerate(batches, 1):
        batch_dict = {k: v for k, v in batch}
        prompt = f"Classify these expressions:\n{json.dumps(batch_dict, indent=2)}"

        try:
            msg = await claude_with_retry(
                lambda: client.messages.create(
                    model=settings.claude_model,
                    max_tokens=1024,
                    system=_SYSTEM,
                    messages=[{"role": "user", "content": prompt}],
                ),
                label=f"expression_classifier batch {batch_num}/{len(batches)}",
            )
            raw = msg.content[0].text.strip()
            parsed = json.loads(raw)
            for k, v in parsed.items():
                if v in _LABELS:
                    results[k] = v
        except json.JSONDecodeError:
            logger.warning("Expression classifier: JSON parse failed on batch %d", batch_num)
        except Exception as exc:
            logger.warning("Expression classifier: batch %d failed: %s", batch_num, exc)

    logger.info("Expression classifier: classified %d/%d expressions", len(results), len(to_classify))
    return results
