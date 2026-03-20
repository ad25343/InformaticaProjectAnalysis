"""
Hybrid anomaly detector — deterministic checks + AI interpretation.

Identifies statistical outliers and logical inconsistencies in pattern groups
that suggest grouping errors or data quality issues.

Most detection runs as pure Python (fast, zero API cost).  Claude is only
invoked for contextual interpretation of the suspicious cases that deterministic
rules flag but cannot explain.

Usage:
    from app.backend.agents.anomaly_detector import detect_anomalies
    anomalies = await detect_anomalies(pattern_groups, parse_results)
    # Returns a list of anomaly dicts
"""
from __future__ import annotations

import json
import logging
import re
from statistics import mean
from typing import TYPE_CHECKING

from app.backend.agents._client import make_client
from app.backend.agents.retry import claude_with_retry
from app.backend.config import settings

if TYPE_CHECKING:
    from app.backend.models.schemas import MappingParseResult, PatternGroup

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Anomaly type constants
# ---------------------------------------------------------------------------

_TYPE_ALL_LOW_CONFIDENCE = "ALL_LOW_CONFIDENCE_GROUP"
_TYPE_ALL_MEDIUM_CONFIDENCE = "ALL_MEDIUM_CONFIDENCE_GROUP"
_TYPE_EFFORT_OUTLIER = "EFFORT_OUTLIER"
_TYPE_SINGLE_MEMBER = "SINGLE_MEMBER_GROUP"
_TYPE_HIGH_MEMBER_COUNT = "HIGH_MEMBER_COUNT"
_TYPE_SUSPICIOUS_MEMBER = "SUSPICIOUS_MEMBER"
_TYPE_NAMING_INCONSISTENCY = "NAMING_INCONSISTENCY"

# ---------------------------------------------------------------------------
# System prompt for Claude-assisted checks
# ---------------------------------------------------------------------------

_SYSTEM = """You are an Informatica PowerCenter migration analyst reviewing pattern groups for anomalies.

You will be given a list of suspicious cases. For each case, explain why the mapping
or group looks anomalous and provide a concrete recommendation for what the analyst
should do about it.

Return a JSON array with one object per case, in exactly this format:
[{
  "case_id": "<the case_id provided>",
  "description": "one or two sentences explaining the anomaly",
  "recommendation": "concrete action the analyst should take"
}]
Output only valid JSON, no markdown."""

# ---------------------------------------------------------------------------
# Helper: infer source system prefix from mapping name
# ---------------------------------------------------------------------------

_SOURCE_SYSTEM_PREFIXES = re.compile(
    r"^(ORACLE|ORA|SQLSERVER|SQL|MSSQL|MYSQL|PG|POSTGRES|SAP|DB2|SYBASE|TERADATA|NETEZZA|SNOWFLAKE|REDSHIFT)",
    re.IGNORECASE,
)


def _detect_source_system(name: str) -> str | None:
    """Return a normalised source-system token from a mapping name, or None."""
    m = _SOURCE_SYSTEM_PREFIXES.match(name.replace("-", "_").replace(".", "_"))
    if m:
        return m.group(1).upper()
    return None


# ---------------------------------------------------------------------------
# Deterministic checks
# ---------------------------------------------------------------------------

