"""
Deterministic complexity classifier for Informatica mappings (v1.2).

Derives a ComplexityBand and TargetPlatform recommendation for each mapping
based solely on structural signals — no AI call required.

Decision rules (applied in order; first HIGH/MEDIUM match wins for band):

HIGH signals:
  - Update transformation present (SCD2 / Type-2 pattern)
  - Lookup transformation present (join-chain complexity)
  - ≥ 3 source tables (multi-source merge)
  - SQL override with multi-word JOIN clauses (≥ 2 JOINs)
  - Expression classified as LOOKUP_CHAIN or CUSTOM_FUNCTION
  - ≥ 5 distinct transformation types (deep pipeline)

MEDIUM signals:
  - SQL override present (any)
  - Expression classified as REGEX_TRANSFORM
  - 2 source tables
  - Router transformation present (conditional branching)
  - ≥ 3 transformation types

LOW: everything else

Platform recommendation:
  HIGH + Update/Lookup → python  (procedural; dbt can't handle SCD2 or complex lookups natively)
  HIGH (multi-source no SCD2) → pyspark  (distributed join)
  MEDIUM + SQL override → dbt  (SQL-native model is cleanest)
  MEDIUM other → python  (moderate custom logic)
  LOW → dbt  (trivial SELECT → dbt model)

Note: "python" here means Python/Pandas/custom script — the caller
renders it as TargetPlatform.PYTHON.
"""
from __future__ import annotations

import re

from app.backend.models.schemas import (
    ComplexityBand,
    MappingParseResult,
    TargetPlatform,
)

# Transformation types that signal high complexity
_HIGH_TRANSFORM_TYPES = frozenset({
    "Update Strategy",
    "Lookup Procedure",
    "Stored Procedure",
    "Normalizer",
    "Rank",
    "Union",
    "Custom Transformation",
})

_SCD2_TYPES = frozenset({"Update Strategy"})
_LOOKUP_TYPES = frozenset({"Lookup Procedure"})

# Expression classification labels
_HIGH_EXPR_LABELS = frozenset({"LOOKUP_CHAIN", "CUSTOM_FUNCTION"})
_MEDIUM_EXPR_LABELS = frozenset({"REGEX_TRANSFORM"})

_JOIN_RE = re.compile(r"\bJOIN\b", re.IGNORECASE)


def classify_mapping(
    parse_result: MappingParseResult,
    effort_hours: dict[str, float] | None = None,
) -> tuple[ComplexityBand, TargetPlatform, list[str], float]:
    """
    Analyse a single MappingParseResult and return:
        (band, platform, signals, estimated_hours)

    Parameters
    ----------
    parse_result : MappingParseResult
    effort_hours : optional dict mapping band name to hours
                   Defaults to {"LOW": 4.0, "MEDIUM": 12.0, "HIGH": 32.0}
    """
    if effort_hours is None:
        effort_hours = {"LOW": 4.0, "MEDIUM": 12.0, "HIGH": 32.0}

    signals: list[str] = []
    transform_types = set(parse_result.transformation_types)
    source_count = len(parse_result.sources)
    expr_classes = set(parse_result.expression_classifications.values())

    # ── Collect SQL override info ──────────────────────────────────────────
    has_sql_override = False
    join_count_in_sql = 0
    for t in parse_result.transformations:
        sq = t.sql_query
        if sq:
            has_sql_override = True
            join_count_in_sql = max(join_count_in_sql, len(_JOIN_RE.findall(sq)))

    # ── Classify HIGH ──────────────────────────────────────────────────────
    high_transform_hit = transform_types & _HIGH_TRANSFORM_TYPES
    has_update = bool(transform_types & _SCD2_TYPES)
    has_lookup = bool(transform_types & _LOOKUP_TYPES)
    high_expr = bool(expr_classes & _HIGH_EXPR_LABELS)
    multi_join_sql = join_count_in_sql >= 2
    many_transforms = len(transform_types) >= 5
    many_sources = source_count >= 3

    is_high = any([
        high_transform_hit,
        high_expr,
        multi_join_sql,
        many_transforms,
        many_sources,
    ])

    if is_high:
        if high_transform_hit:
            signals.append(f"HIGH-complexity transformations: {', '.join(sorted(high_transform_hit))}")
        if high_expr:
            signals.append(f"High-complexity expressions: {', '.join(sorted(expr_classes & _HIGH_EXPR_LABELS))}")
        if multi_join_sql:
            signals.append(f"SQL override with {join_count_in_sql} JOIN clauses")
        if many_transforms:
            signals.append(f"Deep pipeline: {len(transform_types)} distinct transformation types")
        if many_sources:
            signals.append(f"Multi-source: {source_count} source tables")

        band = ComplexityBand.HIGH

        # Platform selection for HIGH
        if has_update or has_lookup:
            platform = TargetPlatform.PYTHON   # SCD2 / complex lookup — needs procedural logic
            signals.append("Recommended python: SCD2 or lookup logic requires procedural handling")
        elif many_sources:
            platform = TargetPlatform.PYSPARK  # Multi-source big-join pattern
            signals.append("Recommended pyspark: multi-source merge suits distributed join")
        else:
            platform = TargetPlatform.PYTHON
            signals.append("Recommended python: complex transformation pipeline")

        return band, platform, signals, effort_hours.get("HIGH", 32.0)

    # ── Classify MEDIUM ────────────────────────────────────────────────────
    has_router = "Router" in transform_types
    medium_expr = bool(expr_classes & _MEDIUM_EXPR_LABELS)
    moderate_transforms = len(transform_types) >= 3

    is_medium = any([
        has_sql_override,
        medium_expr,
        source_count == 2,
        has_router,
        moderate_transforms,
    ])

    if is_medium:
        if has_sql_override:
            signals.append("SQL override present — non-trivial source query")
        if medium_expr:
            signals.append(f"Medium-complexity expressions: {', '.join(sorted(expr_classes & _MEDIUM_EXPR_LABELS))}")
        if source_count == 2:
            signals.append("Two source tables — join logic present")
        if has_router:
            signals.append("Router transformation — conditional branching")
        if moderate_transforms:
            signals.append(f"Moderate pipeline: {len(transform_types)} transformation types")

        band = ComplexityBand.MEDIUM

        if has_sql_override:
            platform = TargetPlatform.DBT     # SQL override maps cleanly to a dbt model
            signals.append("Recommended dbt: SQL override is a natural dbt SELECT model")
        else:
            platform = TargetPlatform.PYTHON  # Moderate custom logic
            signals.append("Recommended python: moderate custom transformation logic")

        return band, platform, signals, effort_hours.get("MEDIUM", 12.0)

    # ── LOW — simple parametric pass-through ──────────────────────────────
    signals.append("Simple parametric ETL: single source, trivial transformations")
    return (
        ComplexityBand.LOW,
        TargetPlatform.DBT,
        signals,
        effort_hours.get("LOW", 4.0),
    )


def classify_all_mappings(
    parse_results: list[MappingParseResult],
    effort_hours: dict[str, float] | None = None,
) -> dict[str, tuple[ComplexityBand, TargetPlatform, list[str], float]]:
    """
    Classify all mappings.  Returns a dict keyed by mapping_name.
    """
    return {
        pr.mapping_name: classify_mapping(pr, effort_hours)
        for pr in parse_results
    }
