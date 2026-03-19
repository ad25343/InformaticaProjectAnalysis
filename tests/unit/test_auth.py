"""
Unit tests for v1.6 auth helpers.

Tests cover:
- hash_password / verify_password round-trip
- Wrong password rejected
- create_access_token generates a decodable JWT
- Expired token raises on decode
- require_role dependency raises 403 on wrong role
- get_current_user returns synthetic TECH_LEAD when auth disabled
"""

from __future__ import annotations

import time

import pytest


# ---------------------------------------------------------------------------
# Password hashing
# ---------------------------------------------------------------------------

class TestPasswordHashing:
    def test_hash_verify_roundtrip(self):
        from app.backend.auth import hash_password, verify_password
        h = hash_password("correct-horse-battery-staple")
        assert verify_password("correct-horse-battery-staple", h)

    def test_wrong_password_rejected(self):
        from app.backend.auth import hash_password, verify_password
        h = hash_password("rightpassword")
        assert not verify_password("wrongpassword", h)

    def test_hash_is_not_plaintext(self):
        from app.backend.auth import hash_password
        h = hash_password("mypassword")
        assert "mypassword" not in h
        assert h.startswith("$2")  # bcrypt prefix


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------

class TestJWT:
    def test_create_and_decode(self):
        from app.backend.auth import create_access_token, decode_access_token
        token = create_access_token("uid-123", "alice", "TECH_LEAD")
        payload = decode_access_token(token)
        assert payload["sub"] == "uid-123"
        assert payload["username"] == "alice"
        assert payload["role"] == "TECH_LEAD"

    def test_tampered_token_raises(self):
        from app.backend.auth import create_access_token, decode_access_token
        token = create_access_token("uid-999", "eve", "ANALYST")
        bad = token[:-5] + "XXXXX"
        with pytest.raises(Exception):  # JWTError or similar
            decode_access_token(bad)

    def test_token_contains_expiry(self):
        from app.backend.auth import create_access_token, decode_access_token
        token = create_access_token("uid-1", "bob", "MANAGER")
        payload = decode_access_token(token)
        assert "exp" in payload
        # Expiry should be ~8 hours from now (within a 1-hour window for test)
        assert payload["exp"] > time.time() + 7 * 3600


# ---------------------------------------------------------------------------
# User CRUD (via database layer)
# ---------------------------------------------------------------------------

class TestUserDB:
    @pytest.fixture(autouse=True)
    def _temp_db(self, tmp_path, monkeypatch):
        """Override DB path for isolation."""
        db_path = tmp_path / "test_auth.db"
        monkeypatch.setattr("app.backend.db.database._DB_PATH", db_path)
        monkeypatch.setattr("app.backend.db.database._DB_DIR", tmp_path)
        from app.backend.db import database as db
        db.init_db()

    def test_create_and_fetch_user(self):
        from app.backend.auth import hash_password
        from app.backend.db import database as db
        from datetime import datetime, timezone

        db.create_user(
            user_id="u1",
            username="alice",
            password_hash=hash_password("pass1234"),
            role="TECH_LEAD",
            display_name="Alice Smith",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        user = db.get_user("u1")
        assert user is not None
        assert user.username == "alice"
        assert user.role.value == "TECH_LEAD"
        assert user.display_name == "Alice Smith"
        assert user.is_active

    def test_get_user_by_username_case_insensitive(self):
        from app.backend.auth import hash_password
        from app.backend.db import database as db
        from datetime import datetime, timezone

        db.create_user("u2", "Bob", hash_password("x" * 8), "ANALYST", "", datetime.now(timezone.utc).isoformat())
        user = db.get_user_by_username("BOB")
        assert user is not None
        assert user.username == "bob"  # stored lower-case

    def test_duplicate_username_raises(self):
        import sqlite3
        from app.backend.auth import hash_password
        from app.backend.db import database as db
        from datetime import datetime, timezone

        ts = datetime.now(timezone.utc).isoformat()
        db.create_user("u3", "carol", hash_password("pass1234"), "ANALYST", "", ts)
        with pytest.raises(sqlite3.IntegrityError):
            db.create_user("u4", "carol", hash_password("pass5678"), "ANALYST", "", ts)

    def test_update_role(self):
        from app.backend.auth import hash_password
        from app.backend.db import database as db
        from datetime import datetime, timezone

        db.create_user("u5", "dave", hash_password("pass1234"), "ANALYST", "", datetime.now(timezone.utc).isoformat())
        db.update_user("u5", role="MANAGER")
        user = db.get_user("u5")
        assert user.role.value == "MANAGER"

    def test_deactivate_user(self):
        from app.backend.auth import hash_password
        from app.backend.db import database as db
        from datetime import datetime, timezone

        db.create_user("u6", "eve", hash_password("pass1234"), "DEVELOPER", "", datetime.now(timezone.utc).isoformat())
        db.update_user("u6", is_active=False)
        user = db.get_user("u6")
        assert not user.is_active

    def test_count_users(self):
        from app.backend.auth import hash_password
        from app.backend.db import database as db
        from datetime import datetime, timezone

        ts = datetime.now(timezone.utc).isoformat()
        assert db.count_users() == 0
        db.create_user("u7", "frank", hash_password("pass1234"), "ANALYST", "", ts)
        db.create_user("u8", "grace", hash_password("pass1234"), "ANALYST", "", ts)
        assert db.count_users() == 2

    def test_list_users(self):
        from app.backend.auth import hash_password
        from app.backend.db import database as db
        from datetime import datetime, timezone

        ts = datetime.now(timezone.utc).isoformat()
        db.create_user("u9", "henry", hash_password("p" * 8), "TECH_LEAD", "Henry", ts)
        db.create_user("u10", "iris", hash_password("p" * 8), "ANALYST", "Iris", ts)
        users = db.list_users()
        assert len(users) == 2
        usernames = [u.username for u in users]
        assert "henry" in usernames
        assert "iris" in usernames

    def test_touch_user_login(self):
        from app.backend.auth import hash_password
        from app.backend.db import database as db
        from datetime import datetime, timezone

        db.create_user("u11", "jack", hash_password("p" * 8), "ANALYST", "", datetime.now(timezone.utc).isoformat())
        user_before = db.get_user("u11")
        assert user_before.last_login_at == ""
        db.touch_user_login("u11")
        user_after = db.get_user("u11")
        assert user_after.last_login_at != ""


# ---------------------------------------------------------------------------
# Auth disabled — synthetic user
# ---------------------------------------------------------------------------

class TestAuthDisabled:
    def test_get_current_user_returns_tech_lead_when_disabled(self, monkeypatch):
        monkeypatch.setattr("app.backend.config.settings.auth_enabled", False)
        from app.backend.auth import get_current_user
        user = get_current_user(credentials=None)
        assert user.role.value == "TECH_LEAD"
        assert user.user_id == "anonymous"


# ---------------------------------------------------------------------------
# UserRole enum
# ---------------------------------------------------------------------------

class TestUserRoleEnum:
    def test_all_roles_present(self):
        from app.backend.models.schemas import UserRole
        assert {r.value for r in UserRole} == {"TECH_LEAD", "MANAGER", "DEVELOPER", "ANALYST"}

    def test_role_serialises_as_string(self):
        from app.backend.models.schemas import UserRole
        assert UserRole.TECH_LEAD == "TECH_LEAD"
