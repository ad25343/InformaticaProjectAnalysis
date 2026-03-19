"""
Unit tests for the reconciliation manifest builder (v1.1).

Tests cover:
- Join key inference from target key fields, hint regex, and generic fallback
- Column check selection and null check derivation
- Suggested SQL generation (plain, with SQL override, with/without join keys)
- Per-group template building (parameterised_by detection)
- Full manifest build from an AnalysisJob
- Excel workbook generation (structure, sheet names, row counts)
"""
from __future__ import annotations

import re
from io import BytesIO

import pytest

from app.backend.agents.reconciliation_builder import (
    _build_mapping_reconciliation,
    _build_suggested_sql,
    _infer_join_keys,
    _infer_null_checks,
    _infer_column_checks,
    build_reconciliation_manifest,
)
from app.backend.models.schemas import (
    AnalysisJob,
    AnalysisSettings,
    AnalysisStatus,
    GroupMember,
    MappingDef,
    MappingParseResult,
    MappingSpine,
    PatternGroup,
    ProjectConfig,
    ProjectSource,
    SourceDef,
    SourceField,
    TableAttribute,
    TargetDef,
    TargetField,
    TransformationDef,
    UniqueMapping,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_parse_result(
    mapping_name: str = "m_test",
    source_tables: list[str] | None = None,
    target_tables: list[str] | None = None,
    source_fields: list[str] | None = None,
    target_fields: list[tuple[str, str]] | None = None,  # (name, key_type)
    sql_override: str | None = None,
) -> MappingParseResult:
    """Minimal MappingParseResult factory for tests."""
    src_fields = [
        SourceField(name=n, datatype="string") for n in (source_fields or ["SRC_ID", "SRC_NAME"])
    ]
    tgt_field_objs = [
        TargetField(name=n, datatype="string", nullable=(kt == ""), key_type=kt)
        for n, kt in (target_fields or [("TGT_ID", "PRIMARY KEY"), ("TGT_NAME", "")])
    ]
    sources = [SourceDef(name=t, fields=src_fields) for t in (source_tables or ["OLTP.CUSTOMER"])]
    targets = [TargetDef(name=t, fields=tgt_field_objs) for t in (target_tables or ["DW.DIM_CUSTOMER"])]

    transformations = []
    if sql_override:
        sq = TransformationDef(
            name="SQ_CUSTOMER",
            type="Source Qualifier",
            table_attributes=[TableAttribute(name="Sql Query", value=sql_override)],
        )
        transformations.append(sq)

    return MappingParseResult(
        file_path=f"/fake/{mapping_name}.xml",
        file_hash="abc123",
        mapping=MappingDef(name=mapping_name),
        sources=sources,
        targets=targets,
        transformations=transformations,
    )


def _make_job(parse_results: list[MappingParseResult]) -> AnalysisJob:
    """Minimal AnalysisJob for manifest building."""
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
        parse_results=parse_results,
        pattern_groups=[],
        unique_mappings=[],
    )


# ---------------------------------------------------------------------------
# _infer_join_keys
# ---------------------------------------------------------------------------

class TestInferJoinKeys:
    def test_primary_key_from_target_field(self):
        pr = _make_parse_result(target_fields=[("CUSTOMER_ID", "PRIMARY KEY"), ("NAME", "")])
        keys = _infer_join_keys(pr, r".*_ID$")
        assert "CUSTOMER_ID" in keys

    def test_hint_regex_applied_to_source(self):
        pr = _make_parse_result(
            source_fields=["ORDER_KEY", "PRODUCT_CODE", "DESCRIPTION"],
            target_fields=[("TGT_COL", "")],
        )
        keys = _infer_join_keys(pr, r".*_KEY$")
        assert "ORDER_KEY" in keys

    def test_generic_id_fallback(self):
        pr = _make_parse_result(
            source_fields=["EMPLOYEE_ID", "FIRST_NAME", "LAST_NAME"],
            target_fields=[("TGT_EMPLOYEE_ID", "")],
        )
        keys = _infer_join_keys(pr, r"NONMATCH_NOTHING")
        assert "EMPLOYEE_ID" in keys

    def test_at_most_five_keys(self):
        fields = [f"COL_{i}_ID" for i in range(20)]
        pr = _make_parse_result(source_fields=fields, target_fields=[("T", "")])
        keys = _infer_join_keys(pr, r".*_ID$")
        assert len(keys) <= 5

    def test_invalid_regex_falls_back_gracefully(self):
        pr = _make_parse_result()
        # Should not raise — invalid regex is caught
        keys = _infer_join_keys(pr, r"[invalid(")
        assert isinstance(keys, list)


# ---------------------------------------------------------------------------
# _infer_null_checks
# ---------------------------------------------------------------------------

