"""
Reconciliation Test Manifest builder — v1.1 / v1.4

Derives a per-mapping and per-group test plan from parse results.
No AI required — all derivation is deterministic from the parsed XML data.
AI annotation is an optional post-pass (see reconciliation_annotator.py).

v1.4 adds SCD2 pattern detection: if an Update Strategy transformation is
present, the reconciliation pattern is set to SCD2 and additional checks are
generated (current-row isolation, effective-date range, history-row cardinality).
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from app.backend.models.schemas import (
    AnalysisJob,
    GroupReconciliationMember,
    GroupReconciliationTemplate,
    MappingParseResult,
    MappingReconciliation,
    PatternGroup,
    ReconciliationManifest,
    SuggestedSQL,
)

logger = logging.getLogger(__name__)

# SCD2 column name patterns — covers most naming conventions
_SCD2_CURRENT_FLAG_RE = re.compile(
    r"(IS_CURRENT|CURRENT_FLAG|ACTIVE_FLAG|ACTIVE_IND|CURRENT_IND|IS_ACTIVE)$",
    re.IGNORECASE,
)
_SCD2_EFF_START_RE = re.compile(
    r"(EFF(ECTIVE)?_?START|VALID_FROM|START_DATE|ROW_START)$",
    re.IGNORECASE,
)
_SCD2_EFF_END_RE = re.compile(
    r"(EFF(ECTIVE)?_?END|VALID_TO|END_DATE|ROW_END|EXPIRY_DATE)$",
    re.IGNORECASE,
)

# Abbreviation map — transform types to readable labels
_TYPE_ABBREV = {
    "Source Qualifier": "SQ",
    "Expression": "EXP",
    "Lookup Procedure": "LKP",
    "Aggregator": "AGG",
    "Router": "RTR",
    "Joiner": "JNR",
    "Update Strategy": "UPD",
    "Filter": "FIL",
    "Normalizer": "NRM",
    "Sequence Generator": "SEQ",
    "Stored Procedure": "SP",
    "Target Definition": "TARGET",
}


def _abbreviate_type(t: str) -> str:
    return _TYPE_ABBREV.get(t, t[:3].upper())


def _infer_join_keys(
    parse_result: MappingParseResult,
    key_hint_pattern: str,
) -> list[str]:
    """
    Identify likely join-key columns using:
    1. Target fields flagged as primary/business keys
    2. Source fields matching the key_hint regex pattern
    3. Fields named *_ID, *_KEY, *_CODE as fallback
    """
    keys: list[str] = []
    try:
        pattern = re.compile(key_hint_pattern, re.IGNORECASE)
    except re.error:
        pattern = re.compile(r".*_ID$", re.IGNORECASE)

    # Check target primary key fields first
    for target in parse_result.targets:
        for field in target.fields:
            if field.key_type.upper() in ("PRIMARY KEY", "NOT NULL", "BUSINESS KEY"):
                if field.name not in keys:
                    keys.append(field.name)

    # Apply the hint pattern against source fields
    if not keys:
        for source in parse_result.sources:
            for field in source.fields:
                if pattern.match(field.name):
                    if field.name not in keys:
                        keys.append(field.name)

    # Generic fallback: columns ending in _ID, _KEY, or _CODE
    if not keys:
        fallback_rx = re.compile(r"(_ID|_KEY|_CODE)$", re.IGNORECASE)
        for source in parse_result.sources:
            for field in source.fields[:20]:  # cap to avoid noise on wide tables
                if fallback_rx.search(field.name) and field.name not in keys:
                    keys.append(field.name)

    return keys[:5]  # at most 5 key candidates


def _infer_column_checks(parse_result: MappingParseResult) -> list[str]:
    """
    Select columns worth validating — prioritise:
    1. Business key candidates (not null, primary key)
    2. First 8 non-key, non-technical target fields
    3. Fallback to first 8 source fields
    """
    cols: list[str] = []
    skip_suffixes = re.compile(r"(LOAD_DATE|CREATED_AT|UPDATED_AT|ETL_BATCH|ROW_HASH)$",
                               re.IGNORECASE)

    for target in parse_result.targets:
        for field in target.fields:
            if skip_suffixes.search(field.name):
                continue
            if field.name not in cols:
                cols.append(field.name)
            if len(cols) >= 12:
                break
        if len(cols) >= 12:
            break

    if not cols:
        for source in parse_result.sources:
            for field in source.fields[:12]:
                if field.name not in cols:
                    cols.append(field.name)

    return cols[:12]


def _infer_null_checks(parse_result: MappingParseResult, join_keys: list[str]) -> list[str]:
    """Columns that must never be NULL — join keys + NOT NULL target fields."""
    null_checks = list(join_keys)
    for target in parse_result.targets:
        for field in target.fields:
            if not field.nullable and field.name not in null_checks:
                null_checks.append(field.name)
    return null_checks[:8]


def _build_suggested_sql(
    parse_result: MappingParseResult,
    join_keys: list[str],
) -> SuggestedSQL:
    """
    Generate parameterised SQL snippets for row-count and mismatch checks.
    Uses actual table names from parse data; falls back to placeholder tokens.
    """
    src_tables = parse_result.source_table_names
    tgt_tables = parse_result.target_table_names

    src_name = src_tables[0] if src_tables else "<SOURCE_TABLE>"
    tgt_name = tgt_tables[0] if tgt_tables else "<TARGET_TABLE>"

    # Detect SQL override for a richer source count
    sq_sql: str | None = None
    for t in parse_result.transformations:
        if t.type == "Source Qualifier" and t.sql_query:
            sq_sql = t.sql_query
            break

    if sq_sql:
        src_count = f"SELECT COUNT(*) FROM ({sq_sql}) _src"
    else:
        src_count = f"SELECT COUNT(*) FROM {src_name}"

    tgt_count = f"SELECT COUNT(*) FROM {tgt_name}"

    if join_keys:
        key_col = join_keys[0]
        mismatch = (
            f"SELECT a.{key_col} FROM {src_name} a "
            f"EXCEPT SELECT b.{key_col} FROM {tgt_name} b"
        )
    else:
        mismatch = (
            f"-- No join key identified; compare row counts manually\n"
            f"-- Source: SELECT COUNT(*) FROM {src_name}\n"
            f"-- Target: SELECT COUNT(*) FROM {tgt_name}"
        )

    return SuggestedSQL(
        source_count=src_count,
        target_count=tgt_count,
        mismatch_check=mismatch,
    )


def _detect_scd2(parse_result: MappingParseResult) -> tuple[bool, list[str]]:
    """
    Detect whether a mapping implements an SCD2 pattern and generate
    SCD2-specific validation checks.

    Returns:
        (is_scd2: bool, scd2_checks: list[str])

    Detection: Update Strategy transformation present.
    Check generation: scan target columns for known SCD2 column name patterns.
    """
    transform_types = {t.type for t in parse_result.transformations}
    if "Update Strategy" not in transform_types:
        return False, []

    checks: list[str] = []

    # Look for SCD2-pattern columns in target fields
    all_target_fields = [
        f.name for target in parse_result.targets for f in target.fields
    ]

    current_flag_cols = [c for c in all_target_fields if _SCD2_CURRENT_FLAG_RE.search(c)]
    eff_start_cols = [c for c in all_target_fields if _SCD2_EFF_START_RE.search(c)]
    eff_end_cols = [c for c in all_target_fields if _SCD2_EFF_END_RE.search(c)]

    tgt_name = parse_result.target_table_names[0] if parse_result.target_table_names else "<TARGET>"

    # Current-row isolation check
    if current_flag_cols:
        col = current_flag_cols[0]
        checks.append(
            f"Current-row count: SELECT COUNT(*) FROM {tgt_name} WHERE {col} = 1"
        )
        checks.append(
            f"Orphan check: SELECT COUNT(*) FROM {tgt_name} WHERE {col} NOT IN (0, 1)"
        )
    else:
        checks.append(
            "WARNING: No current-flag column detected. "
            "Manually verify current-row isolation strategy."
        )

    # Effective-date range check
    if eff_start_cols and eff_end_cols:
        start_col = eff_start_cols[0]
        end_col = eff_end_cols[0]
        checks.append(
            f"Date range integrity: SELECT COUNT(*) FROM {tgt_name} "
            f"WHERE {end_col} < {start_col}"
        )
        checks.append(
            f"Open-ended rows: SELECT COUNT(*) FROM {tgt_name} WHERE {end_col} IS NULL "
            f"-- should equal current-record count"
        )
    elif eff_start_cols:
        checks.append(
            f"Effective start found ({eff_start_cols[0]}) but no end column detected. "
            "Validate open-record convention manually."
        )
    else:
        checks.append(
            "WARNING: No effective-date columns detected. "
            "Confirm SCD2 date tracking mechanism."
        )

    # Row-count note: SCD2 target rows SHOULD exceed source rows (history)
    checks.append(
        f"Row ratio: target row count SHOULD be ≥ source row count "
        f"(SCD2 retains historical rows). "
        f"SELECT COUNT(*) FROM {tgt_name} vs source count."
    )

    return True, checks


def _build_mapping_reconciliation(
    parse_result: MappingParseResult,
    key_hint: str,
) -> MappingReconciliation:
    """Build the reconciliation entry for a single mapping."""
    join_keys = _infer_join_keys(parse_result, key_hint)
    column_checks = _infer_column_checks(parse_result)
    null_checks = _infer_null_checks(parse_result, join_keys)
    suggested_sql = _build_suggested_sql(parse_result, join_keys)

    tgt_name = parse_result.target_table_names[0] if parse_result.target_table_names else ""

    # v1.4 — SCD2 awareness
    is_scd2, scd2_checks = _detect_scd2(parse_result)
    pattern = "SCD2" if is_scd2 else "STANDARD"
    # For SCD2: suppress naive row-count-match expectation
    row_count_check = not is_scd2

    return MappingReconciliation(
        mapping_name=parse_result.mapping_name,
        source_tables=parse_result.source_table_names,
        target_table=tgt_name,
        join_key=join_keys,
        column_checks=column_checks,
        row_count_check=row_count_check,
        null_checks=null_checks,
        suggested_sql=suggested_sql,
        notes="SCD2 pattern detected — target row count will exceed source (history rows retained)." if is_scd2 else "",
        ai_annotated=False,
        reconciliation_pattern=pattern,
        scd2_checks=scd2_checks,
    )


def _build_group_template(
    group: PatternGroup,
    mapping_manifest: dict[str, MappingReconciliation],
) -> GroupReconciliationTemplate:
    """
    Build a parameterised reconciliation template for a pattern group.

    The 'parameterised_by' fields are derived by finding columns that differ
    across members — i.e. the variable parts of an otherwise-uniform test plan.
    """
    members: list[GroupReconciliationMember] = []
    for m in group.members:
        rec = mapping_manifest.get(m.mapping_name)
        members.append(GroupReconciliationMember(
            mapping_name=m.mapping_name,
            source_table=rec.source_tables[0] if rec and rec.source_tables else "",
            target_table=rec.target_table if rec else "",
            join_key=rec.join_key[0] if rec and rec.join_key else "",
        ))

    # Determine which parameters vary across members
    parameterised_by: list[str] = []
    source_tables = {m.source_table for m in members if m.source_table}
    target_tables = {m.target_table for m in members if m.target_table}
    join_keys = {m.join_key for m in members if m.join_key}

    if len(source_tables) > 1:
        parameterised_by.append("source_table")
    if len(target_tables) > 1:
        parameterised_by.append("target_table")
    if len(join_keys) > 1:
        parameterised_by.append("join_key")

    if not parameterised_by:
        # All identical — still useful as a documented test plan
        parameterised_by = ["source_table", "target_table", "join_key"]

    description = (
        f"Row count source vs target. Column sample on key fields. "
        f"NULL check on business keys. Spine: {group.spine_signature}"
    )

    return GroupReconciliationTemplate(
        group_id=group.group_id,
        group_name=group.group_name,
        description=description,
        parameterised_by=parameterised_by,
        members=members,
    )


def build_reconciliation_manifest(job: AnalysisJob) -> ReconciliationManifest:
    """
    Build the full reconciliation manifest from a completed analysis job.

    This is deterministic — no AI required. All data comes from the parse
    results already stored on the job. The AI annotation pass is separate
    (reconciliation_annotator.py) and optional.

    Call after Phase 3 is complete (strategy generated).
    """
    key_hint = getattr(job.project_config.analysis, "reconciliation_key_hint", r".*_ID$")

    # Build per-mapping reconciliations
    mapping_manifest: dict[str, MappingReconciliation] = {}
    for pr in job.parse_results:
        try:
            rec = _build_mapping_reconciliation(pr, key_hint)
            mapping_manifest[pr.mapping_name] = rec
        except Exception as exc:
            logger.warning("Reconciliation build failed for %s: %s", pr.mapping_name, exc)

    # Build per-group templates (only for groups that have mappings in the manifest)
    group_templates: list[GroupReconciliationTemplate] = []
    for group in job.pattern_groups:
        if group.member_count >= 2:
            try:
                tmpl = _build_group_template(group, mapping_manifest)
                group_templates.append(tmpl)
            except Exception as exc:
                logger.warning("Group template build failed for %s: %s", group.group_id, exc)

    manifest = ReconciliationManifest(
        job_id=job.job_id,
        project_name=job.project_name,
        generated_at=datetime.now(timezone.utc).isoformat(),
        mapping_count=len(mapping_manifest),
        mappings=list(mapping_manifest.values()),
        group_templates=group_templates,
    )

    logger.info(
        "Reconciliation manifest built — %d mappings, %d group templates",
        len(manifest.mappings),
        len(manifest.group_templates),
    )
    return manifest
