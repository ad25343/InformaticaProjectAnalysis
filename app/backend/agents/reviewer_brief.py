"""
AI-generated reviewer brief for the Tech Lead pre-approval gate.

Synthesises pattern group confidence signals, unique mapping risks, and
anomaly/risk-flag summaries into a concise, action-oriented markdown brief
so the Tech Lead knows exactly what to scrutinise before approving a strategy.

Usage:
    from app.backend.agents.reviewer_brief import generate_reviewer_brief
    brief = await generate_reviewer_brief(job)
    # Returns a markdown string, or "" on failure.
"""
from __future__ import annotations

import collections
import logging
from typing import TYPE_CHECKING

from app.backend.agents._client import make_client
from app.backend.agents.retry import claude_with_retry
from app.backend.config import settings
from app.backend.models.schemas import Confidence

if TYPE_CHECKING:
    from app.backend.models.schemas import AnalysisJob

logger = logging.getLogger(__name__)

_SYSTEM = (
    "You are a migration project analyst. Generate a concise review brief for a Tech Lead "
    "about to approve a migration strategy. Focus on what needs attention. Be specific, not "
    "generic. Format as markdown with 3-5 numbered items. Each item should state the issue, "
    "the specific mapping/group affected, and a recommended action."
)

_MAX_TOKENS = 600  # generous ceiling; ~400 words fits well within this
_MAX_RISK_TYPES = 5
_MAX_UNIQUE_HIGH_RISK = 10  # cap on unique mappings listed in prompt


def _build_prompt(job: "AnalysisJob") -> str:
    """Assemble the synthesis prompt from job artifacts."""
    strategy = job.strategy
    summary = strategy.summary if strategy else None

    # --- Top-level metrics ---------------------------------------------------
    project_name = job.project_name
    total_mappings = summary.total_mappings if summary else len(job.parse_results)
    group_count = len(job.pattern_groups)
    unique_count = len(job.unique_mappings)
    scope_pct = f"{summary.scope_reduction_pct:.1f}" if summary else "n/a"

    lines: list[str] = [
        f"Project: {project_name}",
        f"Total mappings: {total_mappings}",
        f"Pattern groups: {group_count}",
        f"Unique mappings: {unique_count}",
        f"Scope reduction: {scope_pct}%",
        "",
    ]

    # --- Groups with ALL LOW or ALL MEDIUM confidence ------------------------
    weak_groups: list[str] = []
    for pg in job.pattern_groups:
        if not pg.members:
            continue
        confidences = {m.confidence for m in pg.members}
        # ALL LOW or ALL MEDIUM (and not mixed with HIGH)
        if confidences <= {Confidence.LOW} or confidences <= {Confidence.MEDIUM}:
            tier = "ALL LOW" if confidences == {Confidence.LOW} else "ALL MEDIUM"
            group_label = pg.ai_name or pg.group_name or pg.group_id
            weak_groups.append(
                f"  - {group_label} ({tier}, {pg.member_count} members)"
            )

    if weak_groups:
        lines.append("Groups with ALL LOW or ALL MEDIUM confidence (review grouping logic):")
        lines.extend(weak_groups)
        lines.append("")

    # --- LOW-confidence members inside HIGH-confidence groups ----------------
    outlier_members: list[str] = []
    for pg in job.pattern_groups:
        if not pg.members:
            continue
        high_confs = {Confidence.HIGH}
        group_confidences = {m.confidence for m in pg.members}
        # Group has at least one HIGH but also has LOW members
        if Confidence.HIGH in group_confidences and Confidence.LOW in group_confidences:
            group_label = pg.ai_name or pg.group_name or pg.group_id
            low_members = [
                m.mapping_name for m in pg.members if m.confidence == Confidence.LOW
            ]
            for name in low_members:
                outlier_members.append(f"  - {name} (LOW confidence in group: {group_label})")

    if outlier_members:
        lines.append(
            "LOW-confidence members inside HIGH-confidence groups (consider splitting or moving):"
        )
        lines.extend(outlier_members)
        lines.append("")

    # --- Unique mappings with HIGH-risk flags --------------------------------
    high_risk_uniques: list[str] = []
    for um in job.unique_mappings:
        if um.risk_flags:
            flags_str = ", ".join(um.risk_flags)
            high_risk_uniques.append(f"  - {um.mapping_name}: {flags_str}")
            if len(high_risk_uniques) >= _MAX_UNIQUE_HIGH_RISK:
                break

    if high_risk_uniques:
        lines.append("Unique mappings with risk flags (require individual design decisions):")
        lines.extend(high_risk_uniques)
        lines.append("")

    # --- Anomaly report summary ----------------------------------------------
    if job.anomaly_report:
        lines.append("Anomaly report findings (statistical outliers detected by AI):")
        for entry in job.anomaly_report[:5]:
            # anomaly_report is list[dict]; surface whatever keys are present
            mapping = entry.get("mapping", "")
            signals = entry.get("signals") or entry.get("anomalies") or []
            if isinstance(signals, list):
                signals_str = "; ".join(str(s) for s in signals[:3])
            else:
                signals_str = str(signals)
            if mapping:
                lines.append(f"  - {mapping}: {signals_str}")
        lines.append("")

    # --- Top ai_risk_flags across the estate ---------------------------------
    risk_counter: collections.Counter = collections.Counter()
    for pr in job.parse_results:
        for flag in pr.ai_risk_flags:
            # Normalise to the risk category prefix (e.g. "HARDCODED_DATE: ..." → "HARDCODED_DATE")
            category = flag.split(":")[0].strip()
            risk_counter[category] += 1

    if risk_counter:
        top_risks = risk_counter.most_common(_MAX_RISK_TYPES)
        lines.append(
            f"Top {len(top_risks)} risk types across the estate (by mapping count):"
        )
        for risk_type, count in top_risks:
            lines.append(f"  - {risk_type}: {count} mapping(s)")
        lines.append("")

    lines.append(
        "Generate a reviewer brief with 3-5 numbered items. "
        "Max 400 words. Start with: **Review Brief — {project_name}**".format(
            project_name=project_name
        )
    )

    return "\n".join(lines)


async def generate_reviewer_brief(job: "AnalysisJob") -> str:
    """
    Generates a markdown-formatted reviewer brief.
    Returns a string of markdown. Returns "" on failure.
    """
    try:
        prompt = _build_prompt(job)
    except Exception as exc:
        logger.warning("reviewer_brief: failed to build prompt: %s", exc)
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
            label="reviewer_brief",
        )
        brief = msg.content[0].text.strip()
        logger.info(
            "reviewer_brief: generated %d-char brief for project '%s'",
            len(brief),
            job.project_name,
        )
        return brief
    except Exception as exc:
        logger.warning("reviewer_brief: Claude call failed: %s", exc)
        return ""
