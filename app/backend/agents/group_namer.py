"""
AI-assisted pattern group namer.

Generates human-readable business names and one-sentence descriptions for
pattern groups. Replaces generic "Pattern_Group_N" or spine-slug names with
meaningful business context inferred from field names, source/target table
names, and transformation types.

Usage (from async context or asyncio.run()):
    from app.backend.agents.group_namer import name_groups
    result = await name_groups(pattern_groups, parse_results)
    # Returns {"pg1": ("Revenue Aggregation by Period", "Aggregates ..."), ...}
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

_SYSTEM = """You are an expert Informatica-to-modern-platform migration analyst.

For each pattern group provided, generate:
1. A concise business name (2–5 words) that captures what the group DOES, not how it is built.
2. A single sentence description explaining the business purpose of mappings in this group.

Guidelines:
- Infer meaning from source/target table names and transformation spine.
- Use domain vocabulary — "Revenue", "Customer", "Transaction", "Dimension", "Fact", "Staging".
- Names should read like deliverable titles, not system identifiers.
- Do NOT include generic words like "Mapping", "ETL", or "Pipeline" in the name.

Examples of good names by spine and tables:
- SQ>EXPR>AGG>TGT, source FACT_REVENUE          → "Revenue Aggregation by Period"
- SQ>LKP>EXPR>TGT, source CUSTOMER, target DIM  → "Customer Dimension Lookup Load"
- SQ>EXPR>TGT, source TRANSACTION               → "Transaction Staging Load"
- SQ>LKP>EXPR>AGG>TGT, source ORDER             → "Order Summary Aggregation"
- SQ>EXPR>TGT, source EMPLOYEE, target DIM      → "Employee Dimension Load"
- SQ>EXPR>TGT (no recognisable domain context)  → use spine shape + member count clue

Return a JSON array with one object per group:
[
  {
    "group_id": "<group_id>",
    "name": "<2–5 word business name>",
    "description": "<One sentence describing the business purpose of this group.>"
  }
]

Output only valid JSON — no markdown, no commentary."""

_BATCH_SIZE = 10
_MAX_MEMBERS_PER_GROUP = 5


def _build_group_payload(
    group: "PatternGroup",
    parse_map: dict[str, "MappingParseResult"],
) -> dict:
    """Build the payload Claude needs to name one pattern group."""
    member_names = [m.mapping_name for m in group.members[:_MAX_MEMBERS_PER_GROUP]]

    member_details: list[dict] = []
    for name in member_names:
        pr = parse_map.get(name)
        if pr is None:
            member_details.append({"mapping": name})
            continue
        member_details.append({
            "mapping": name,
            "sources": pr.source_table_names,
            "targets": pr.target_table_names,
            "transformation_types": pr.transformation_types,
        })

    payload: dict = {
        "group_id": group.group_id,
        "current_name": group.group_name,
        "spine_signature": group.spine_signature,
        "member_count": group.member_count,
        "members": member_details,
    }
    if group.template_hints:
        payload["template_hints"] = group.template_hints

    return payload


async def name_groups(
    pattern_groups: list["PatternGroup"],
    parse_results: list["MappingParseResult"],
) -> dict[str, tuple[str, str]]:
    """
    Returns {group_id: (ai_name, ai_description)} for all groups.

    ai_name: 2-5 word business name (e.g., "Revenue Aggregation by Account")
    ai_description: one sentence explaining what this group does
    """
    if not pattern_groups:
        logger.info("Group namer: no pattern groups to name")
        return {}

    # Build a lookup for fast parse_result access by mapping name
    parse_map: dict[str, "MappingParseResult"] = {
        pr.mapping_name: pr for pr in parse_results
    }

    payloads = [_build_group_payload(g, parse_map) for g in pattern_groups]

    # Batch into chunks of _BATCH_SIZE groups per call
    batches = [payloads[i:i + _BATCH_SIZE] for i in range(0, len(payloads), _BATCH_SIZE)]

    client = make_client()
    results: dict[str, tuple[str, str]] = {}

    for batch_num, batch in enumerate(batches, 1):
        prompt = (
            f"Generate business names and descriptions for these {len(batch)} pattern groups:\n"
            f"{json.dumps(batch, indent=2)}"
        )

        try:
            msg = await claude_with_retry(
                lambda: client.messages.create(
                    model=settings.claude_model,
                    max_tokens=1024,
                    system=_SYSTEM,
                    messages=[{"role": "user", "content": prompt}],
                ),
                label=f"group_namer batch {batch_num}/{len(batches)}",
            )
            raw = msg.content[0].text.strip()
            parsed = json.loads(raw)

            for entry in parsed:
                group_id = entry.get("group_id", "")
                name = entry.get("name", "").strip()
                description = entry.get("description", "").strip()
                if group_id and name:
                    results[group_id] = (name, description)

        except json.JSONDecodeError:
            logger.warning(
                "Group namer: JSON parse failed on batch %d/%d",
                batch_num, len(batches),
            )
        except Exception as exc:
            logger.warning(
                "Group namer: batch %d/%d failed: %s",
                batch_num, len(batches), exc,
            )

    logger.info(
        "Group namer: named %d/%d groups",
        len(results), len(pattern_groups),
    )
    return results
