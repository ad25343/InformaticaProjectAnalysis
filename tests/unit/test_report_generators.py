"""
Unit tests for v1.7 report generator modules:
  app/backend/agents/executive_pdf.py
  app/backend/agents/assignment_sheet.py
  app/backend/agents/portfolio_pdf.py
"""
from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO

import openpyxl


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_job(job_id: str = "j1", project_name: str = "Demo", strategy: bool = True):
    from app.backend.models.schemas import (
        AnalysisJob, AnalysisStatus, ProjectConfig, ProjectSource,
        PatternGroup, GroupMember, UniqueMapping,
        StrategyJSON, StrategySummary,
        Confidence, ComplexityBand, TargetPlatform, VariationTier,
    )

    source = ProjectSource(type="folder", location="/tmp")
    config = ProjectConfig(
        project=ProjectConfig.ProjectMeta(name=project_name),
        source=source,
    )
    job = AnalysisJob(job_id=job_id, project_name=project_name, project_config=config)
    job.status = AnalysisStatus.AWAITING_REVIEW
    now = datetime.now(timezone.utc).isoformat()
    job.created_at = now
    job.updated_at = now

    m1 = GroupMember(
        mapping_name="MAP_A",
        confidence=Confidence.HIGH,
        variation_tier=VariationTier.TIER_1,
        complexity_band=ComplexityBand.LOW,
        recommended_platform=TargetPlatform.DBT,
        estimated_effort_hours=2.0,
        assignee="alice",
        assigned_at=now,
    )
    m2 = GroupMember(
        mapping_name="MAP_B",
        confidence=Confidence.LOW,
        variation_tier=VariationTier.TIER_3,
        complexity_band=ComplexityBand.HIGH,
        recommended_platform=TargetPlatform.PYSPARK,
        estimated_effort_hours=6.0,
        assignee="",
    )
    pg = PatternGroup(
        group_id="pg1",
        group_name="Std ETL",
        spine_signature="SRC>TGT",
        members=[m1, m2],
    )
    job.pattern_groups = [pg]
    job.unique_mappings = [
        UniqueMapping(mapping_name="MAP_U", reason="bespoke logic",
                      risk_flags=["scd2"])
    ]

    if strategy:
        job.strategy = StrategyJSON(
            strategy_version=1,
            project_name=project_name,
            analysis_job_id=job_id,
            analyzed_at=now,
            summary=StrategySummary(
                total_mappings=3,
                pattern_groups=1,
                template_candidates=2,
                unique_mappings=1,
                scope_reduction_pct=66.7,
                complexity_breakdown={"LOW": 1, "MEDIUM": 0, "HIGH": 1},
                platform_breakdown={"dbt": 1, "pyspark": 1},
                total_estimated_hours=8.0,
            ),
            pattern_groups=[pg],
        )
    return job


# ---------------------------------------------------------------------------
# Executive PDF
# ---------------------------------------------------------------------------

