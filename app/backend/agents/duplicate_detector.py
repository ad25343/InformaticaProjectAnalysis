"""
AI-assisted duplicate mapping detector.

Detects semantically equivalent mappings that structural spine comparison misses.
Informatica estates commonly have copy-paste evolution (MAP_REVENUE_V1,
MAP_REVENUE_V2) that perform the same business logic under a different name.

Strategy:
  1. Compute a structural fingerprint per mapping: sorted sources + sorted targets
     + sorted transformation types.
  2. Group mappings sharing the same fingerprint — these are structural candidates.
  3. For each candidate group (>1 member) ask Claude whether the mappings are
     semantically equivalent (same business logic, only name/version differs).
  4. Return confirmed pairs with HIGH or MEDIUM confidence.

Usage:
    from app.backend.agents.duplicate_detector import detect_duplicates
    dupes = await detect_duplicates(parse_results)
    # Returns {"MAP_REVENUE_V2": "MAP_REVENUE_V1", ...}
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from typing import TYPE_CHECKING

from app.backend.agents._client import make_client
from app.backend.agents.retry import claude_with_retry
from app.backend.config import settings

if TYPE_CHECKING:
    from app.backend.models.schemas import MappingParseResult

logger = logging.getLogger(__name__)

_SYSTEM = """You are an Informatica PowerCenter migration analyst.

You will be given a group of mappings that share identical structural fingerprints
(same source tables, target tables, and transformation types). Determine whether
any of them are semantically equivalent — i.e., they perform the same business
logic and only differ in name or version number.

For each confirmed duplicate pair, identify which is the "original" (e.g. the
earlier version, simpler name, or the one other mappings reference) and which is
the "duplicate".

Return a JSON array in exactly this format:
[{"original": "MAP_REVENUE_V1", "duplicate": "MAP_REVENUE_V2", "confidence": "HIGH", "reason": "one-sentence explanation"}]

confidence must be HIGH, MEDIUM, or LOW.
Only include pairs you are confident about (HIGH or MEDIUM).
If no duplicates exist, return an empty array: []
Output only valid JSON, no markdown."""


def _structural_fingerprint(pr: "MappingParseResult") -> str:
    """
    A hashable string capturing source tables, target tables, and transformation
    types — sorted so that ordering differences do not create false negatives.
    """
    sources = "|".join(sorted(pr.source_table_names))
    targets = "|".join(sorted(pr.target_table_names))
    trans = "|".join(sorted(pr.transformation_types))
    return f"{sources}::{targets}::{trans}"


def _summarise_for_claude(pr: "MappingParseResult") -> dict:
    """Build a compact representation of a mapping to send to Claude."""
    # Collect SQL snippets from Source Qualifier / Expression table attributes
    sql_snippets: list[str] = []
    for t in pr.transformations:
        sql = t.sql_query
        if sql:
            sql_snippets.append(sql[:300])

    return {
        "mapping": pr.mapping_name,
        "source_tables": pr.source_table_names,
        "target_tables": pr.target_table_names,
        "transformation_types": pr.transformation_types,
        "sql_snippets": sql_snippets[:3],
    }


async def detect_duplicates(
    parse_results: list["MappingParseResult"],
) -> dict[str, str]:
    """
    Returns {mapping_name: likely_duplicate_of_mapping_name}.
    Only returns confirmed duplicate pairs (not all mappings).
    Symmetric: only includes one direction (the "copy" points to the "original").
    """
    if not parse_results:
        return {}

    # Step 1 — group by structural fingerprint
    fingerprint_groups: dict[str, list["MappingParseResult"]] = defaultdict(list)
    for pr in parse_results:
        fp = _structural_fingerprint(pr)
        fingerprint_groups[fp].append(pr)

    # Step 2 — keep only groups with more than one member (candidate duplicates)
    candidate_groups = [
        group for group in fingerprint_groups.values() if len(group) > 1
    ]

    if not candidate_groups:
        logger.info("Duplicate detector: no structural fingerprint collisions found")
        return {}

    logger.info(
        "Duplicate detector: %d candidate groups with matching fingerprints",
        len(candidate_groups),
    )

    client = make_client()
    duplicates: dict[str, str] = {}

    for group_idx, group in enumerate(candidate_groups, 1):
        summaries = [_summarise_for_claude(pr) for pr in group]
        prompt = (
            f"These {len(summaries)} mappings share identical structural fingerprints. "
            f"Identify any semantically equivalent (duplicate) pairs:\n"
            f"{json.dumps(summaries, indent=2)}"
        )

        try:
            msg = await claude_with_retry(
                lambda: client.messages.create(
                    model=settings.claude_model,
                    max_tokens=512,
                    system=_SYSTEM,
                    messages=[{"role": "user", "content": prompt}],
                ),
                label=f"duplicate_detector group {group_idx}/{len(candidate_groups)}",
            )
            raw = msg.content[0].text.strip()
            parsed = json.loads(raw)

            for item in parsed:
                confidence = item.get("confidence", "LOW").upper()
                if confidence not in ("HIGH", "MEDIUM"):
                    continue

                original = item.get("original", "")
                duplicate = item.get("duplicate", "")
                reason = item.get("reason", "")

                if not original or not duplicate or original == duplicate:
                    continue

                duplicates[duplicate] = original
                logger.debug(
                    "Duplicate detector: %s → %s (%s confidence): %s",
                    duplicate, original, confidence, reason[:80],
                )

        except json.JSONDecodeError:
            logger.warning(
                "Duplicate detector: JSON parse failed for group %d", group_idx
            )
        except Exception as exc:
            logger.warning(
                "Duplicate detector: group %d failed: %s", group_idx, exc
            )

    logger.info(
        "Duplicate detector: identified %d duplicate mapping(s)", len(duplicates)
    )
    return duplicates
