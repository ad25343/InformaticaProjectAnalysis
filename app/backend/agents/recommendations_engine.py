"""
Pre-Migration Recommendations Engine.

Analyses the completed job state and produces actionable recommendations
for improvements the client should make to their Informatica estate
BEFORE conversion — to get the cleanest, most cost-effective migration.

Recommendations are split into:
  1. Deterministic rules  — derived from existing risk flags, graph, complexity
  2. AI-powered insights  — Claude reviews the full picture and adds strategic advice

Each recommendation has:
  - id             : unique slug
  - category       : CONSOLIDATION | PARAMETERIZATION | ERROR_HANDLING |
                     ARCHITECTURE | COMPLEXITY | RETIREMENT | STANDARDS
  - priority       : HIGH | MEDIUM | LOW
  - title          : short action title
  - description    : 2-3 sentence explanation of the problem + fix
  - affected       : list of mapping names (or group names) involved
  - estimated_impact: plain-English savings/benefit string
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from typing import TYPE_CHECKING

from app.backend.agents._client import make_client
from app.backend.agents.retry import claude_with_retry
from app.backend.config import settings

if TYPE_CHECKING:
    from app.backend.models.schemas import AnalysisJob

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Deterministic rules
# ---------------------------------------------------------------------------

def _deterministic(job: "AnalysisJob") -> list[dict]:
    recs: list[dict] = []
    spines = job.spines or []
    groups = job.pattern_groups or []
    unique = job.unique_mappings or []
    graph = job.project_graph
    strategy = job.strategy

    # Build lookup: mapping_name -> list[risk_flag]
    risk_map: dict[str, list[str]] = {}
    for spine in spines:
        name = spine.mapping_name if hasattr(spine, "mapping_name") else getattr(spine, "name", "")
        flags = getattr(spine, "risk_flags", []) or []
        if name and flags:
            risk_map[name] = flags

    # Also pull from unique_mappings risk_flags
    for um in unique:
        if um.risk_flags and um.mapping_name not in risk_map:
            risk_map[um.mapping_name] = um.risk_flags

    # Pull from group members
    for g in groups:
        for m in g.members:
            for sig in (m.complexity_signals or []):
                existing = risk_map.setdefault(m.mapping_name, [])
                if sig not in existing:
                    existing.append(sig)

    # ── 1. CONSOLIDATION: near-duplicate pairs ───────────────────────────
    dup_pairs: list[tuple[str, str]] = []
    for spine in spines:
        dup_of = getattr(spine, "likely_duplicate_of", None)
        name = getattr(spine, "mapping_name", "") or getattr(spine, "name", "")
        if dup_of and name:
            dup_pairs.append((name, dup_of))

    if dup_pairs:
        affected = list({m for pair in dup_pairs for m in pair})
        recs.append({
            "id": "consolidate_duplicates",
            "category": "CONSOLIDATION",
            "priority": "HIGH",
            "title": f"Merge {len(dup_pairs)} near-identical mapping pair(s) before converting",
            "description": (
                f"We found {len(dup_pairs)} pair(s) of mappings that do almost exactly the same thing. "
                "Converting them separately doubles the effort and creates two versions of the same "
                "logic to maintain after go-live. Merging each pair into one before conversion means "
                "fewer things to build, test and support."
            ),
            "affected": affected,
            "estimated_impact": (
                f"Removes {len(dup_pairs)} duplicate conversion item(s) from scope — "
                f"saves roughly {len(dup_pairs) * 8}–{len(dup_pairs) * 16} engineering hours."
            ),
        })

    # ── 2. PARAMETERIZATION: hardcoded dates / values ────────────────────
    hardcoded_mappings = [
        name for name, flags in risk_map.items()
        if any("HARDCODED" in f.upper() or "FISCAL_LOGIC" in f.upper() for f in flags)
    ]
    if hardcoded_mappings:
        recs.append({
            "id": "parameterize_hardcoded",
            "category": "PARAMETERIZATION",
            "priority": "HIGH",
            "title": f"Fix hardcoded dates and values in {len(hardcoded_mappings)} mapping(s)",
            "description": (
                "These mappings have dates, thresholds, or fixed values written directly into the "
                "logic — for example a year like '2023' or a cutoff date like '2024-03-31'. "
                "After migration, someone will need to manually update the code every time a period "
                "changes. Moving these to a configuration setting now means the converted job is "
                "easy to update without touching the underlying code."
            ),
            "affected": hardcoded_mappings,
            "estimated_impact": (
                "Avoids manual code edits every reporting cycle after go-live. "
                "Roughly 4 hours saved per mapping per year in ongoing maintenance."
            ),
        })

    # ── 3. ERROR HANDLING: missing handlers ──────────────────────────────
    no_error_handler = [
        name for name, flags in risk_map.items()
        if any("MISSING_ERROR" in f.upper() or "ERROR_HANDLER" in f.upper() for f in flags)
    ]
    if no_error_handler:
        recs.append({
            "id": "add_error_handling",
            "category": "ERROR_HANDLING",
            "priority": "MEDIUM",
            "title": f"Add error handling to {len(no_error_handler)} mapping(s) before converting",
            "description": (
                "These mappings have no instructions for what to do if something goes wrong. "
                "Informatica often quietly skips bad records without stopping the job; the cloud "
                "equivalent will stop the entire pipeline and alert your team. Building in proper "
                "error handling now means the converted job behaves predictably from day one "
                "— no surprises at go-live."
            ),
            "affected": no_error_handler,
            "estimated_impact": (
                "Prevents silent data quality issues after go-live. "
                "Adding error handling now costs a fraction of what it takes to fix it after migration."
            ),
        })

    # ── 4. STORED PROCEDURES: platform portability ────────────────────────
    sp_mappings = [
        name for name, flags in risk_map.items()
        if any("STORED_PROCEDURE" in f.upper() for f in flags)
    ]
    if sp_mappings:
        recs.append({
            "id": "resolve_stored_procedures",
            "category": "ARCHITECTURE",
            "priority": "HIGH",
            "title": f"Replace database stored procedure calls in {len(sp_mappings)} mapping(s)",
            "description": (
                "These mappings call logic that lives inside the database itself (stored procedures). "
                "That logic is tied to a specific database system and cannot be converted automatically "
                "— it needs to be rewritten as part of the mapping before migration. Plan this as a "
                "separate workstream with your database team, as it often uncovers hidden business rules."
            ),
            "affected": sp_mappings,
            "estimated_impact": (
                "Each unresolved stored procedure blocks automated conversion and requires "
                "manual re-implementation. Addressing before migration saves 8–24 hours per mapping."
            ),
        })

    # ── 5. CROSS-DB REFERENCES ────────────────────────────────────────────
    crossdb_mappings = [
        name for name, flags in risk_map.items()
        if any("CROSS_DB" in f.upper() for f in flags)
    ]
    if crossdb_mappings:
        recs.append({
            "id": "resolve_cross_db",
            "category": "ARCHITECTURE",
            "priority": "HIGH",
            "title": f"Resolve cross-database connections in {len(crossdb_mappings)} mapping(s)",
            "description": (
                "These mappings pull data from more than one database at a time. Cloud platforms "
                "like Snowflake, BigQuery and Databricks handle this differently to Informatica "
                "— and the connections won't carry over automatically. Before migrating, decide "
                "how those data sources will be accessed in the new environment, or pipelines "
                "will fail on day one."
            ),
            "affected": crossdb_mappings,
            "estimated_impact": "Prevents broken data pipelines on go-live day.",
        })

    # ── 6. COMPLEXITY: XL/HIGH mappings ──────────────────────────────────
    high_complexity = []
    for g in groups:
        for m in g.members:
            if m.complexity_band and m.complexity_band.value in ("HIGH", "XL"):
                high_complexity.append(m.mapping_name)
    for um in unique:
        # unique mappings don't have complexity_band directly, check risk flags
        if um.risk_flags and len(um.risk_flags) >= 3:
            high_complexity.append(um.mapping_name)

    high_complexity = list(set(high_complexity))
    if len(high_complexity) >= 2:
        recs.append({
            "id": "simplify_complex_mappings",
            "category": "COMPLEXITY",
            "priority": "MEDIUM",
            "title": f"Break down {len(high_complexity)} complex mapping(s) before converting",
            "description": (
                "These mappings do too many things at once — combining multiple data sources, "
                "large SQL queries and several processing steps into a single job. That kind of "
                "complexity rarely converts cleanly and often needs significant rework. Breaking "
                "each into two or three focused steps before conversion makes them much easier "
                "to convert, test and debug."
            ),
            "affected": high_complexity,
            "estimated_impact": (
                f"Reduces the risk of costly rework after conversion. "
                f"Estimated saving: {len(high_complexity) * 12}–{len(high_complexity) * 20} hours of re-engineering."
            ),
        })

    # ── 7. ARCHITECTURE: deep dependency chains ───────────────────────────
    if strategy and strategy.execution_order and len(strategy.execution_order) > 3:
        depth = len(strategy.execution_order)
        recs.append({
            "id": "flatten_pipeline",
            "category": "ARCHITECTURE",
            "priority": "MEDIUM",
            "title": f"Review the {depth}-step run order to speed up processing on cloud",
            "description": (
                f"Your mappings currently run in {depth} sequential steps — each one waiting for "
                "the previous to finish before starting. Cloud platforms are designed to run "
                "independent jobs at the same time, so long sequential chains can be slow and "
                "expensive. Before migrating, check whether every wait step is genuinely required "
                "— removing unnecessary ones could significantly speed up daily runs."
            ),
            "affected": [m for stage in strategy.execution_order for m in stage],
            "estimated_impact": (
                "Removing 1–2 unnecessary wait steps can cut end-to-end pipeline run time by 20–40%."
            ),
        })

    # ── 8. BLAST RADIUS: high-fan-out mappings ────────────────────────────
    if graph:
        from collections import defaultdict
        fan_out: dict[str, int] = defaultdict(int)
        for edge in (graph.dependency_edges or []):
            fan_out[edge.from_mapping] += 1
        critical = [(m, n) for m, n in fan_out.items() if n >= 4]
        if critical:
            critical.sort(key=lambda x: -x[1])
            affected_names = [m for m, _ in critical]
            recs.append({
                "id": "reduce_blast_radius",
                "category": "ARCHITECTURE",
                "priority": "HIGH",
                "title": f"Reduce the risk of {len(critical)} critical mapping(s) taking down multiple pipelines",
                "description": (
                    f"These mappings each feed 4 or more other jobs downstream. If one fails after "
                    "migration, everything that depends on it will also stop — potentially blocking "
                    "an entire reporting chain. Before converting, consider separating the shared "
                    "logic into its own step so that a single failure has a smaller knock-on effect."
                ),
                "affected": affected_names,
                "estimated_impact": (
                    "Limits the damage from any single failure after go-live. "
                    "One failure affecting 8 downstream jobs is a much bigger incident than one affecting 2."
                ),
            })

    # ── 9. RETIREMENT: isolated standalone mappings ────────────────────────
    if graph:
        all_connected = set()
        for edge in (graph.dependency_edges or []):
            all_connected.add(edge.from_mapping)
            all_connected.add(edge.to_mapping)
        all_names = {
            m.mapping_name
            for g in groups for m in g.members
        } | {um.mapping_name for um in unique}
        isolated = [n for n in all_names if n not in all_connected]
        # Only flag if they're also in unique_mappings (not in any group)
        isolated_unique = [n for n in isolated if any(um.mapping_name == n for um in unique)]
        if len(isolated_unique) >= 2:
            recs.append({
                "id": "review_isolated_mappings",
                "category": "RETIREMENT",
                "priority": "LOW",
                "title": f"Check whether {len(isolated_unique)} mapping(s) are still being used",
                "description": (
                    "These mappings have no connections to anything else — nothing feeds into them "
                    "and nothing depends on their output. They may be old, unused, or left over from "
                    "a previous project. Before spending time converting them, check with the business "
                    "whether they're still needed. If not, removing them now saves conversion effort "
                    "and keeps the migrated project clean."
                ),
                "affected": isolated_unique,
                "estimated_impact": (
                    f"If even half are no longer needed, saves {len(isolated_unique) // 2 * 8}+ hours of conversion work."
                ),
            })

    # ── 10. NAMING STANDARDS: mixed conventions ───────────────────────────
    all_names_list = [
        m.mapping_name for g in groups for m in g.members
    ] + [um.mapping_name for um in unique]
    prefixes = Counter(n[:2].lower() for n in all_names_list if len(n) >= 2)
    has_m_prefix = sum(v for k, v in prefixes.items() if k == "m_")
    no_prefix = len(all_names_list) - has_m_prefix
    if has_m_prefix > 0 and no_prefix > 2:
        recs.append({
            "id": "standardize_naming",
            "category": "STANDARDS",
            "priority": "LOW",
            "title": "Align mapping names to a consistent format before converting",
            "description": (
                f"The project uses two different naming styles — {has_m_prefix} mappings follow "
                f"one convention while {no_prefix} do not. Mixed naming makes it harder to find, "
                "document and hand over jobs after migration. Agreeing on one format and renaming "
                "before conversion is much easier than doing it once everything is live."
            ),
            "affected": [n for n in all_names_list if not n.startswith("m_")][:10],
            "estimated_impact": "Makes the migrated project easier to navigate, document and hand over to the support team.",
        })

    return recs


# ---------------------------------------------------------------------------
# AI-powered strategic recommendations
# ---------------------------------------------------------------------------

_AI_SYSTEM = """You are a senior data engineering architect specialising in Informatica PowerCenter
to cloud-native migrations (Snowflake/dbt, Databricks, Azure Data Factory).