class TestExecutivePDF:
    def test_returns_bytesio(self):
        from app.backend.agents.executive_pdf import generate_executive_pdf
        job = _make_job()
        buf = generate_executive_pdf(job)
        assert isinstance(buf, BytesIO)

    def test_pdf_magic_bytes(self):
        from app.backend.agents.executive_pdf import generate_executive_pdf
        job = _make_job()
        buf = generate_executive_pdf(job)
        assert buf.read(4) == b"%PDF"

    def test_no_strategy_still_renders(self):
        """generate_executive_pdf must not crash when strategy is None."""
        from app.backend.agents.executive_pdf import generate_executive_pdf
        job = _make_job(strategy=False)
        buf = generate_executive_pdf(job)
        assert buf.read(4) == b"%PDF"

    def test_buffer_at_position_zero(self):
        from app.backend.agents.executive_pdf import generate_executive_pdf
        job = _make_job()
        buf = generate_executive_pdf(job)
        assert buf.tell() == 0

    def test_on_track_signal(self):
        from app.backend.agents.executive_pdf import _compute_signal
        job = _make_job()
        # Manually set high scope reduction and low HIGH complexity
        job.strategy.summary.scope_reduction_pct = 70.0
        job.strategy.summary.complexity_breakdown = {"LOW": 10, "MEDIUM": 2, "HIGH": 1}
        job.strategy.summary.total_mappings = 13
        label, _, _ = _compute_signal(job)
        assert label == "ON TRACK"

    def test_at_risk_signal(self):
        from app.backend.agents.executive_pdf import _compute_signal
        job = _make_job()
        # reduction >= 40 AND 20 < high_pct <= 35 → AT RISK
        # HIGH = 3 out of 10 → high_pct = 30%  (> 20, so not ON TRACK; <= 35, so not BLOCKED)
        job.strategy.summary.scope_reduction_pct = 50.0
        job.strategy.summary.complexity_breakdown = {"LOW": 5, "MEDIUM": 2, "HIGH": 3}
        job.strategy.summary.total_mappings = 10
        label, _, _ = _compute_signal(job)
        assert label == "AT RISK"

    def test_blocked_signal(self):
        from app.backend.agents.executive_pdf import _compute_signal
        job = _make_job()
        # reduction < 40 AND high_pct > 35 → BLOCKED
        job.strategy.summary.scope_reduction_pct = 20.0
        job.strategy.summary.complexity_breakdown = {"LOW": 1, "MEDIUM": 1, "HIGH": 10}
        job.strategy.summary.total_mappings = 12   # high_pct ≈ 83%
        label, _, _ = _compute_signal(job)
        assert label == "BLOCKED"

    def test_no_strategy_signal(self):
        from app.backend.agents.executive_pdf import _compute_signal
        job = _make_job(strategy=False)
        label, _, _ = _compute_signal(job)
        assert label == "NO DATA"


# ---------------------------------------------------------------------------
# Developer Assignment Sheet
# ---------------------------------------------------------------------------

class TestAssignmentSheet:
    def test_returns_bytesio(self):
        from app.backend.agents.assignment_sheet import generate_assignment_sheet
        job = _make_job()
        buf = generate_assignment_sheet(job, viewer_username="alice", is_tech_lead=True)
        assert isinstance(buf, BytesIO)

    def test_xlsx_magic_bytes(self):
        """OOXML .xlsx starts with PK (zip archive)."""
        from app.backend.agents.assignment_sheet import generate_assignment_sheet
        job = _make_job()
        buf = generate_assignment_sheet(job, viewer_username="alice", is_tech_lead=True)
        assert buf.read(2) == b"PK"

    def test_tech_lead_has_multiple_tabs(self):
        from app.backend.agents.assignment_sheet import generate_assignment_sheet
        job = _make_job()
        buf = generate_assignment_sheet(job, viewer_username="lead", is_tech_lead=True)
        buf.seek(0)
        wb = openpyxl.load_workbook(buf)
        sheet_names = wb.sheetnames
        assert len(sheet_names) == 4, f"Expected 4 tabs, got: {sheet_names}"
        assert "All Assignments" in sheet_names
        assert "Assigned" in sheet_names
        assert "Unassigned" in sheet_names
        assert "Summary" in sheet_names

    def test_developer_has_only_my_assignments(self):
        from app.backend.agents.assignment_sheet import generate_assignment_sheet
        job = _make_job()
        buf = generate_assignment_sheet(job, viewer_username="alice", is_tech_lead=False)
        buf.seek(0)
        wb = openpyxl.load_workbook(buf)
        assert wb.sheetnames == ["My Assignments"]

    def test_developer_filtered_rows_correct(self):
        """DEVELOPER view must only include rows assigned to their username."""
        from app.backend.agents.assignment_sheet import generate_assignment_sheet
        job = _make_job()
        buf = generate_assignment_sheet(job, viewer_username="alice", is_tech_lead=False)
        buf.seek(0)
        wb = openpyxl.load_workbook(buf)
        ws = wb["My Assignments"]
        # Row 4 = col headers; data starts at row 5
        data_rows = list(ws.iter_rows(min_row=5, values_only=True))
        # Only MAP_A is assigned to alice
        mapping_names = [r[0] for r in data_rows if r[0]]
        assert "MAP_A" in mapping_names
        assert "MAP_B" not in mapping_names

    def test_tech_lead_all_rows_present(self):
        from app.backend.agents.assignment_sheet import generate_assignment_sheet
        job = _make_job()
        buf = generate_assignment_sheet(job, viewer_username="lead", is_tech_lead=True)
        buf.seek(0)
        wb = openpyxl.load_workbook(buf)
        ws = wb["All Assignments"]
        data_rows = list(ws.iter_rows(min_row=5, values_only=True))
        mapping_names = [r[0] for r in data_rows if r[0]]
        # MAP_A, MAP_B (pattern group) + MAP_U (unique)
        assert "MAP_A" in mapping_names
        assert "MAP_B" in mapping_names
        assert "MAP_U" in mapping_names

    def test_empty_job_no_crash(self):
        from app.backend.agents.assignment_sheet import generate_assignment_sheet
        job = _make_job()
        job.pattern_groups = []
        job.unique_mappings = []
        buf = generate_assignment_sheet(job, viewer_username="", is_tech_lead=True)
        assert buf.read(2) == b"PK"


