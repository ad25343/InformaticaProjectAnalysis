"""
AI-assisted confidence score refiner.

Re-scores MEDIUM and LOW confidence group members using Claude to provide
a second opinion on whether each mapping genuinely fits its pattern group.

Usage:
    from app.backend.agents.confidence_refiner import refine_confidence
    refined_groups = await refine_confidence(pattern_groups, parse_results)
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.backend.agents._client import make_client
from app.backend.agents.retry import claude_with_retry
from app.backend.config import settings

if TYPE_CHECKING:
    from app.backend.models.schemas import MappingParseResult, PatternGroup

logger = logging.getLogger(__name__)

_SYSTEM = """You are an Informatica PowerCenter migration analyst reviewing pattern group assignments.

Given a pattern group's spine signature and a mapping's transformation types, assess whether
the mapping belongs in the group. Reply with exactly one of: HIGH, MEDIUM, LOW
followed by a brief reason (one sentence).

Format:
CONFIDENCE: <HIGH|MEDIUM|LOW>
REASON: <one sentence>"""


async def refine_confidence(
    pattern_groups: list["PatternGroup"],
    parse_results: list["MappingParseResult"],
) -> list["PatternGroup"]:
    """
    Re-score MEDIUM/LOW confidence group members using Claude.
    Returns the same list with updated confidence values (mutated in-place).
    """
    from app.backend.models.schemas import Confidence

    pr_by_name = {pr.mapping_name: pr for pr in parse_results}
    client = make_client()
    refined = 0

    for group in pattern_groups:
        ambiguous = [m for m in group.members if m.confidence in (Confidence.MEDIUM, Confidence.LOW)]
        for member in ambiguous:
            pr = pr_by_name.get(member.mapping_name)
            if pr is None:
                continue
            trans_types = " → ".join(pr.transformation_types) or "unknown"
            prompt = (
                f"Group spine: {group.spine_signature}\n"
                f"Group name: {group.group_name}\n"
                f"Mapping: {member.mapping_name}\n"
                f"Transformation types: {trans_types}\n"
                f"Current confidence: {member.confidence.value}\n\n"
                f"Does this mapping genuinely belong in this group?"
            )
            try:
                msg = await claude_with_retry(
                    lambda: client.messages.create(
                        model=settings.claude_model,
                        max_tokens=128,
                        system=_SYSTEM,
                        messages=[{"role": "user", "content": prompt}],
                    ),
                    label=f"confidence_refiner {member.mapping_name}",
                )
                text = msg.content[0].text.strip()
                # Parse response
                new_conf = None
                for line in text.splitlines():
                    if line.startswith("CONFIDENCE:"):
                        val = line.split(":", 1)[1].strip().upper()
                        if val in ("HIGH", "MEDIUM", "LOW"):
                            new_conf = Confidence(val)
                if new_conf and new_conf != member.confidence:
                    logger.debug(
                        "Refined %s in %s: %s → %s",
                        member.mapping_name, group.group_name,
                        member.confidence.value, new_conf.value,
                    )
                    member.confidence = new_conf
                    refined += 1
            except Exception as exc:
                logger.debug("Confidence refiner: failed for %s: %s", member.mapping_name, exc)

    logger.info("Confidence refiner: updated %d member scores", refined)
    return pattern_groups