You will be given a structured summary of an Informatica project analysis.
Your job is to identify 2–4 STRATEGIC pre-migration recommendations that the
client should act on BEFORE starting the technical conversion.

Focus on things that will:
- Reduce conversion cost or risk
- Improve the quality of the migrated result
- Avoid having to re-do work post-migration

Do NOT repeat the deterministic recommendations already listed.
Do NOT give generic advice — every recommendation must reference specific evidence
from the data provided.

Return a JSON array of recommendation objects:
[
  {
    "id": "unique_slug",
    "category": "CONSOLIDATION|PARAMETERIZATION|ERROR_HANDLING|ARCHITECTURE|COMPLEXITY|RETIREMENT|STANDARDS",
    "priority": "HIGH|MEDIUM|LOW",
    "title": "Short action title in plain language (max 80 chars) — tell the reader what to DO",
    "description": "2-3 sentences in plain English: what the problem is, what goes wrong if ignored, what to do about it. Avoid technical jargon — write for a Tech Lead or Project Manager, not a developer.",
    "affected": ["mapping_or_group_name", ...],
    "estimated_impact": "plain-English benefit string"
  }
]

CRITICAL RULES:
- The count mentioned in "title" MUST exactly match the length of the "affected" array.
  If you say "10 mappings" in the title, you must list exactly 10 names in "affected".