# ---------------------------------------------------------------------------
# Portfolio PDF
# ---------------------------------------------------------------------------

class TestPortfolioPDF:
    def test_returns_bytesio(self):
        from app.backend.agents.portfolio_pdf import generate_portfolio_pdf
        jobs = [_make_job("j1", "Alpha"), _make_job("j2", "Beta")]
        buf = generate_portfolio_pdf(jobs)
        assert isinstance(buf, BytesIO)

    def test_pdf_magic_bytes(self):
        from app.backend.agents.portfolio_pdf import generate_portfolio_pdf
        buf = generate_portfolio_pdf([_make_job()])
        assert buf.read(4) == b"%PDF"

    def test_empty_list_no_crash(self):
        from app.backend.agents.portfolio_pdf import generate_portfolio_pdf
        buf = generate_portfolio_pdf([])
        assert buf.read(4) == b"%PDF"

    def test_buffer_at_position_zero(self):
        from app.backend.agents.portfolio_pdf import generate_portfolio_pdf
        buf = generate_portfolio_pdf([_make_job()])
        assert buf.tell() == 0

    def test_on_track_signal_all_approved(self):
        from app.backend.agents.portfolio_pdf import _portfolio_signal
        from app.backend.models.schemas import AnalysisStatus
        j1 = _make_job("j1", "A")
        j2 = _make_job("j2", "B")
        j1.status = AnalysisStatus.APPROVED
        j2.status = AnalysisStatus.APPROVED
        label, _, _ = _portfolio_signal([j1, j2])
        assert label == "ON TRACK"

    def test_blocked_signal_with_failures(self):
        from app.backend.agents.portfolio_pdf import _portfolio_signal
        from app.backend.models.schemas import AnalysisStatus
        j1 = _make_job("j1", "A")
        j1.status = AnalysisStatus.FAILED
        label, _, _ = _portfolio_signal([j1])
        assert label == "BLOCKED"

    def test_no_projects_signal(self):
        from app.backend.agents.portfolio_pdf import _portfolio_signal
        label, _, _ = _portfolio_signal([])
        assert label == "NO PROJECTS"

    def test_multiple_projects_renders(self):
        from app.backend.agents.portfolio_pdf import generate_portfolio_pdf
        jobs = [_make_job(f"j{i}", f"Project{i}") for i in range(5)]
        buf = generate_portfolio_pdf(jobs)
        assert buf.read(4) == b"%PDF"
