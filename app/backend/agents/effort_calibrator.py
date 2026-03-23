"""
AI-assisted effort calibrator.

Refines effort hour estimates beyond the deterministic complexity_band × fixed_hours
formula by having Claude inspect actual transformation content and produce calibrated
estimates with rationale.

Usage:
    from app.backend.agents.effort_calibrator import calibrate_effort
    calibrations = await calibrate_effort(parse_results, pattern_groups)
    # Returns {"MAP_001": (6.5, "Base HIGH=8h, reduced because ...")}
"""
from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from app.backend.agents._client import make_client
from app.backend.agents.retry import claude_with_retry
from app.backend.config import settings

if TYPE_CHECKING:
    from app.backend.models.schemas import MappingParseResult, PatternGroup

logger = logging.getLogger(__name__)

_SYSTEM = """You are an Informatica PowerCenter migration effort estimator.

Given a batch of mapping metrics, produce calibrated effort estimates in hours.
Base ranges by complexity band:
  LOW    → 2–4h
  MEDIUM → 4–8h
  HIGH   → 8–16h

Apply these adjustments:
  Port count > 50:                +2h
  Custom functions present:       +3h per unique custom function
  Cross-DB SQL present:           +4h
  Stored procedures present:      +5h
  All expressions SIMPLE_CALC:    -1h

Return a JSON array — one object per mapping — in exactly this format:
[{"mapping": "MAP_001", "hours": 6.5, "rationale": "one-line explanation"}]
Output only valid JSON, no markdown."""


def _build_mapping_metrics(
    pr: "MappingParseResult",
    member,
) -> dict:
    """Assemble the per-mapping metrics dict sent to Claude."""
    # Port count across all transformations
    port_count = sum(len(t.ports) for t in pr.transformations)

    # Distinct source tables
    source_table_count = len(set(pr.source_table_names))

    # Transformation count
    transformation_count = len(pr.transformations)

    # Expression classification breakdown
    expr_classes = pr.expression_classifications  # {"MAP::Port": "SIMPLE_CALC", ...}
    simple_count = sum(1 for v in expr_classes.values() if v == "SIMPLE_CALC")
    lookup_count = sum(1 for v in expr_classes.values() if v == "LOOKUP_CHAIN")
    custom_fn_count = sum(1 for v in expr_classes.values() if v == "CUSTOM_FUNCTION")

    # Custom SQL: any sql_interpretations present
    has_custom_sql = bool(pr.sql_interpretations)

    # Check table attributes for cross-DB or stored proc signals
    sql_snippets: list[str] = []
    for t in pr.transformations:
        sql = t.sql_query
        if sql:
            sql_snippets.append(sql[:200])

    return {
        "mapping": pr.mapping_name,
        "complexity_band": member.complexity_band.value,
        "current_estimated_hours": member.estimated_effort_hours,
        "port_count": port_count,
        "source_table_count": source_table_count,
        "transformation_count": transformation_count,
        "expression_counts": {
            "SIMPLE_CALC": simple_count,
            "LOOKUP_CHAIN": lookup_count,
            "CUSTOM_FUNCTION": custom_fn_count,
        },
        "has_custom_sql": has_custom_sql,
        "sql_snippets": sql_snippets[:3],  # first 3 to keep payload manageable
    }


async def calibrate_effort(
    parse_results: list["MappingParseResult"],
    pattern_groups: list["PatternGroup"],
) -> dict[str, tuple[float, str]]:
    """
    Returns {mapping_name: (calibrated_hours, rationale_string)}.
    Only returns mappings where calibration differs from the base estimate by >20%.
    """
    # Build a lookup from mapping_name → parse result
    pr_by_name = {pr.mapping_name: pr for pr in parse_results}

    # Collect (pr, member) pairs for all group members
    candidates: list[tuple["MappingParseResult", object]] = []
    for group in pattern_groups:
        for member in group.members:
            pr = pr_by_name.get(member.mapping_name)
            if pr is not None:
                candidates.append((pr, member))

    if not candidates:
        logger.info("Effort calibrator: no candidates found")
        return {}

    # Batch into groups of 15
    batches = [candidates[i:i + 15] for i in range(0, len(candidates), 15)]
    client = make_client()
    results: dict[str, tuple[float, str]] = {}

    for batch_num, batch in enumerate(batches, 1):
        metrics_list = [_build_mapping_metrics(pr, member) for pr, member in batch]
        prompt = (
            f"Calibrate effort for these {len(metrics_list)} mappings:\n"
            f"{json.dumps(metrics_list, indent=2)}"
        )

        try:
            msg = await claude_with_retry(
                lambda: client.messages.create(
                    model=settings.claude_model,
                    max_tokens=1024,
                    system=_SYSTEM,
                    messages=[{"role": "user", "content": prompt}],
                ),
                label=f"effort_calibrator batch {batch_num}/{len(batches)}",
            )
            raw = msg.content[0].text.strip()
            parsed = json.loads(raw)

            for item in parsed:
                mapping_name = item.get("mapping", "")
                calibrated = float(item.get("hours", 0.0))
                rationale = str(item.get("rationale", ""))

                # Find the base estimate for this mapping
                base_hours: float = 0.0
                for pr, member in batch:
                    if pr.mapping_name == mapping_name:
                        base_hours = member.estimated_effort_hours
                        break

                # Only record if calibration differs from base by >20%
                if base_hours > 0:
                    pct_diff = abs(calibrated - base_hours) / base_hours
                    if pct_diff <= 0.20:
                        logger.debug(
                            "Effort calibrator: %s — change %.0f%% ≤20%%, skipping",
                            mapping_name, pct_diff * 100,
                        )
                        continue

                if mapping_name and calibrated > 0:
                    results[mapping_name] = (calibrated, rationale)
                    logger.debug(
                        "Effort calibrator: %s → %.1fh (%s)",
                        mapping_name, calibrated, rationale[:60],
                    )

        except json.JSONDecodeError:
            logger.warning(
                "Effort calibrator: JSON parse failed on batch %d", batch_num
            )
        except Exception as exc:
            logger.warning(
                "Effort calibrator: batch %d failed: %s", batch_num, exc
            )

    logger.info(
        "Effort calibrator: calibrated %d/%d mappings (>20%% change)",
        len(results), len(candidates),
    )
    return results