def _run_deterministic_checks(
    pattern_groups: list["PatternGroup"],
) -> tuple[list[dict], list[dict]]:
    """
    Run all deterministic anomaly checks.

    Returns:
        (confirmed_anomalies, suspicious_cases_for_claude)

    suspicious_cases_for_claude: list of dicts with keys:
        case_id, anomaly_type, group_id, mapping_name, context
    """
    from app.backend.models.schemas import Confidence

    confirmed: list[dict] = []
    suspicious: list[dict] = []

    for group in pattern_groups:
        members = group.members
        if not members:
            continue

        member_count = len(members)
        confidences = [m.confidence for m in members]

        # 1. ALL_LOW_CONFIDENCE_GROUP
        if all(c == Confidence.LOW for c in confidences):
            confirmed.append({
                "type": _TYPE_ALL_LOW_CONFIDENCE,
                "severity": "HIGH",
                "group_id": group.group_id,
                "mapping_name": None,
                "description": (
                    f"Group '{group.group_name}' ({member_count} members) has ALL members "
                    f"classified as LOW confidence — the entire group may be misclassified."
                ),
                "recommendation": (
                    "Review group spine signature and consider dissolving the group; "
                    "each mapping may need individual treatment."
                ),
            })

        # 2. ALL_MEDIUM_CONFIDENCE_GROUP
        elif all(c == Confidence.MEDIUM for c in confidences):
            confirmed.append({
                "type": _TYPE_ALL_MEDIUM_CONFIDENCE,
                "severity": "MEDIUM",
                "group_id": group.group_id,
                "mapping_name": None,
                "description": (
                    f"Group '{group.group_name}' ({member_count} members) has ALL members "
                    f"at MEDIUM confidence — grouping criteria may be too loose."
                ),
                "recommendation": (
                    "Tighten the spine signature or split into sub-groups by "
                    "transformation detail."
                ),
            })

        # 3. EFFORT_OUTLIER — member with estimated hours > 2× group average
        effort_values = [m.estimated_effort_hours for m in members if m.estimated_effort_hours > 0]
        if len(effort_values) >= 2:
            group_avg = mean(effort_values)
            for member in members:
                if member.estimated_effort_hours > 2 * group_avg:
                    confirmed.append({
                        "type": _TYPE_EFFORT_OUTLIER,
                        "severity": "MEDIUM",
                        "group_id": group.group_id,
                        "mapping_name": member.mapping_name,
                        "description": (
                            f"Mapping '{member.mapping_name}' has estimated effort "
                            f"{member.estimated_effort_hours:.1f}h — more than 2× the group "
                            f"average of {group_avg:.1f}h."
                        ),
                        "recommendation": (
                            "Verify complexity classification; consider moving to a higher "
                            "complexity group or treating as a unique mapping."
                        ),
                    })

        # 4. SINGLE_MEMBER_GROUP
        if member_count == 1:
            confirmed.append({
                "type": _TYPE_SINGLE_MEMBER,
                "severity": "LOW",
                "group_id": group.group_id,
                "mapping_name": members[0].mapping_name,
                "description": (
                    f"Group '{group.group_name}' contains only 1 member "
                    f"('{members[0].mapping_name}'). Single-member groups may belong "
                    f"in unique_mappings rather than a pattern group."
                ),
                "recommendation": (
                    "Evaluate whether this mapping should be reclassified as a "
                    "UniqueMapping."
                ),
            })

        # 5. HIGH_MEMBER_COUNT
        if member_count > 30:
            confirmed.append({
                "type": _TYPE_HIGH_MEMBER_COUNT,
                "severity": "MEDIUM",
                "group_id": group.group_id,
                "mapping_name": None,
                "description": (
                    f"Group '{group.group_name}' has {member_count} members — likely "
                    f"an overly broad grouping that may obscure meaningful sub-patterns."
                ),
                "recommendation": (
                    "Consider splitting by complexity band or transformation sub-type "
                    "to create more actionable sub-groups."
                ),
            })

        # 6. SUSPICIOUS_MEMBER — LOW confidence in a predominantly HIGH confidence group
        high_count = confidences.count(Confidence.HIGH)
        if member_count >= 3 and high_count / member_count >= 0.6:
            for member in members:
                if member.confidence == Confidence.LOW:
                    case_id = f"suspicious_{group.group_id}_{member.mapping_name}"
                    suspicious.append({
                        "case_id": case_id,
                        "anomaly_type": _TYPE_SUSPICIOUS_MEMBER,
                        "group_id": group.group_id,
                        "mapping_name": member.mapping_name,
                        "context": {
                            "group_name": group.group_name,
                            "spine_signature": group.spine_signature,
                            "member_confidence": member.confidence.value,
                            "group_high_confidence_pct": round(high_count / member_count * 100),
                            "variation_notes": member.variation_notes or "",
                        },
                    })

        # 7. NAMING_INCONSISTENCY — members suggesting different source systems
        source_systems = set()
        for member in members:
            sys_token = _detect_source_system(member.mapping_name)
            if sys_token:
                source_systems.add(sys_token)
        if len(source_systems) >= 2:
            case_id = f"naming_{group.group_id}"
            suspicious.append({
                "case_id": case_id,
                "anomaly_type": _TYPE_NAMING_INCONSISTENCY,
                "group_id": group.group_id,
                "mapping_name": None,
                "context": {
                    "group_name": group.group_name,
                    "detected_source_systems": sorted(source_systems),
                    "member_names": [m.mapping_name for m in members],
                },
            })

    return confirmed, suspicious


