"""Unit tests for the Excel report generator."""
from __future__ import annotations

import io


from app.backend.agents.excel_generator import generate_strategy_workbook
from app.backend.models.schemas import (
    AnalysisJob,
    AnalysisStatus,
    GroupMember,
    PatternGroup,
    ProjectConfig,
    ProjectSource,
    StrategyJSON,
    StrategySummary,
    UniqueMapping,
)


def _make_minimal_job() -> AnalysisJob:
    """Build a minimal AnalysisJob that has enough data for Excel generation."""
    from datetime import datetime, timezone

    cfg = ProjectConfig(
        project=ProjectConfig.ProjectMeta(name="TestProject", version="1.0"),
        source=ProjectSource(type="folder", location="/tmp"),
    )
    group = PatternGroup(
        group_id="g1",
        group_name="DIM Load Group",
        spine_signature="SQ → EXP → TGT",
        members=[
            GroupMember(mapping_name="m_dim_a", variation_tier=1, confidence="HIGH"),
            GroupMember(mapping_name="m_dim_b", variation_tier=1, confidence="HIGH"),
        ],
    )
    unique = UniqueMapping(
        mapping_name="m_complex_one",
        reason="Complex multi-source join",
        risk_flags=[],
    )
    strategy = StrategyJSON(
        project_name="TestProject",
        analysis_job_id="job-001",
        analyzed_at=datetime.now(timezone.utc).isoformat(),
        summary=StrategySummary(
            total_mappings=3,
            pattern_groups=1,
            template_candidates=2,
            unique_mappings=1,
            scope_reduction_pct=67,
        ),
        pattern_groups=[group],
        unique_mappings=[unique],
        execution_order=[["m_dim_a", "m_dim_b"], ["m_complex_one"]],
    )

    job = AnalysisJob(
        job_id="job-001",
        project_name="TestProject",
        project_config=cfg,
        status=AnalysisStatus.APPROVED,
        strategy=strategy,
        pattern_groups=[group],
        unique_mappings=[unique],
    )
    return job


def test_excel_returns_bytesio():
    job = _make_minimal_job()
    result = generate_strategy_workbook(job)
    assert isinstance(result, io.BytesIO)


def test_excel_is_valid_xlsx():
    import openpyxl
    job = _make_minimal_job()
    raw = generate_strategy_workbook(job).getvalue()
    wb = openpyxl.load_workbook(io.BytesIO(raw))
    assert len(wb.sheetnames) >= 1


def test_excel_has_expected_sheets():
    import openpyxl
    job = _make_minimal_job()
    raw = generate_strategy_workbook(job).getvalue()
    wb = openpyxl.load_workbook(io.BytesIO(raw))
    sheet_names_lower = [s.lower() for s in wb.sheetnames]
    assert any(
        "summary" in s or "group" in s or "strategy" in s or "pattern" in s or "mapping" in s
        for s in sheet_names_lower
    )
