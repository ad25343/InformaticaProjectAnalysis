"""
AI-generated executive narrative for the migration strategy.

Translates strategy metrics into 2-3 plain-English paragraphs suitable for
the Executive PDF and Portfolio PDF. Written at a Board level — no jargon,
no bullet points, no markdown.

Usage:
    from app.backend.agents.strategy_narrator import generate_strategy_narrative
    narrative = await generate_strategy_narrative(job)
    # Returns plain text (2-3 paragraphs), or "" on failure.
"""
from __future__ import annotations

import collections
import logging
from typing import TYPE_CHECKING

from app.backend.agents._client import make_client
from app.backend.agents.retry import claude_with_retry
from app.backend.config import settings

if TYPE_CHECKING:
    from app.backend.models.schemas import AnalysisJob

logger = logging.getLogger(__name__)

_SYSTEM = (
    "You are a senior programme manager writing an executive summary paragraph for a "
    "Board-level audience. Write 2-3 paragraphs in plain English (no jargon, no bullet "
    "points, no markdown). Paragraph 1: overall health and scope. Paragraph 2: the main "
    "risk or complexity driver. Paragraph 3 (optional): recommendation or next step. "
    "Be direct and specific. Use the numbers provided. Target 80-120 words total."
)

_MAX_TOKENS = 300  # ~120 words fits comfortably; ceiling prevents runaway prose
_MAX_RISK_TYPES = 3


def _build_prompt(job: "AnalysisJob") -> str:
    """Assemble the narrative prompt from job artifacts."""
    strategy = job.strategy
    summary = strategy.summary if strategy else None

    project_name = job.project_name
    analysis_date = job.updated_at or job.created_at or "unknown date"

    # --- Core scope metrics --------------------------------------------------
    total_mappings = summary.total_mappings if summary else len(job.parse_results)
    scope_pct = f"{summary.scope_reduction_pct:.1f}" if summary else "n/a"
    group_count = summary.pattern_groups if summary else len(job.pattern_groups)
    unique_count = summary.unique_mappings if summary else len(job.unique_mappings)

    # --- Complexity breakdown -------------------------------------------------
    complexity = summary.complexity_breakdown if summary else {}
    low_c = complexity.get("LOW", 0)
    med_c = complexity.get("MEDIUM", 0)
    high_c = complexity.get("HIGH", 0)
    total_c = low_c + med_c + high_c or 1  # avoid division by zero

    low_pct = f"{100 * low_c / total_c:.0f}"
    med_pct = f"{100 * med_c / total_c:.0f}"
    high_pct = f"{100 * high_c / total_c:.0f}"

    # --- Platform breakdown --------------------------------------------------
    platform = summary.platform_breakdown if summary else {}
    dbt_n = platform.get("dbt", 0)
    spark_n = platform.get("pyspark", 0)
    python_n = platform.get("python", 0)
    total_p = dbt_n + spark_n + python_n or 1
    dbt_pct = f"{100 * dbt_n / total_p:.0f}"
    spark_pct = f"{100 * spark_n / total_p:.0f}"
    python_pct = f"{100 * python_n / total_p:.0f}"

    # --- Effort and stages ---------------------------------------------------
    total_hours = summary.total_estimated_hours if summary else 0.0
    stage_count = len(strategy.execution_order) if strategy else 0

    # --- Review decision -----------------------------------------------------
    review_line = ""
    if job.review:
        reviewer = job.review.reviewer_name or "unknown reviewer"
        decision = job.review.decision.value if job.review.decision else "n/a"
        review_line = f"Review decision: {decision} by {reviewer}"

    # --- Top AI risk flag types across the estate ----------------------------
    risk_counter: collections.Counter = collections.Counter()
    for pr in job.parse_results:
        for flag in pr.ai_risk_flags:
            category = flag.split(":")[0].strip()
            risk_counter[category] += 1

    top_risks = risk_counter.most_common(_MAX_RISK_TYPES)
    top_risk_str = (
        ", ".join(f"{rtype} ({count} mappings)" for rtype, count in top_risks)
        if top_risks
        else "none detected"
    )

    lines: list[str] = [
        f"Project: {project_name}",
        f"Analysis date: {analysis_date}",
        "",
        f"Total mappings: {total_mappings}",
        f"Scope reduction: {scope_pct}%",
        f"Pattern groups (reusable templates): {group_count}",
        f"Unique mappings (individual designs): {unique_count}",
        "",
        f"Complexity breakdown: LOW {low_c} ({low_pct}%), MEDIUM {med_c} ({med_pct}%), HIGH {high_c} ({high_pct}%)",
        f"Target platform split: dbt {dbt_pct}%, PySpark {spark_pct}%, Python {python_pct}%",
        f"Total estimated effort: {total_hours:.0f} developer-hours",
        f"Execution stages: {stage_count}",
    ]

    if review_line:
        lines.append(review_line)

    lines += [
        "",
        f"Top risk types: {top_risk_str}",
        "",
        (
            "Write a 2-3 paragraph executive narrative in plain text (no markdown, no bullets). "
            "80-120 words total. Be specific — use the numbers above."
        ),
    ]

    return "\n".join(lines)


async def generate_strategy_narrative(job: "AnalysisJob") -> str:
    """
    Generates a 2-3 paragraph executive narrative.
    Returns plain text (not markdown). Returns "" on failure.
    """
    try:
        prompt = _build_prompt(job)
    except Exception as exc:
        logger.warning("strategy_narrator: failed to build prompt: %s", exc)
        return ""

    client = make_client()
    try:
        msg = await claude_with_retry(
            lambda: client.messages.create(
                model=settings.claude_model,
                max_tokens=_MAX_TOKENS,
                system=_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            ),
            label="strategy_narrator",
        )
        narrative = msg.content[0].text.strip()
        logger.info(
            "strategy_narrator: generated %d-char narrative for project '%s'",
            len(narrative),
            job.project_name,
        )
        return narrative
    except Exception as exc:
        logger.warning("strategy_narrator: Claude call failed: %s", exc)
        return ""
