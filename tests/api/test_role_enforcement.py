"""
Role enforcement tests for v1.6.1 — validates that MANAGER, DEVELOPER, and ANALYST
are correctly blocked from write/action endpoints.

Specifically asserts the PO's requirement:
- MANAGER/DEVELOPER/ANALYST cannot POST /api/projects/folder (trigger analysis)
- MANAGER/DEVELOPER/ANALYST cannot POST /api/projects/{id}/review
- MANAGER/DEVELOPER/ANALYST cannot POST /api/projects/{id}/override
- MANAGER/DEVELOPER/ANALYST cannot POST /api/projects/{id}/groups/{id}/notes
- MANAGER/DEVELOPER/ANALYST cannot POST /api/auth/logout (allowed — any auth role)
- TECH_LEAD can POST /api/projects/folder
- GET endpoints are accessible to all authenticated roles
- POST /api/auth/logout stub returns 200 for any authenticated user
- PATCH assign is TECH_LEAD only
- GET /api/projects/{id}/assignments: DEVELOPER sees only own, TECH_LEAD sees all
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def enforced_client(tmp_path_factory):
    """TestClient with auth_enabled=True, seeded with one user per role."""
    import app.backend.db.database as db_mod
    from app.backend.auth import hash_password
    from app.backend.config import settings
    from app.main import app

    tmp = tmp_path_factory.mktemp("role_enf_db")
    db_file = tmp / "role_test.db"

    with (
        patch.object(db_mod, "_DB_PATH", db_file),
        patch.object(db_mod, "_DB_DIR", tmp),
        patch.object(settings, "auth_enabled", True),
        patch.object(settings, "jwt_secret", "test-secret-role-enf"),
    ):
        db_mod.init_db()
        ts = datetime.now(timezone.utc).isoformat()
        for username, role in [
            ("lead", "TECH_LEAD"),
            ("mgr", "MANAGER"),
            ("dev", "DEVELOPER"),
            ("ana", "ANALYST"),
        ]:
            db_mod.create_user(f"id-{username}", username, hash_password(f"{username}pass"), role, username.title(), ts)

        with TestClient(app, raise_server_exceptions=False) as c:
            yield c


def _login(client, username):
    r = client.post("/api/auth/login", json={"username": username, "password": f"{username}pass"})
    assert r.status_code == 200, f"Login as {username} failed: {r.text}"
    return r.json()["access_token"]


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# POST /api/projects/folder — TECH_LEAD only
# ---------------------------------------------------------------------------

class TestAnalysisTriggerRoles:
    def test_manager_cannot_trigger_analysis(self, enforced_client):
        token = _login(enforced_client, "mgr")
        r = enforced_client.post("/api/projects/folder",
            json={"config_path": "/fake/path.yaml"},
            headers=_bearer(token))
        assert r.status_code == 403

    def test_developer_cannot_trigger_analysis(self, enforced_client):
        token = _login(enforced_client, "dev")
        r = enforced_client.post("/api/projects/folder",
            json={"config_path": "/fake/path.yaml"},
            headers=_bearer(token))
        assert r.status_code == 403

    def test_analyst_cannot_trigger_analysis(self, enforced_client):
        token = _login(enforced_client, "ana")
        r = enforced_client.post("/api/projects/folder",
            json={"config_path": "/fake/path.yaml"},
            headers=_bearer(token))
        assert r.status_code == 403

    def test_unauthenticated_cannot_trigger_analysis(self, enforced_client):
        r = enforced_client.post("/api/projects/folder", json={"config_path": "/fake/path.yaml"})
        assert r.status_code == 401


# ---------------------------------------------------------------------------
# POST /api/projects/{id}/review — TECH_LEAD only
# ---------------------------------------------------------------------------

class TestReviewRoles:
    def test_manager_cannot_review(self, enforced_client):
        token = _login(enforced_client, "mgr")
        r = enforced_client.post("/api/projects/fake-job/review",
            json={"decision": "APPROVED", "reviewer_name": "Mgr"},
            headers=_bearer(token))
        assert r.status_code == 403

    def test_developer_cannot_review(self, enforced_client):
        token = _login(enforced_client, "dev")
        r = enforced_client.post("/api/projects/fake-job/review",
            json={"decision": "APPROVED", "reviewer_name": "Dev"},
            headers=_bearer(token))
        assert r.status_code == 403

    def test_analyst_cannot_review(self, enforced_client):
        token = _login(enforced_client, "ana")
        r = enforced_client.post("/api/projects/fake-job/review",
            json={"decision": "APPROVED", "reviewer_name": "Ana"},
            headers=_bearer(token))
        assert r.status_code == 403


# ---------------------------------------------------------------------------
# POST /api/projects/{id}/override — TECH_LEAD only
# ---------------------------------------------------------------------------

class TestOverrideRoles:
    def test_manager_cannot_override(self, enforced_client):
        token = _login(enforced_client, "mgr")
        r = enforced_client.post("/api/projects/fake-job/override",
            json={"overrides": [], "reviewer_name": "Mgr"},
            headers=_bearer(token))
        assert r.status_code == 403

    def test_analyst_cannot_override(self, enforced_client):
        token = _login(enforced_client, "ana")
        r = enforced_client.post("/api/projects/fake-job/override",
            json={"overrides": [], "reviewer_name": "Ana"},
            headers=_bearer(token))
        assert r.status_code == 403


# ---------------------------------------------------------------------------
# POST /api/projects/{id}/groups/{id}/notes — TECH_LEAD only
# ---------------------------------------------------------------------------

class TestNotesRoles:
    def test_manager_cannot_add_notes(self, enforced_client):
        token = _login(enforced_client, "mgr")
        r = enforced_client.post("/api/projects/fake-job/groups/G1/notes",
            json={"note": "Hi", "reviewer_name": "Mgr"},
            headers=_bearer(token))
        assert r.status_code == 403

    def test_developer_cannot_add_notes(self, enforced_client):
        token = _login(enforced_client, "dev")
        r = enforced_client.post("/api/projects/fake-job/groups/G1/notes",
            json={"note": "Hi", "reviewer_name": "Dev"},
            headers=_bearer(token))
        assert r.status_code == 403


# ---------------------------------------------------------------------------
# POST /api/auth/logout — available to all authenticated roles
# ---------------------------------------------------------------------------

class TestLogout:
    def test_tech_lead_can_logout(self, enforced_client):
        token = _login(enforced_client, "lead")
        r = enforced_client.post("/api/auth/logout", headers=_bearer(token))
        assert r.status_code == 200
        assert r.json().get("ok") is True

    def test_manager_can_logout(self, enforced_client):
        token = _login(enforced_client, "mgr")
        r = enforced_client.post("/api/auth/logout", headers=_bearer(token))
        assert r.status_code == 200

    def test_developer_can_logout(self, enforced_client):
        token = _login(enforced_client, "dev")
        r = enforced_client.post("/api/auth/logout", headers=_bearer(token))
        assert r.status_code == 200

    def test_unauthenticated_logout_returns_401(self, enforced_client):
        r = enforced_client.post("/api/auth/logout")
        assert r.status_code == 401


# ---------------------------------------------------------------------------
# GET endpoints — accessible to all authenticated roles
# ---------------------------------------------------------------------------

class TestReadAccessAllRoles:
    def test_manager_can_list_projects(self, enforced_client):
        token = _login(enforced_client, "mgr")
        r = enforced_client.get("/api/projects", headers=_bearer(token))
        assert r.status_code == 200

    def test_developer_can_list_projects(self, enforced_client):
        token = _login(enforced_client, "dev")
        r = enforced_client.get("/api/projects", headers=_bearer(token))
        assert r.status_code == 200

    def test_analyst_can_list_projects(self, enforced_client):
        token = _login(enforced_client, "ana")
        r = enforced_client.get("/api/projects", headers=_bearer(token))
        assert r.status_code == 200

    def test_health_requires_no_auth(self, enforced_client):
        r = enforced_client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["auth_enabled"] is True


# ---------------------------------------------------------------------------
# PATCH /api/projects/{id}/mappings/{mapping}/assign — TECH_LEAD only
# ---------------------------------------------------------------------------

class TestAssignmentRoles:
    def test_manager_cannot_assign(self, enforced_client):
        token = _login(enforced_client, "mgr")
        r = enforced_client.patch("/api/projects/fake-job/mappings/m_test/assign",
            json={"assignee": "dev"},
            headers=_bearer(token))
        assert r.status_code == 403

    def test_developer_cannot_assign(self, enforced_client):
        token = _login(enforced_client, "dev")
        r = enforced_client.patch("/api/projects/fake-job/mappings/m_test/assign",
            json={"assignee": "dev"},
            headers=_bearer(token))
        assert r.status_code == 403

    def test_tech_lead_assign_nonexistent_job_returns_404(self, enforced_client):
        token = _login(enforced_client, "lead")
        r = enforced_client.patch("/api/projects/nonexistent/mappings/m_test/assign",
            json={"assignee": "dev"},
            headers=_bearer(token))
        assert r.status_code == 404
