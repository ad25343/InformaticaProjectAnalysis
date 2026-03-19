"""
Unit tests for SCD2-aware reconciliation detection and check generation (v1.4).

Tests cover:
- Non-SCD2 mapping has STANDARD pattern and row_count_check=True
- SCD2 mapping (Update Strategy) detected and pattern set to SCD2
- row_count_check suppressed for SCD2 (target has history rows)
- scd2_checks generated for current-flag, eff-date range, row-ratio
- Various column name conventions (IS_CURRENT, CURRENT_FLAG, ACTIVE_IND, etc.)
- Missing SCD2 columns → warning check generated (not empty)
- _detect_scd2 helper returns (False, []) for non-SCD2 mapping
- Full manifest: SCD2 mappings labelled; STANDARD mappings unaffected
"""
from __future__ import annotations

from app.backend.agents.reconciliation_builder import (
    _build_mapping_reconciliation,
    _detect_scd2,
    build_reconciliation_manifest,
)
from app.backend.models.schemas import (
    AnalysisJob,
    AnalysisSettings,
    AnalysisStatus,
    MappingDef,
    MappingParseResult,
    ProjectConfig,
    ProjectSource,
    SourceDef,
    SourceField,
    TargetDef,
    TargetField,
    TransformationDef,
)


# ---------------------------------------------------------------------------
# Factories
# ---------------------------------------------------------------------------

def _make_pr(
    name: str = "m_scd2_test",
    transform_types: list[str] | None = None,
    target_fields: list[tuple[str, str]] | None = None,  # (name, key_type)
) -> MappingParseResult:
    transformations = [
        TransformationDef(name=f"t_{tt.replace(' ', '_')}", type=tt)
        for tt in (transform_types or [])
    ]
    tgt_fields = [
        TargetField(name=n, datatype="string", nullable=(kt == ""), key_type=kt)
        for n, kt in (target_fields or [("ACCT_ID", "PRIMARY KEY"), ("ACCT_NAME", "")])
    ]
    return MappingParseResult(
        file_path=f"/fake/{name}.xml",
        file_hash="abc",
        mapping=MappingDef(name=name),
        sources=[SourceDef(name="SRC.ACCT", fields=[SourceField(name="ID", datatype="integer")])],
        targets=[TargetDef(name="DW.DIM_ACCT", fields=tgt_fields)],
        transformations=transformations,
    )


def _make_scd2_pr(
    name: str = "m_scd2",
    current_flag_col: str | None = "IS_CURRENT",
    eff_start_col: str | None = "EFF_START_DATE",
    eff_end_col: str | None = "EFF_END_DATE",
) -> MappingParseResult:
    target_fields = [("ACCT_ID", "PRIMARY KEY"), ("ACCT_NAME", "")]
    if current_flag_col:
        target_fields.append((current_flag_col, ""))
    if eff_start_col:
        target_fields.append((eff_start_col, ""))
    if eff_end_col:
        target_fields.append((eff_end_col, ""))
    return _make_pr(
        name=name,
        transform_types=["Source Qualifier", "Expression", "Update Strategy"],
        target_fields=target_fields,
    )


def _make_job(prs: list[MappingParseResult]) -> AnalysisJob:
    config = ProjectConfig(
        project=ProjectConfig.ProjectMeta(name="TestProject"),
        source=ProjectSource(type="folder", location="/fake"),
        analysis=AnalysisSettings(),
    )
    return AnalysisJob(
        job_id="test001",
        project_name="TestProject",
        project_config=config,
        status=AnalysisStatus.AWAITING_REVIEW,
        parse_results=prs,
        pattern_groups=[],
        unique_mappings=[],
    )


# ---------------------------------------------------------------------------
# _detect_scd2
# ---------------------------------------------------------------------------