class TestInferNullChecks:
    def test_includes_join_keys(self):
        pr = _make_parse_result()
        checks = _infer_null_checks(pr, ["CUSTOMER_ID"])
        assert "CUSTOMER_ID" in checks

    def test_includes_not_null_target_fields(self):
        pr = _make_parse_result(
            target_fields=[("BUS_KEY", "NOT NULL"), ("OPT_COL", "")]
        )
        checks = _infer_null_checks(pr, [])
        assert "BUS_KEY" in checks
        assert "OPT_COL" not in checks

    def test_at_most_eight_checks(self):
        pr = _make_parse_result(
            target_fields=[(f"COL_{i}", "NOT NULL") for i in range(20)]
        )
        checks = _infer_null_checks(pr, [])
        assert len(checks) <= 8


# ---------------------------------------------------------------------------
# _build_suggested_sql
# ---------------------------------------------------------------------------

class TestBuildSuggestedSQL:
    def test_plain_tables(self):
        pr = _make_parse_result(
            source_tables=["SRC.ORDERS"],
            target_tables=["DW.FACT_ORDERS"],
        )
        sql = _build_suggested_sql(pr, ["ORDER_ID"])
        assert "SRC.ORDERS" in sql.source_count
        assert "DW.FACT_ORDERS" in sql.target_count
        assert "ORDER_ID" in sql.mismatch_check

    def test_sql_override_used_in_source_count(self):
        override = "SELECT * FROM SRC.ORDERS JOIN SRC.LINES ON ORDERS.ID = LINES.ORDER_ID"
        pr = _make_parse_result(sql_override=override)
        sql = _build_suggested_sql(pr, [])
        assert override[:50] in sql.source_count or "SELECT COUNT(*) FROM (" in sql.source_count

    def test_no_join_key_produces_comment(self):
        pr = _make_parse_result(source_tables=["SRC.T"], target_tables=["DW.T"])
        sql = _build_suggested_sql(pr, [])
        assert "No join key" in sql.mismatch_check or "COUNT(*)" in sql.mismatch_check

    def test_missing_tables_use_placeholder(self):
        pr = MappingParseResult(
            file_path="/fake/m.xml",
            file_hash="x",
            mapping=MappingDef(name="m_empty"),
        )
        sql = _build_suggested_sql(pr, [])
        assert "<SOURCE_TABLE>" in sql.source_count or "<TARGET_TABLE>" in sql.target_count


# ---------------------------------------------------------------------------
# _build_mapping_reconciliation
# ---------------------------------------------------------------------------

class TestBuildMappingReconciliation:
    def test_basic_fields_populated(self):
        pr = _make_parse_result(
            mapping_name="m_customer",
            source_tables=["OLTP.CUSTOMER"],
            target_tables=["DW.DIM_CUSTOMER"],
            target_fields=[("CUSTOMER_ID", "PRIMARY KEY"), ("FULL_NAME", "")],
        )
        rec = _build_mapping_reconciliation(pr, r".*_ID$")
        assert rec.mapping_name == "m_customer"
        assert "OLTP.CUSTOMER" in rec.source_tables
        assert rec.target_table == "DW.DIM_CUSTOMER"
        assert rec.row_count_check is True
        assert rec.ai_annotated is False

    def test_join_keys_derived(self):
        pr = _make_parse_result(
            target_fields=[("ACCT_ID", "PRIMARY KEY"), ("ACCT_NAME", "")]
        )
        rec = _build_mapping_reconciliation(pr, r".*_ID$")
        assert "ACCT_ID" in rec.join_key

    def test_null_checks_include_keys(self):
        pr = _make_parse_result(
            target_fields=[("CUST_ID", "PRIMARY KEY"), ("EMAIL", "NOT NULL")]
        )
        rec = _build_mapping_reconciliation(pr, r".*_ID$")
        assert "CUST_ID" in rec.null_checks


# ---------------------------------------------------------------------------
# build_reconciliation_manifest (full integration)
# ---------------------------------------------------------------------------

