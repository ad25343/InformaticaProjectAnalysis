"""
Reconciliation Test Manifest builder — v1.1

Derives a per-mapping and per-group test plan from parse results.
No AI required — all derivation is deterministic from the parsed XML data.
AI annotation is an optional post-pass (see reconciliation_annotator.py).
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

    return MappingReconciliation(
        mapping_name=parse_result.mapping_name,
        source_tables=parse_result.source_table_names,
        target_table=tgt_name,
        join_key=join_keys,
        column_checks=column_checks,
        row_count_check=True,
        null_checks=null_checks,
        suggested_sql=suggested_sql,
        notes="",
        ai_annotated=False,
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