class TestDetectScd2:
    def test_non_scd2_mapping_returns_false(self):
        pr = _make_pr(transform_types=["Source Qualifier", "Expression"])
        is_scd2, checks = _detect_scd2(pr)
        assert is_scd2 is False
        assert checks == []

    def test_update_strategy_detected_as_scd2(self):
        pr = _make_scd2_pr()
        is_scd2, _ = _detect_scd2(pr)
        assert is_scd2 is True

    def test_current_flag_check_generated(self):
        pr = _make_scd2_pr(current_flag_col="IS_CURRENT")
        _, checks = _detect_scd2(pr)
        assert any("IS_CURRENT" in c for c in checks)

    def test_current_flag_variants(self):
        for col in ["CURRENT_FLAG", "ACTIVE_FLAG", "ACTIVE_IND", "IS_ACTIVE", "CURRENT_IND"]:
            pr = _make_scd2_pr(current_flag_col=col)
            _, checks = _detect_scd2(pr)
            assert any(col in c for c in checks), f"Expected {col} in checks"

    def test_eff_date_range_check_generated(self):
        pr = _make_scd2_pr(eff_start_col="EFF_START_DATE", eff_end_col="EFF_END_DATE")
        _, checks = _detect_scd2(pr)
        assert any("EFF_START_DATE" in c or "EFF_END_DATE" in c for c in checks)

    def test_missing_current_flag_generates_warning(self):
        pr = _make_scd2_pr(current_flag_col=None)
        _, checks = _detect_scd2(pr)
        assert any("WARNING" in c or "No current-flag" in c for c in checks)

    def test_missing_eff_dates_generates_warning(self):
        pr = _make_scd2_pr(eff_start_col=None, eff_end_col=None)
        _, checks = _detect_scd2(pr)
        assert any("WARNING" in c or "No effective-date" in c for c in checks)

    def test_row_ratio_check_always_included(self):
        pr = _make_scd2_pr()
        _, checks = _detect_scd2(pr)
        assert any("Row ratio" in c or "≥" in c for c in checks)

    def test_eff_date_name_variants(self):
        for start_col, end_col in [
            ("VALID_FROM", "VALID_TO"),
            ("START_DATE", "END_DATE"),
            ("ROW_START", "ROW_END"),
        ]:
            pr = _make_scd2_pr(eff_start_col=start_col, eff_end_col=end_col)
            _, checks = _detect_scd2(pr)
            assert any(start_col in c or end_col in c for c in checks), \
                f"Expected {start_col}/{end_col} in checks"


# ---------------------------------------------------------------------------
# _build_mapping_reconciliation — SCD2 integration
# ---------------------------------------------------------------------------

class TestBuildMappingReconciliationScd2:
    def test_scd2_pattern_set(self):
        pr = _make_scd2_pr()
        rec = _build_mapping_reconciliation(pr, r".*_ID$")
        assert rec.reconciliation_pattern == "SCD2"

    def test_standard_pattern_unchanged(self):
        pr = _make_pr(transform_types=["Source Qualifier", "Expression"])
        rec = _build_mapping_reconciliation(pr, r".*_ID$")
        assert rec.reconciliation_pattern == "STANDARD"

    def test_row_count_check_suppressed_for_scd2(self):
        pr = _make_scd2_pr()
        rec = _build_mapping_reconciliation(pr, r".*_ID$")
        assert rec.row_count_check is False

    def test_row_count_check_true_for_standard(self):
        pr = _make_pr()
        rec = _build_mapping_reconciliation(pr, r".*_ID$")
        assert rec.row_count_check is True

    def test_scd2_checks_populated(self):
        pr = _make_scd2_pr()
        rec = _build_mapping_reconciliation(pr, r".*_ID$")
        assert len(rec.scd2_checks) > 0

    def test_standard_has_no_scd2_checks(self):
        pr = _make_pr()
        rec = _build_mapping_reconciliation(pr, r".*_ID$")
        assert rec.scd2_checks == []

    def test_scd2_notes_populated(self):
        pr = _make_scd2_pr()
        rec = _build_mapping_reconciliation(pr, r".*_ID$")
        assert "SCD2" in rec.notes


# ---------------------------------------------------------------------------
# Full manifest — mixed SCD2 and STANDARD
# ---------------------------------------------------------------------------

class TestManifestMixedPatterns:
    def test_scd2_and_standard_mappings_coexist(self):
        prs = [
            _make_pr("m_standard"),
            _make_scd2_pr("m_scd2"),
        ]
        job = _make_job(prs)
        manifest = build_reconciliation_manifest(job)
        patterns = {m.mapping_name: m.reconciliation_pattern for m in manifest.mappings}
        assert patterns["m_standard"] == "STANDARD"
        assert patterns["m_scd2"] == "SCD2"

    def test_scd2_count_correct(self):
        prs = [
            _make_pr("m_a"),
            _make_scd2_pr("m_scd2_1"),
            _make_scd2_pr("m_scd2_2"),
        ]
        job = _make_job(prs)
        manifest = build_reconciliation_manifest(job)
        scd2_count = sum(1 for m in manifest.mappings if m.reconciliation_pattern == "SCD2")
        assert scd2_count == 2