class TestBuildReconciliationManifest:
    def test_manifest_has_entry_per_mapping(self):
        prs = [
            _make_parse_result("m_one"),
            _make_parse_result("m_two"),
            _make_parse_result("m_three"),
        ]
        job = _make_job(prs)
        manifest = build_reconciliation_manifest(job)
        assert manifest.mapping_count == 3
        names = {m.mapping_name for m in manifest.mappings}
        assert {"m_one", "m_two", "m_three"} == names

    def test_manifest_job_id_and_project_name(self):
        job = _make_job([_make_parse_result("m_only")])
        manifest = build_reconciliation_manifest(job)
        assert manifest.job_id == "test001"
        assert manifest.project_name == "TestProject"

    def test_group_templates_built_for_groups_with_two_plus_members(self):
        pr1 = _make_parse_result("m_a", source_tables=["SRC.A"], target_tables=["DW.A"])
        pr2 = _make_parse_result("m_b", source_tables=["SRC.B"], target_tables=["DW.B"])
        job = _make_job([pr1, pr2])
        # Create a group with 2 members
        job.pattern_groups = [PatternGroup(
            group_id="g1",
            group_name="Load Group",
            spine_signature="SQ → EXP → TARGET",
            members=[
                GroupMember(mapping_name="m_a"),
                GroupMember(mapping_name="m_b"),
            ],
        )]
        manifest = build_reconciliation_manifest(job)
        assert len(manifest.group_templates) == 1
        assert manifest.group_templates[0].group_id == "g1"

    def test_single_member_group_excluded_from_templates(self):
        pr = _make_parse_result("m_solo")
        job = _make_job([pr])
        job.pattern_groups = [PatternGroup(
            group_id="g_solo",
            group_name="Solo",
            spine_signature="SQ → TARGET",
            members=[GroupMember(mapping_name="m_solo")],
        )]
        manifest = build_reconciliation_manifest(job)
        assert len(manifest.group_templates) == 0

    def test_empty_parse_results_produces_empty_manifest(self):
        job = _make_job([])
        manifest = build_reconciliation_manifest(job)
        assert manifest.mapping_count == 0
        assert manifest.mappings == []

    def test_group_template_parameterised_by_source_and_target(self):
        """Groups with different source/target tables should be parameterised by both."""
        pr1 = _make_parse_result("m_a", source_tables=["SRC.TABLE_A"], target_tables=["DW.A"])
        pr2 = _make_parse_result("m_b", source_tables=["SRC.TABLE_B"], target_tables=["DW.B"])
        job = _make_job([pr1, pr2])
        job.pattern_groups = [PatternGroup(
            group_id="g1",
            group_name="Trunc Load",
            spine_signature="SQ → TARGET",
            members=[GroupMember(mapping_name="m_a"), GroupMember(mapping_name="m_b")],
        )]
        manifest = build_reconciliation_manifest(job)
        params = manifest.group_templates[0].parameterised_by
        assert "source_table" in params
        assert "target_table" in params


# ---------------------------------------------------------------------------
# Excel generation
# ---------------------------------------------------------------------------

class TestReconciliationXlsx:
    def test_generates_bytes(self):
        from app.backend.agents.reconciliation_xlsx import generate_reconciliation_xlsx
        from app.backend.models.schemas import ReconciliationManifest, MappingReconciliation

        manifest = ReconciliationManifest(
            job_id="j1",
            project_name="P",
            generated_at="2026-01-01T00:00:00Z",
            mapping_count=2,
            mappings=[
                MappingReconciliation(
                    mapping_name="m_one",
                    source_tables=["SRC.T"],
                    target_table="DW.T",
                    join_key=["ID"],
                    column_checks=["COL_A", "COL_B"],
                    null_checks=["ID"],
                ),
                MappingReconciliation(
                    mapping_name="m_two",
                    source_tables=["SRC.U"],
                    target_table="DW.U",
                    join_key=["UUID"],
                    column_checks=["COL_X"],
                    null_checks=["UUID"],
                    notes="Complex join — validate cardinality",
                    ai_annotated=True,
                ),
            ],
        )
        buf = generate_reconciliation_xlsx(manifest)
        assert isinstance(buf, BytesIO)
        data = buf.getvalue()
        assert len(data) > 100  # non-trivial file

    def test_correct_sheets(self):
        from app.backend.agents.reconciliation_xlsx import generate_reconciliation_xlsx
        from app.backend.models.schemas import ReconciliationManifest
        import openpyxl

        manifest = ReconciliationManifest(
            job_id="j1", project_name="P",
            generated_at="2026-01-01T00:00:00Z", mapping_count=0,
        )
        buf = generate_reconciliation_xlsx(manifest)
        wb = openpyxl.load_workbook(buf)
        assert "Mapping Checks" in wb.sheetnames
        assert "Group Templates" in wb.sheetnames
        assert "Suggested SQL" in wb.sheetnames

    def test_row_count_matches_manifest(self):
        from app.backend.agents.reconciliation_xlsx import generate_reconciliation_xlsx
        from app.backend.models.schemas import ReconciliationManifest, MappingReconciliation
        import openpyxl

        mappings = [
            MappingReconciliation(mapping_name=f"m_{i}", target_table=f"DW.T{i}")
            for i in range(5)
        ]
        manifest = ReconciliationManifest(
            job_id="j2", project_name="P",
            generated_at="2026-01-01T00:00:00Z",
            mapping_count=5,
            mappings=mappings,
        )
        buf = generate_reconciliation_xlsx(manifest)
        wb = openpyxl.load_workbook(buf)
        ws = wb["Mapping Checks"]
        # Header row + 5 data rows
        assert ws.max_row == 6
