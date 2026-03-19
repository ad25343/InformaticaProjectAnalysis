"""
Authentication helpers for InformaticaProjectAnalysis v1.6.

Provides:
- bcrypt password hashing / verification (via passlib)
- JWT creation / verification (via python-jose)
- FastAPI dependency: get_current_user (raises 401 on bad/expired token)
- Role-enforcement helpers: require_role(), require_any_role()
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.backend.config import settings
from app.backend.models.schemas import UserPublic, UserRole

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Optional imports — graceful failure if deps not installed
# ---------------------------------------------------------------------------

try:
    from jose import jwt as _jose_jwt  # noqa: F401 — JWTError used only in decode_access_token caller
    _HAS_JOSE = True
except ImportError:
    _HAS_JOSE = False
    logger.warning("python-jose not installed — JWT auth disabled")

try:
    from passlib.context import CryptContext
    _pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
    _HAS_PASSLIB = True
except ImportError:
    _HAS_PASSLIB = False
    logger.warning("passlib[bcrypt] not installed — password hashing disabled")


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_ALGORITHM = "HS256"
_TOKEN_EXPIRE_HOURS = 8
_bearer_scheme = HTTPBearer(auto_error=False)

# ---------------------------------------------------------------------------
# Password helpers
# ---------------------------------------------------------------------------


def hash_password(plain: str) -> str:
    """Hash a plain-text password with bcrypt (12 rounds via passlib default)."""
    if not _HAS_PASSLIB:
        raise RuntimeError("passlib[bcrypt] required for password hashing")
    return _pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Return True if plain matches the bcrypt hash."""
    if not _HAS_PASSLIB:
        raise RuntimeError("passlib[bcrypt] required for password verification")
    return _pwd_context.verify(plain, hashed)


# ---------------------------------------------------------------------------
# JWT helpers
# ---------------------------------------------------------------------------


def create_access_token(user_id: str, username: str, role: str) -> str:
    """Create a signed JWT with user identity and role."""
    if not _HAS_JOSE:
        raise RuntimeError("python-jose required for JWT creation")
    expire = datetime.now(tz=timezone.utc) + timedelta(hours=_TOKEN_EXPIRE_HOURS)
    payload = {
        "sub": user_id,
        "username": username,
        "role": role,
        "exp": expire,
    }
    return _jose_jwt.encode(payload, settings.jwt_secret, algorithm=_ALGORITHM)


def decode_access_token(token: str) -> dict:
    """Decode and verify a JWT. Raises JWTError on failure."""
    if not _HAS_JOSE:
        raise RuntimeError("python-jose required for JWT decoding")
    return _jose_jwt.decode(token, settings.jwt_secret, algorithms=[_ALGORITHM])


# ---------------------------------------------------------------------------
# FastAPI dependency: current user
# ---------------------------------------------------------------------------

def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> UserPublic:
    """
    FastAPI dependency that returns the authenticated UserPublic.

    Raises HTTP 401 if:
    - No token provided
    - Token is invalid / expired
    - Auth is enabled (settings.auth_enabled) and user not found / deactivated
    """
    if not settings.auth_enabled:
        # Auth disabled — return a synthetic TECH_LEAD for backward compat
        return UserPublic(
            user_id="anonymous",
            username="anonymous",
            role=UserRole.TECH_LEAD,
            display_name="Anonymous (auth disabled)",
            is_active=True,
            created_at="",
            last_login_at="",
        )

    _401 = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None:
        raise _401

    try:
        payload = decode_access_token(credentials.credentials)
    except Exception:  # JWTError and jose internal errors
        raise _401

    user_id: str = payload.get("sub", "")
    if not user_id:
        raise _401

    from app.backend.db import database as _db  # noqa: PLC0415
    user = _db.get_user(user_id)
    if user is None or not user.is_active:
        raise _401

    # Update last_login_at lazily (best-effort)
    try:
        _db.touch_user_login(user_id)
    except Exception:
        pass

    return UserPublic(
        user_id=user.user_id,
        username=user.username,
        role=user.role,
        display_name=user.display_name,
        is_active=user.is_active,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )


# ---------------------------------------------------------------------------
# Role enforcement helpers
# ---------------------------------------------------------------------------


def require_role(*roles: UserRole):
    """
    Returns a FastAPI dependency that enforces the caller has one of the given roles.

    Usage::

        @app.post("/api/projects")
        def create_project(current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD))):
            ...
    """
    def _check(current_user: UserPublic = Depends(get_current_user)) -> UserPublic:
        if current_user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{current_user.role}' is not permitted to perform this action",
            )
        return current_user
    return _check


# Convenience aliases
require_tech_lead = require_role(UserRole.TECH_LEAD)
require_tech_lead_or_analyst = require_role(UserRole.TECH_LEAD, UserRole.ANALYST)
require_any_read = require_role(
    UserRole.TECH_LEAD, UserRole.MANAGER, UserRole.DEVELOPER, UserRole.ANALYST
)
