"""
Team Chat agent — contextual AI assistant for the project team.

Audience:    All authenticated roles
Route:       POST /api/projects/{job_id}/chat
             GET  /api/projects/{job_id}/chat/history
             DELETE /api/projects/{job_id}/chat

Purpose:
    Allows the migration project team (Tech Leads, Developers, Analysts,
    Managers) to ask questions about the analysis strategy and get
    AI-powered answers grounded in the actual project data.

    The system prompt injects the full strategy context so Claude can answer
    questions like:
      - "Which mappings are HIGH complexity and assigned to nobody?"
      - "What are the biggest risks in the ETL Staging group?"
      - "How many dev-days would the unassigned work take?"
      - "Summarise the duplicate mappings found"

Usage:
    from app.backend.agents.team_chat import chat_turn
    response = await chat_turn(job, history, user_message, username, role)
    # Returns assistant message string
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.backend.agents._client import make_client
from app.backend.agents.retry import claude_with_retry
from app.backend.config import settings

if TYPE_CHECKING:
    from app.backend.models.schemas import AnalysisJob, ChatMessage

logger = logging.getLogger(__name__)

_MAX_CONTEXT_TOKENS = 4096   # ceiling for the assistant reply
_HISTORY_WINDOW    = 20      # last N turns to include in context

# ---------------------------------------------------------------------------
# System prompt builder
# ---------------------------------------------------------------------------

def _build_system_prompt(job: "AnalysisJob") -> str:
    """Inject full project strategy context into the system prompt."""
    strategy = job.strategy
    summary = strategy.summary if strategy else None

    lines: list[str] = [
        "You are an expert migration analyst assistant for the Informatica to "
        "cloud-native migration programme. You have full access to this project's "
        "analysis data and answer questions with precision and clarity. "
        "Always cite specific mapping names, group names, and numbers when relevant. "
        "If you don't know the answer from the provided context, say so rather than guessing.",
        "",
        f"## Project: {job.project_name}",
        f"Status: {job.status.value if hasattr(job.status, 'value') else job.status}",
    ]

    # --- Top-level metrics ---------------------------------------------------
    if summary:
        lines += [
            "",
            "## Strategy Summary",
            f"- Total mappings: {summary.total_mappings}",
            f"- Pattern groups: {summary.pattern_groups}",
            f"- Template candidates: {summary.template_candidates}",
            f"- Unique mappings: {summary.unique_mappings}",
            f"- Scope reduction: {summary.scope_reduction_pct:.1f}%",
            f"- Total estimated effort: {summary.total_estimated_hours:.0f} hours "
              f"(~{summary.total_estimated_hours / 8:.0f} dev-days)",
            f"- Complexity breakdown: {summary.complexity_breakdown}",
            f"- Platform breakdown: {summary.platform_breakdown}",
        ]

    # --- Pattern groups ------------------------------------------------------
    if job.pattern_groups:
        lines += ["", "## Pattern Groups"]
        for pg in job.pattern_groups:
            ai_label = pg.ai_name or pg.group_name or pg.group_id
            ai_desc  = pg.ai_description
            member_count = pg.member_count
            members  = [m for m in pg.members]
            assigned = sum(1 for m in members if m.assignee)
            hours    = sum(m.calibrated_effort_hours or m.estimated_effort_hours
                           for m in members)
            confidences = {m.confidence.value if hasattr(m.confidence, "value") else str(m.confidence)
                           for m in members}

            lines.append(
                f"\n### {ai_label} ({member_count} members, "
                f"{assigned}/{member_count} assigned, ~{hours:.0f}h)"
            )
            if ai_desc:
                lines.append(f"Description: {ai_desc}")
            lines.append(f"Spine signature: {pg.spine_signature}")
            lines.append(f"Confidence levels in group: {', '.join(sorted(confidences))}")

            # Members detail (cap to first 20 to avoid prompt explosion)
            for m in members[:20]:
                assignee = m.assignee or "unassigned"
                band = m.complexity_band.value if hasattr(m.complexity_band, "value") else str(m.complexity_band)
                platform = m.recommended_platform.value if hasattr(m.recommended_platform, "value") else str(m.recommended_platform)
                cal_hours = m.calibrated_effort_hours or m.estimated_effort_hours
                risk_str = (", ".join(m.ai_risk_flags[:3]) if m.ai_risk_flags else "none")
                dup_str = f" [dup of {m.likely_duplicate_of}]" if m.likely_duplicate_of else ""
                lines.append(
                    f"  - {m.mapping_name}: {band}/{platform}, "
                    f"{cal_hours:.0f}h, assignee={assignee}, "
                    f"risks={risk_str}{dup_str}"
                )
            if len(members) > 20:
                lines.append(f"  ... and {len(members) - 20} more members")

    # --- Unique mappings -----------------------------------------------------
    if job.unique_mappings:
        lines += ["", "## Unique Mappings (require individual design)"]
        for um in job.unique_mappings[:30]:
            risk_str = "; ".join(um.risk_flags[:3]) if um.risk_flags else "none"
            lines.append(f"  - {um.mapping_name}: {um.reason or 'no reason'} | risks: {risk_str}")
        if len(job.unique_mappings) > 30:
            lines.append(f"  ... and {len(job.unique_mappings) - 30} more unique mappings")

    # --- Anomaly report ------------------------------------------------------
    if job.anomaly_report:
        lines += ["", "## Anomaly Report (AI-detected statistical outliers)"]
        for entry in job.anomaly_report[:10]:
            atype = entry.get("type", "UNKNOWN")
            severity = entry.get("severity", "")
            desc = entry.get("description", "")
            rec = entry.get("recommendation", "")
            target = entry.get("mapping_name") or entry.get("group_id") or ""
            lines.append(f"  - [{severity}] {atype} on {target}: {desc}")
            if rec:
                lines.append(f"    Recommendation: {rec}")

    # --- Reviewer brief (if generated) --------------------------------------
    if job.reviewer_brief:
        lines += ["", "## AI Reviewer Brief", job.reviewer_brief]

    # --- Strategy narrative (if generated) ----------------------------------
    if job.strategy_narrative:
        lines += ["", "## Executive Narrative", job.strategy_narrative]

    lines += [
        "",
        "---",
        "Answer the user's question using only the data above. "
        "Be specific, cite mapping names and numbers. "
        "If asked about something not in the data, say you don't have that information.",
    ]

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def chat_turn(
    job: "AnalysisJob",
    history: list["ChatMessage"],
    user_message: str,
    username: str = "user",
    role: str = "",
) -> str:
    """
    Run one turn of team chat, returning the assistant's reply as a string.

    Parameters
    ----------
    job:          The AnalysisJob the chat is anchored to.
    history:      Previous ChatMessage objects for this job (oldest first).
                  Only the last _HISTORY_WINDOW items are used.
    user_message: The new user message text.
    username:     Display name for logging / role-aware responses.
    role:         User's role (TECH_LEAD, DEVELOPER, etc.) for context.

    Returns the assistant's reply string, or an error message on failure.
    """
    system_prompt = _build_system_prompt(job)

    # Build conversation history (trim to window)
    window = list(history)[-_HISTORY_WINDOW:]
    messages: list[dict] = []
    for msg in window:
        api_role = "user" if msg.role == "user" else "assistant"
        messages.append({"role": api_role, "content": msg.content})

    # Append role hint to the user message when role is known
    role_hint = f" [You are speaking with {username}, role: {role}]" if role else ""
    messages.append({"role": "user", "content": user_message + role_hint})

    client = make_client()
    try:
        msg = await claude_with_retry(
            lambda: client.messages.create(
                model=settings.claude_model,
                max_tokens=_MAX_CONTEXT_TOKENS,
                system=system_prompt,
                messages=messages,
            ),
            label="team_chat",
        )
        reply = msg.content[0].text.strip()
        logger.info(
            "team_chat: %d-char reply for job '%s' (user: %s)",
            len(reply), job.project_name, username,
        )
        return reply
    except Exception as exc:
        logger.warning("team_chat: Claude call failed: %s", exc)
        return (
            "I'm unable to answer right now due to a technical issue. "
            "Please try again in a moment."
        )
