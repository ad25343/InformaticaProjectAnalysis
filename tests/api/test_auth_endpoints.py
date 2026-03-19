"""
API tests for v1.6 auth endpoints:
  POST /api/auth/login
  GET  /api/auth/me
  GET  /api/users
  POST /api/users
  PATCH /api/users/{id}
  DELETE /api/users/{id}

Auth is disabled in production .env by default, so these tests explicitly enable it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


# ---------------------------------------------------------------------------
# Fixture: isolated app with auth ENABLED + populated test user
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def auth_client(tmp_path_factory):
    """TestClient with auth_enabled=True and a seeded TECH_LEAD user."""
    import app.backend.db.database as db_mod
    from app.backend.auth import hash_password
    from app.backend.config import settings
    from app.main import app

    tmp = tmp_path_factory.mktemp("auth_api_db")
    db_file = tmp / "auth_test.db"

    with (
        patch.object(db_mod, "_DB_PATH", db_file),
        patch.object(db_mod, "_DB_DIR", tmp),
        patch.object(settings, "auth_enabled", True),
        patch.object(settings, "jwt_secret", "test-secret-for-ci"),
    ):
        db_mod.init_db()
        # Seed a TECH_LEAD and an ANALYST
        ts = datetime.now(timezone.utc).isoformat()
        db_mod.create_user("lead-1", "admin", hash_password("adminpass"), "TECH_LEAD", "Admin User", ts)
        db_mod.create_user("ana-1", "analyst", hash_password("analystpass"), "ANALYST", "Ann Analyst", ts)

        with TestClient(app, raise_server_exceptions=False) as c:
            yield c


def _login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, f"Login failed: {r.text}"
    return r.json()["access_token"]


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------

class TestLogin:
    def test_valid_login_returns_token(self, auth_client):
        r = auth_client.post("/api/auth/login", json={"username": "admin", "password": "adminpass"})
        assert r.status_code == 200
        body = r.json()
        assert "access_token" in body
        assert body["token_type"] == "bearer"
        assert body["user"]["username"] == "admin"
        assert body["user"]["role"] == "TECH_LEAD"

    def test_wrong_password_returns_401(self, auth_client):
        r = auth_client.post("/api/auth/login", json={"username": "admin", "password": "wrongpassword"})
        assert r.status_code == 401

    def test_unknown_user_returns_401(self, auth_client):
        r = auth_client.post("/api/auth/login", json={"username": "ghost", "password": "pass1234"})
        assert r.status_code == 401

    def test_case_insensitive_username(self, auth_client):
        r = auth_client.post("/api/auth/login", json={"username": "ADMIN", "password": "adminpass"})
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# /api/auth/me
# ---------------------------------------------------------------------------

class TestMe:
    def test_me_with_valid_token(self, auth_client):
        token = _login(auth_client, "admin", "adminpass")
        r = auth_client.get("/api/auth/me", headers=_bearer(token))
        assert r.status_code == 200
        assert r.json()["username"] == "admin"

    def test_me_without_token_returns_401(self, auth_client):
        r = auth_client.get("/api/auth/me")
        assert r.status_code == 401

    def test_me_with_bad_token_returns_401(self, auth_client):
        r = auth_client.get("/api/auth/me", headers={"Authorization": "Bearer notavalidtoken"})
        assert r.status_code == 401


# ---------------------------------------------------------------------------
# /api/users (TECH_LEAD only)
# ---------------------------------------------------------------------------

class TestUsersCRUD:
    def test_list_users_as_tech_lead(self, auth_client):
        token = _login(auth_client, "admin", "adminpass")
        r = auth_client.get("/api/users", headers=_bearer(token))
        assert r.status_code == 200
        usernames = [u["username"] for u in r.json()]
        assert "admin" in usernames
        assert "analyst" in usernames

    def test_list_users_as_analyst_returns_403(self, auth_client):
        token = _login(auth_client, "analyst", "analystpass")
        r = auth_client.get("/api/users", headers=_bearer(token))
        assert r.status_code == 403

    def test_create_user_as_tech_lead(self, auth_client):
        token = _login(auth_client, "admin", "adminpass")
        r = auth_client.post("/api/users", json={
            "username": "newdev",
            "password": "devpass123",
            "role": "DEVELOPER",
            "display_name": "New Dev",
        }, headers=_bearer(token))
        assert r.status_code == 201
        body = r.json()
        assert body["username"] == "newdev"
        assert body["role"] == "DEVELOPER"

    def test_create_duplicate_user_returns_409(self, auth_client):
        token = _login(auth_client, "admin", "adminpass")
        # admin already exists
        r = auth_client.post("/api/users", json={
            "username": "admin",
            "password": "anything",
            "role": "ANALYST",
        }, headers=_bearer(token))
        assert r.status_code == 409

    def test_update_user_role(self, auth_client):
        token = _login(auth_client, "admin", "adminpass")
        # Create a user to update
        r = auth_client.post("/api/users", json={"username": "toupdate", "password": "pass1234", "role": "ANALYST"}, headers=_bearer(token))
        assert r.status_code == 201
        user_id = r.json()["user_id"]

        r2 = auth_client.patch(f"/api/users/{user_id}", json={"role": "MANAGER"}, headers=_bearer(token))
        assert r2.status_code == 200

    def test_deactivate_user(self, auth_client):
        token = _login(auth_client, "admin", "adminpass")
        r = auth_client.post("/api/users", json={"username": "todeactivate", "password": "pass5678", "role": "ANALYST"}, headers=_bearer(token))
        assert r.status_code == 201
        user_id = r.json()["user_id"]

        r2 = auth_client.delete(f"/api/users/{user_id}", headers=_bearer(token))
        assert r2.status_code == 200

    def test_cannot_deactivate_self(self, auth_client):
        token = _login(auth_client, "admin", "adminpass")
        # Get admin's user_id via /me
        me = auth_client.get("/api/auth/me", headers=_bearer(token)).json()
        r = auth_client.delete(f"/api/users/{me['user_id']}", headers=_bearer(token))
        assert r.status_code == 400

    def test_update_nonexistent_user_returns_404(self, auth_client):
        token = _login(auth_client, "admin", "adminpass")
        r = auth_client.patch("/api/users/does-not-exist", json={"role": "ANALYST"}, headers=_bearer(token))
        assert r.status_code == 404