- Never mention a number in the title that is higher than what you list in "affected".
- If you don't have all the names, list only the ones you have and use that count in the title.

Output only valid JSON — no markdown, no commentary."""


async def _ai_recommendations(job: "AnalysisJob", existing_ids: list[str]) -> list[dict]:
    """Call Claude for strategic recommendations beyond the deterministic rules."""
    if not settings.anthropic_api_key:
        return []

    groups = job.pattern_groups or []
    unique = job.unique_mappings or []
    strategy = job.strategy

    # Build a concise summary to send
    summary = {
        "project_name": job.project_name,
        "total_mappings": strategy.summary.total_mappings if strategy else 0,
        "pattern_groups": len(groups),
        "unique_mappings": len(unique),
        "scope_reduction_pct": strategy.summary.scope_reduction_pct if strategy else 0,
        "complexity_breakdown": strategy.summary.complexity_breakdown if strategy else {},
        "total_estimated_hours": strategy.summary.total_estimated_hours if strategy else 0,
        "execution_stages": len(strategy.execution_order) if strategy and strategy.execution_order else 0,
        "anomaly_count": len(job.anomaly_report or []),
        "anomalies": (job.anomaly_report or [])[:5],  # top 5
        "pattern_group_names": [g.ai_name or g.group_name for g in groups[:10]],
        "unique_mapping_names": [u.mapping_name for u in unique[:10]],
        "risk_flag_summary": {},
        "existing_recommendation_ids": existing_ids,
    }

    # Aggregate risk flags across all members
    flag_counter: Counter = Counter()
    for g in groups:
        for m in g.members:
            for sig in (m.complexity_signals or []):
                flag_counter[sig] += 1
    for um in unique:
        for f in (um.risk_flags or []):
            flag_counter[f] += 1
    summary["risk_flag_summary"] = dict(flag_counter.most_common(10))

    prompt = (
        "Here is the analysis summary for this Informatica project. "
        "Please provide 2–4 strategic pre-migration recommendations "
        "(do not repeat IDs in existing_recommendation_ids):\n"
        + json.dumps(summary, indent=2)
    )

    try:
        client = make_client()
        msg = await claude_with_retry(
            lambda: client.messages.create(
                model=settings.claude_model,
                max_tokens=1500,
                system=_AI_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            ),
            label="recommendations_engine AI pass",
        )
        raw = msg.content[0].text.strip()
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            recs = [r for r in parsed if isinstance(r, dict) and "id" in r]
            # Fix any count mismatches: replace digit clusters in title with actual affected count
            import re as _re
            for r in recs:
                actual = len(r.get("affected") or [])
                if actual > 0:
                    r["title"] = _re.sub(r'\b\d+\b', str(actual), r["title"], count=1)
            return recs
    except Exception as exc:
        logger.warning("AI recommendations failed: %s", exc)

    return []


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

async def generate_recommendations(job: "AnalysisJob") -> list[dict]:
    """
    Main entry: returns combined deterministic + AI recommendations,
    sorted by priority (HIGH first).
    """
    deterministic = _deterministic(job)
    existing_ids = [r["id"] for r in deterministic]

    ai_recs = await _ai_recommendations(job, existing_ids)

    all_recs = deterministic + ai_recs

    priority_order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    all_recs.sort(key=lambda r: priority_order.get(r.get("priority", "LOW"), 2))

    logger.info(
        "Recommendations: %d deterministic + %d AI = %d total",
        len(deterministic), len(ai_recs), len(all_recs),
    )
    return all_recs
