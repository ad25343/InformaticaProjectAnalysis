"""
API tests for v1.7 persona-aware report endpoints:
  GET /api/reports/executive
  GET /api/reports/developer
  GET /api/reports/portfolio
  GET /api/reports/{report_type}  (generic router)
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_fake_job(
    job_id: str = "j1",
    project_name: str = "TestBank",
    strategy: bool = True,
):
    """Build a minimal AnalysisJob-like object suitable for report generation."""
    from app.backend.models.schemas import (
        AnalysisJob, AnalysisStatus, ProjectConfig, ProjectSource, StrategySummary, StrategyJSON,
        PatternGroup, GroupMember, UniqueMapping,
        Confidence, ComplexityBand, TargetPlatform, VariationTier,
    )

    source = ProjectSource(type="folder", location="/tmp/maps")
    config = ProjectConfig(
        project=ProjectConfig.ProjectMeta(name=project_name),
        source=source,
    )
    job = AnalysisJob(job_id=job_id, project_name=project_name, project_config=config)
    job.status = AnalysisStatus.AWAITING_REVIEW
    job.created_at = datetime.now(timezone.utc).isoformat()
    job.updated_at = job.created_at

    # Add a pattern group with an assigned member
    member = GroupMember(
        mapping_name="MAP_001",
        confidence=Confidence.HIGH,
        variation_tier=VariationTier.TIER_1,
        complexity_band=ComplexityBand.LOW,
        recommended_platform=TargetPlatform.DBT,
        estimated_effort_hours=4.0,
        assignee="devuser",
        assigned_at=job.created_at,
    )
    member2 = GroupMember(
        mapping_name="MAP_002",
        confidence=Confidence.MEDIUM,
        variation_tier=VariationTier.TIER_2,
        complexity_band=ComplexityBand.HIGH,
        recommended_platform=TargetPlatform.PYSPARK,
        estimated_effort_hours=8.0,
        assignee="",
    )
    pg = PatternGroup(
        group_id="pg1",
        group_name="Std ETL",
        spine_signature="SRC>TRF>TGT",
        members=[member, member2],
    )
    job.pattern_groups = [pg]
    job.unique_mappings = [UniqueMapping(
        mapping_name="MAP_UNIQUE",
        reason="Custom SQL",
        risk_flags=["regex_transform"],
    )]

    if strategy:
        s = StrategyJSON(
            strategy_version=1,
            project_name=project_name,
            analysis_job_id=job_id,
            analyzed_at=job.created_at,
            summary=StrategySummary(
                total_mappings=3,
                pattern_groups=1,
                template_candidates=2,
                unique_mappings=1,
                scope_reduction_pct=66.7,
                complexity_breakdown={"LOW": 1, "MEDIUM": 0, "HIGH": 1},
                platform_breakdown={"dbt": 1, "pyspark": 1},
                total_estimated_hours=12.0,
            ),
            pattern_groups=[pg],
        )
        job.strategy = s

    return job


@pytest.fixture(scope="module")
def report_client(tmp_path_factory):
    """
    TestClient with:
      - auth ENABLED
      - one user per role seeded
      - a fake job pre-loaded in the orchestrator cache
    """
    import app.backend.db.database as db_mod
    from app.backend.auth import hash_password
    from app.backend.config import settings
    from app.main import app, orchestrator

    tmp = tmp_path_factory.mktemp("report_api_db")
    db_file = tmp / "report_test.db"

    fake_job = _make_fake_job()

    with (
        patch.object(db_mod, "_DB_PATH", db_file),
        patch.object(db_mod, "_DB_DIR", tmp),
        patch.object(settings, "auth_enabled", True),
        patch.object(settings, "jwt_secret", "rpt-test-secret"),
        patch.object(orchestrator, "get_job", return_value=fake_job),
        patch.object(orchestrator, "list_jobs", return_value=[fake_job]),
    ):
        db_mod.init_db()
        ts = datetime.now(timezone.utc).isoformat()
        db_mod.create_user("uid-lead", "lead",     hash_password("leadpass"),    "TECH_LEAD", "Lead",    ts)
        db_mod.create_user("uid-mgr",  "mgr",      hash_password("mgrpass"),     "MANAGER",   "Manager", ts)
        db_mod.create_user("uid-dev",  "devuser",   hash_password("devpass"),     "DEVELOPER", "Dev",     ts)
        db_mod.create_user("uid-ana",  "analyst",  hash_password("anapass"),     "ANALYST",   "Ana",     ts)

        with TestClient(app, raise_server_exceptions=False) as c:
            yield c


def _token(client, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


# ---------------------------------------------------------------------------
# Executive Summary PDF
# ---------------------------------------------------------------------------

class TestExecutivePDF:
    def test_tech_lead_can_download(self, report_client):
        tok = _token(report_client, "lead", "leadpass")
        r = report_client.get(
            "/api/reports/executive?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/pdf"
        assert "executive_summary" in r.headers["content-disposition"]

    def test_manager_can_download(self, report_client):
        tok = _token(report_client, "mgr", "mgrpass")
        r = report_client.get(
            "/api/reports/executive?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/pdf"

    def test_developer_forbidden(self, report_client):
        tok = _token(report_client, "devuser", "devpass")
        r = report_client.get(
            "/api/reports/executive?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 403

    def test_analyst_forbidden(self, report_client):
        tok = _token(report_client, "analyst", "anapass")
        r = report_client.get(
            "/api/reports/executive?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 403

    def test_unauthenticated_rejected(self, report_client):
        r = report_client.get("/api/reports/executive?job_id=j1")
        assert r.status_code == 401

    def test_pdf_is_valid_pdf_bytes(self, report_client):
        tok = _token(report_client, "lead", "leadpass")
        r = report_client.get(
            "/api/reports/executive?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        # PDF magic bytes
        assert r.content[:4] == b"%PDF"

    def test_missing_job_returns_404(self, report_client):
        import app.main
        tok = _token(report_client, "lead", "leadpass")
        with patch.object(app.main.orchestrator, "get_job", return_value=None):
            r = report_client.get(
                "/api/reports/executive?job_id=nope",
                headers={"Authorization": f"Bearer {tok}"},
            )
        assert r.status_code == 404


# ---------------------------------------------------------------------------
# Developer Assignment Sheet
# ---------------------------------------------------------------------------

class TestDeveloperSheet:
    def test_tech_lead_gets_all_tabs(self, report_client):
        tok = _token(report_client, "lead", "leadpass")
        r = report_client.get(
            "/api/reports/developer?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        ct = r.headers["content-type"]
        assert "spreadsheetml" in ct or "openxmlformats" in ct
        assert "assignments_all" in r.headers["content-disposition"]

    def test_developer_gets_own_sheet(self, report_client):
        tok = _token(report_client, "devuser", "devpass")
        r = report_client.get(
            "/api/reports/developer?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        assert "devuser" in r.headers["content-disposition"]

    def test_manager_forbidden(self, report_client):
        tok = _token(report_client, "mgr", "mgrpass")
        r = report_client.get(
            "/api/reports/developer?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 403

    def test_analyst_forbidden(self, report_client):
        tok = _token(report_client, "analyst", "anapass")
        r = report_client.get(
            "/api/reports/developer?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 403

    def test_unauthenticated_rejected(self, report_client):
        r = report_client.get("/api/reports/developer?job_id=j1")
        assert r.status_code == 401

    def test_xlsx_magic_bytes(self, report_client):
        """OOXML .xlsx files start with PK (zip magic bytes)."""
        tok = _token(report_client, "lead", "leadpass")
        r = report_client.get(
            "/api/reports/developer?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        assert r.content[:2] == b"PK"

    def test_tech_lead_workbook_has_four_tabs(self, report_client):
        """TECH_LEAD workbook must have exactly 4 tabs including 'Assigned'."""
        import io
        import openpyxl
        tok = _token(report_client, "lead", "leadpass")
        r = report_client.get(
            "/api/reports/developer?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        wb = openpyxl.load_workbook(io.BytesIO(r.content))
        sheet_names = wb.sheetnames
        assert len(sheet_names) == 4, f"Expected 4 tabs, got: {sheet_names}"
        assert "All Assignments" in sheet_names
        assert "Assigned" in sheet_names
        assert "Unassigned" in sheet_names
        assert "Summary" in sheet_names


# ---------------------------------------------------------------------------
# Portfolio PDF
# ---------------------------------------------------------------------------

class TestPortfolioPDF:
    def test_tech_lead_can_download(self, report_client):
        tok = _token(report_client, "lead", "leadpass")
        r = report_client.get(
            "/api/reports/portfolio",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/pdf"
        assert "portfolio" in r.headers["content-disposition"]

    def test_analyst_can_download(self, report_client):
        tok = _token(report_client, "analyst", "anapass")
        r = report_client.get(
            "/api/reports/portfolio",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/pdf"

    def test_manager_forbidden(self, report_client):
        tok = _token(report_client, "mgr", "mgrpass")
        r = report_client.get(
            "/api/reports/portfolio",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 403

    def test_developer_forbidden(self, report_client):
        tok = _token(report_client, "devuser", "devpass")
        r = report_client.get(
            "/api/reports/portfolio",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 403

    def test_unauthenticated_rejected(self, report_client):
        r = report_client.get("/api/reports/portfolio")
        assert r.status_code == 401

    def test_pdf_magic_bytes(self, report_client):
        tok = _token(report_client, "lead", "leadpass")
        r = report_client.get(
            "/api/reports/portfolio",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        assert r.content[:4] == b"%PDF"


# ---------------------------------------------------------------------------
# Generic router /api/reports/{report_type}
# ---------------------------------------------------------------------------

class TestReportRouter:
    def test_unknown_type_returns_400(self, report_client):
        tok = _token(report_client, "lead", "leadpass")
        r = report_client.get(
            "/api/reports/nonexistent?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 400
        assert "Unknown report type" in r.json()["detail"]

    def test_executive_via_router(self, report_client):
        tok = _token(report_client, "mgr", "mgrpass")
        r = report_client.get(
            "/api/reports/executive?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200

    def test_portfolio_via_router(self, report_client):
        tok = _token(report_client, "analyst", "anapass")
        r = report_client.get(
            "/api/reports/portfolio",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200

    def test_developer_wrong_role_via_router(self, report_client):
        """MANAGER cannot access developer report even via generic router."""
        tok = _token(report_client, "mgr", "mgrpass")
        r = report_client.get(
            "/api/reports/developer?job_id=j1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 403

    def test_techlead_alias_requires_job_id(self, report_client):
        tok = _token(report_client, "lead", "leadpass")
        r = report_client.get(
            "/api/reports/techlead",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 400
        assert "job_id" in r.json()["detail"]

    def test_unauthenticated_generic_router(self, report_client):
        r = report_client.get("/api/reports/executive?job_id=j1")
        assert r.status_code == 401

    def test_executive_typed_endpoint_missing_job_id_returns_422(self, report_client):
        """
        /api/reports/executive is a static route — FastAPI enforces the required
        Query(job_id) and returns 422 (Unprocessable Entity) when it is absent.
        """
        tok = _token(report_client, "mgr", "mgrpass")
        r = report_client.get(
            "/api/reports/executive",      # no ?job_id=
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 422

    def test_techlead_via_router_missing_job_id_returns_400(self, report_client):
        """
        'techlead' has no dedicated typed endpoint — it routes through the generic
        router which guards job_id itself and returns a descriptive 400.
        """
        tok = _token(report_client, "lead", "leadpass")
        r = report_client.get(
            "/api/reports/techlead",       # no ?job_id=
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 400
        assert "job_id" in r.json()["detail"]
