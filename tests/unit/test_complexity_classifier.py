"""
Unit tests for the deterministic complexity classifier (v1.2).

Tests cover:
- LOW band: simple single-source pass-through → dbt
- MEDIUM band: SQL override → dbt; Router → python; 2 sources → python
- HIGH band: Update Strategy (SCD2) → python; multi-source → pyspark;
             multi-JOIN SQL → python; LOOKUP_CHAIN expr → python
- Edge cases: invalid/empty transformations, regex match, effort hours
- classify_all_mappings: multi-mapping aggregation
"""
from __future__ import annotations

from app.backend.agents.complexity_classifier import classify_mapping, classify_all_mappings
from app.backend.models.schemas import (
    ComplexityBand,
    MappingDef,
    MappingParseResult,
    SourceDef,
    SourceField,
    TableAttribute,
    TargetDef,
    TargetField,
    TargetPlatform,
    TransformationDef,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_pr(
    name: str = "m_test",
    transform_types: list[str] | None = None,
    source_count: int = 1,
    sql_override: str | None = None,
    expr_classifications: dict[str, str] | None = None,
) -> MappingParseResult:
    """Minimal MappingParseResult factory for classifier tests."""
    transformations = []
    for ttype in (transform_types or []):
        attrs = []
        if sql_override and ttype == "Source Qualifier":
            attrs.append(TableAttribute(name="Sql Query", value=sql_override))
        transformations.append(TransformationDef(
            name=f"t_{ttype.replace(' ', '_').lower()}",
            type=ttype,
            table_attributes=attrs,
        ))

    sources = [
        SourceDef(
            name=f"SRC_{i}",
            fields=[SourceField(name="ID", datatype="integer")],
        )
        for i in range(source_count)
    ]
    targets = [TargetDef(
        name="TGT",
        fields=[TargetField(name="ID", datatype="integer")],
    )]

    pr = MappingParseResult(
        file_path=f"/fake/{name}.xml",
        file_hash="deadbeef",
        mapping=MappingDef(name=name),
        sources=sources,
        targets=targets,
        transformations=transformations,
    )
    if expr_classifications:
        pr.expression_classifications = expr_classifications
    return pr


# ---------------------------------------------------------------------------
# LOW complexity
# ---------------------------------------------------------------------------

class TestLowComplexity:
    def test_empty_mapping_is_low_dbt(self):
        pr = _make_pr()
        band, platform, signals, hours = classify_mapping(pr)
        assert band == ComplexityBand.LOW
        assert platform == TargetPlatform.DBT

    def test_single_expression_transform_is_low(self):
        pr = _make_pr(transform_types=["Expression"])
        band, platform, *_ = classify_mapping(pr)
        assert band == ComplexityBand.LOW

    def test_low_effort_hours_default(self):
        pr = _make_pr()
        _, _, _, hours = classify_mapping(pr)
        assert hours == 4.0

    def test_low_signals_mention_simple_etl(self):
        pr = _make_pr()
        _, _, signals, _ = classify_mapping(pr)
        assert any("Simple" in s or "simple" in s for s in signals)


# ---------------------------------------------------------------------------
# MEDIUM complexity
# ---------------------------------------------------------------------------

class TestMediumComplexity:
    def test_sql_override_is_medium_dbt(self):
        pr = _make_pr(
            transform_types=["Source Qualifier"],
            sql_override="SELECT a, b FROM SRC WHERE active = 1",
        )
        band, platform, *_ = classify_mapping(pr)
        assert band == ComplexityBand.MEDIUM
        assert platform == TargetPlatform.DBT

    def test_two_sources_is_medium(self):
        pr = _make_pr(source_count=2)
        band, *_ = classify_mapping(pr)
        assert band == ComplexityBand.MEDIUM

    def test_router_transform_is_medium_python(self):
        pr = _make_pr(transform_types=["Router"])
        band, platform, *_ = classify_mapping(pr)
        assert band == ComplexityBand.MEDIUM
        assert platform == TargetPlatform.PYTHON

    def test_regex_transform_expression_is_medium(self):
        pr = _make_pr(expr_classifications={"port1": "REGEX_TRANSFORM"})
        band, *_ = classify_mapping(pr)
        assert band == ComplexityBand.MEDIUM

    def test_medium_effort_hours_default(self):
        pr = _make_pr(source_count=2)
        _, _, _, hours = classify_mapping(pr)
        assert hours == 12.0

    def test_three_transform_types_is_medium(self):
        pr = _make_pr(transform_types=["Expression", "Filter", "Aggregator"])
        band, *_ = classify_mapping(pr)
        assert band == ComplexityBand.MEDIUM


# ---------------------------------------------------------------------------
# HIGH complexity
# ---------------------------------------------------------------------------

class TestHighComplexity:
    def test_update_strategy_is_high_python(self):
        """SCD2 pattern — Update Strategy forces python recommendation."""
        pr = _make_pr(transform_types=["Update Strategy"])
        band, platform, signals, hours = classify_mapping(pr)
        assert band == ComplexityBand.HIGH
        assert platform == TargetPlatform.PYTHON
        assert hours == 32.0

    def test_lookup_procedure_is_high_python(self):
        pr = _make_pr(transform_types=["Lookup Procedure"])
        band, platform, *_ = classify_mapping(pr)
        assert band == ComplexityBand.HIGH
        assert platform == TargetPlatform.PYTHON

    def test_three_sources_is_high_pyspark(self):
        """≥3 source tables → pyspark for distributed join."""
        pr = _make_pr(source_count=3)
        band, platform, *_ = classify_mapping(pr)
        assert band == ComplexityBand.HIGH
        assert platform == TargetPlatform.PYSPARK

    def test_multi_join_sql_is_high(self):
        sql = "SELECT a, b FROM T1 JOIN T2 ON T1.id = T2.id JOIN T3 ON T2.k = T3.k"
        pr = _make_pr(
            transform_types=["Source Qualifier"],
            sql_override=sql,
        )
        band, *_ = classify_mapping(pr)
        assert band == ComplexityBand.HIGH

    def test_lookup_chain_expression_is_high_python(self):
        pr = _make_pr(expr_classifications={"port1": "LOOKUP_CHAIN"})
        band, platform, *_ = classify_mapping(pr)
        assert band == ComplexityBand.HIGH
        assert platform == TargetPlatform.PYTHON

    def test_custom_function_expression_is_high_python(self):
        pr = _make_pr(expr_classifications={"port1": "CUSTOM_FUNCTION"})
        band, platform, *_ = classify_mapping(pr)
        assert band == ComplexityBand.HIGH
        assert platform == TargetPlatform.PYTHON

    def test_five_transform_types_is_high(self):
        types = ["Expression", "Filter", "Aggregator", "Sorter", "Joiner"]
        pr = _make_pr(transform_types=types)
        band, *_ = classify_mapping(pr)
        assert band == ComplexityBand.HIGH


# ---------------------------------------------------------------------------
# Custom effort hours
# ---------------------------------------------------------------------------

class TestCustomEffortHours:
    def test_custom_hours_respected(self):
        pr = _make_pr()  # LOW
        custom = {"LOW": 8.0, "MEDIUM": 20.0, "HIGH": 60.0}
        _, _, _, hours = classify_mapping(pr, effort_hours=custom)
        assert hours == 8.0

    def test_custom_high_hours(self):
        pr = _make_pr(transform_types=["Update Strategy"])
        custom = {"LOW": 4.0, "MEDIUM": 12.0, "HIGH": 48.0}
        _, _, _, hours = classify_mapping(pr, effort_hours=custom)
        assert hours == 48.0


# ---------------------------------------------------------------------------
# classify_all_mappings
# ---------------------------------------------------------------------------

class TestClassifyAllMappings:
    def test_returns_dict_keyed_by_mapping_name(self):
        prs = [
            _make_pr("m_a"),
            _make_pr("m_b", source_count=2),
            _make_pr("m_c", transform_types=["Update Strategy"]),
        ]
        result = classify_all_mappings(prs)
        assert set(result.keys()) == {"m_a", "m_b", "m_c"}

    def test_correct_bands_in_bulk(self):
        prs = [
            _make_pr("low", source_count=1),
            _make_pr("medium", source_count=2),
            _make_pr("high", transform_types=["Update Strategy"]),
        ]
        result = classify_all_mappings(prs)
        assert result["low"][0] == ComplexityBand.LOW
        assert result["medium"][0] == ComplexityBand.MEDIUM
        assert result["high"][0] == ComplexityBand.HIGH

    def test_empty_list_returns_empty_dict(self):
        assert classify_all_mappings([]) == {}