# ---------------------------------------------------------------------------
# Claude-assisted interpretation
# ---------------------------------------------------------------------------

async def _interpret_suspicious_cases(
    suspicious: list[dict],
    client,
) -> list[dict]:
    """
    Send suspicious cases to Claude in batches of 20 and convert responses
    into anomaly dicts.  Returns an empty list on any failure.
    """
    if not suspicious:
        return []

    _SEVERITY_BY_TYPE = {
        _TYPE_SUSPICIOUS_MEMBER: "MEDIUM",
        _TYPE_NAMING_INCONSISTENCY: "HIGH",
    }

    batches = [suspicious[i:i + 20] for i in range(0, len(suspicious), 20)]
    ai_anomalies: list[dict] = []

    for batch_num, batch in enumerate(batches, 1):
        prompt = (
            f"Analyse these {len(batch)} suspicious cases and explain each anomaly:\n"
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
                label=f"anomaly_detector batch {batch_num}/{len(batches)}",
            )
            raw = msg.content[0].text.strip()
            parsed = json.loads(raw)

            # Build a lookup from case_id → original suspicious case
            case_lookup = {c["case_id"]: c for c in batch}

            for item in parsed:
                case_id = item.get("case_id", "")
                original = case_lookup.get(case_id)
                if original is None:
                    continue

                anomaly_type = original.get("anomaly_type", "UNKNOWN")
                ai_anomalies.append({
                    "type": anomaly_type,
                    "severity": _SEVERITY_BY_TYPE.get(anomaly_type, "MEDIUM"),
                    "group_id": original.get("group_id"),
                    "mapping_name": original.get("mapping_name"),
                    "description": item.get("description", ""),
                    "recommendation": item.get("recommendation", ""),
                })

        except json.JSONDecodeError:
            logger.warning(
                "Anomaly detector: JSON parse failed on Claude batch %d", batch_num
            )
        except Exception as exc:
            logger.warning(
                "Anomaly detector: Claude batch %d failed: %s", batch_num, exc
            )

    return ai_anomalies


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

async def detect_anomalies(
    pattern_groups: list["PatternGroup"],
    parse_results: list["MappingParseResult"],
) -> list[dict]:
    """
    Returns a list of anomaly dicts:
    {
        "type": str,           # OUTLIER_EFFORT | SUSPICIOUS_MEMBER | ALL_MEDIUM_CONFIDENCE | ...
        "severity": str,       # HIGH | MEDIUM | LOW
        "group_id": str | None,
        "mapping_name": str | None,
        "description": str,
        "recommendation": str
    }
    """
    try:
        # Step 1 — fast deterministic checks (no API cost)
        confirmed, suspicious = _run_deterministic_checks(pattern_groups)
        logger.info(
            "Anomaly detector: %d confirmed anomalies from deterministic checks; "
            "%d cases queued for Claude",
            len(confirmed), len(suspicious),
        )

        # Step 2 — Claude interprets the ambiguous cases
        client = make_client()
        ai_anomalies = await _interpret_suspicious_cases(suspicious, client)
        logger.info(
            "Anomaly detector: Claude returned %d AI-interpreted anomalies",
            len(ai_anomalies),
        )

        all_anomalies = confirmed + ai_anomalies
        logger.info("Anomaly detector: total %d anomalies", len(all_anomalies))
        return all_anomalies

    except Exception as exc:
        # Non-fatal: log and return empty list so the pipeline continues
        logger.exception("Anomaly detector: unexpected error — %s", exc)
        return []
