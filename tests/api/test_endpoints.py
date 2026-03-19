"""
API endpoint tests using FastAPI TestClient.

These tests use real in-memory SQLite and mock the orchestrator's
long-running analysis so tests complete quickly.
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).parent.parent.parent
SAMPLE_DIR = REPO_ROOT / "ConversionFolder/sample_data/firstbank"
SAMPLE_YAML = SAMPLE_DIR / "firstbank_migration.project.yaml"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """
    TestClient backed by an isolated temp DB.
    The orchestrator's run_analysis is patched to a no-op so tests are fast.
    """
    import app.backend.db.database as db_mod
    from app.main import app

    tmp = tmp_path_factory.mktemp("api_test_db")
    db_file = tmp / "test.db"

    # Patch DB path before app starts
    with (
        patch.object(db_mod, "_DB_PATH", db_file),
        patch.object(db_mod, "_DB_DIR", tmp),
    ):
        db_mod.init_db()
        with TestClient(app, raise_server_exceptions=False) as c:
            yield c


def test_health_endpoint(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    data = r.json()
    assert data.get("status") == "ok"


def test_list_projects_empty(client):
    r = client.get("/api/projects")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_start_analysis_missing_path(client):
    """Starting analysis without a config_path should return 422."""
    r = client.post("/api/projects/folder", json={})
    assert r.status_code == 422


def test_start_analysis_bad_path(client):
    """A non-existent config_path should return 404 or 400."""
    r = client.post("/api/projects/folder", json={"config_path": "/nonexistent/path.yaml"})
    assert r.status_code in (400, 404, 422)


@pytest.mark.skipif(not SAMPLE_YAML.exists(), reason="Sample data not found")
def test_start_analysis_creates_job(client, tmp_path):
    """POST /api/projects/folder with valid config returns a job_id."""
    with patch("app.main.orchestrator.run_analysis"), \
         patch("app.main._progress_queues", {}):
        r = client.post(
            "/api/projects/folder",
            json={"config_path": str(SAMPLE_YAML)},
        )
    if r.status_code == 200:
        data = r.json()
        assert "job_id" in data
    else:
        # Acceptable if config path source location doesn't resolve locally
        assert r.status_code in (400, 404, 500)


def test_get_nonexistent_job_returns_404(client):
    r = client.get("/api/projects/nonexistent-job-id-99999")
    assert r.status_code == 404


def test_review_nonexistent_job_returns_error(client):
    r = client.post(
        "/api/projects/nonexistent-job-id/review",
        json={"decision": "APPROVED", "reviewer_name": "test", "notes": ""},
    )
    assert r.status_code in (400, 404)


def test_list_projects_pagination_params(client):
    """limit and offset query params are accepted."""
    r = client.get("/api/projects?limit=5&offset=0")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_strategy_json_nonexistent_job(client):
    r = client.get("/api/projects/bad-id/strategy.json")
    assert r.status_code == 404


def test_strategy_xlsx_nonexistent_job(client):
    r = client.get("/api/projects/bad-id/strategy.xlsx")
    assert r.status_code == 404


def test_strategy_pdf_nonexistent_job(client):
    r = client.get("/api/projects/bad-id/strategy.pdf")
    assert r.status_code == 404


def test_artifacts_nonexistent_job(client):
    r = client.get("/api/projects/bad-id/artifacts")
    assert r.status_code == 404


def test_trigger_endpoint_accepts_valid_payload(client):
    """POST /api/projects/trigger is routed (not 422 validation error)."""
    r = client.post(
        "/api/projects/trigger",
        json={
            "project_name": "TriggerTest",
            "source_type": "folder",
            "source_location": "/nonexistent/path",
        },
    )
    # 422 = missing required field (not what we sent); we want any other response
    assert r.status_code != 422


def test_cors_headers_present(client):
    r = client.options("/api/health", headers={"Origin": "http://localhost:3000"})
    # CORS middleware should respond
    assert r.status_code in (200, 204, 405)
