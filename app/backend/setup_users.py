"""
First-run setup script for InformaticaProjectAnalysis v1.6 persona auth.

Usage:
    python -m app.backend.setup_users

Creates the first TECH_LEAD account interactively. Safe to re-run — skips
creation if a TECH_LEAD already exists and asks if you want to add another user.
"""

from __future__ import annotations

import getpass
import sys
import uuid
from datetime import datetime, timezone


def _require_deps() -> None:
    """Fail fast if auth deps aren't installed."""
    try:
        import jose  # noqa: F401
        import passlib  # noqa: F401
    except ImportError as exc:
        print(f"ERROR: Missing dependency — {exc}")
        print("Install with:  pip install 'python-jose[cryptography]' 'passlib[bcrypt]'")
        sys.exit(1)


def _prompt_username() -> str:
    while True:
        username = input("Username: ").strip().lower()
        if not username:
            print("  Username cannot be empty.")
            continue
        if len(username) < 3:
            print("  Username must be at least 3 characters.")
            continue
        if not username.replace(".", "").replace("_", "").replace("-", "").isalnum():
            print("  Username may only contain letters, digits, '.', '_', '-'.")
            continue
        return username


def _prompt_password() -> str:
    while True:
        pw = getpass.getpass("Password (min 8 chars): ")
        if len(pw) < 8:
            print("  Password must be at least 8 characters.")
            continue
        confirm = getpass.getpass("Confirm password: ")
        if pw != confirm:
            print("  Passwords do not match.")
            continue
        return pw


def _prompt_role() -> str:
    from app.backend.models.schemas import UserRole  # noqa: PLC0415
    roles = [r.value for r in UserRole]
    print("Role options:", ", ".join(roles))
    while True:
        role = input(f"Role [{UserRole.TECH_LEAD.value}]: ").strip().upper() or UserRole.TECH_LEAD.value
        if role in roles:
            return role
        print(f"  Invalid role. Choose from: {', '.join(roles)}")


def _create_user(username: str, password: str, role: str, display_name: str) -> str:
    from app.backend.auth import hash_password  # noqa: PLC0415
    from app.backend.db import database as db  # noqa: PLC0415

    user_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    db.create_user(
        user_id=user_id,
        username=username,
        password_hash=hash_password(password),
        role=role,
        display_name=display_name,
        created_at=created_at,
    )
    return user_id


def main() -> None:
    _require_deps()

    # Initialize DB (creates tables if absent)
    from app.backend.db import database as db  # noqa: PLC0415
    db.init_db()

    existing_count = db.count_users()
    if existing_count > 0:
        print(f"\nFound {existing_count} existing user(s) in the database.")
        ans = input("Add another user? [y/N]: ").strip().lower()
        if ans != "y":
            print("No changes made.")
            return
    else:
        print("\nNo users found. Creating the first TECH_LEAD account.")
        print("This account will have full administrative access.\n")

    username = _prompt_username()

    # Check for duplicate
    import sqlite3  # noqa: PLC0415
    existing = db.get_user_by_username(username)
    if existing:
        print(f"  ERROR: Username '{username}' already exists.")
        sys.exit(1)

    password = _prompt_password()
    display_name = input("Display name (optional, press Enter to skip): ").strip()

    if existing_count == 0:
        role = "TECH_LEAD"
        print(f"\nCreating user '{username}' with role TECH_LEAD…")
    else:
        role = _prompt_role()
        print(f"\nCreating user '{username}' with role {role}…")

    try:
        user_id = _create_user(username, password, role, display_name)
    except sqlite3.IntegrityError:
        print(f"  ERROR: Username '{username}' already exists.")
        sys.exit(1)

    print(f"  ✓ User created — ID: {user_id}")
    print(f"  Username: {username}")
    print(f"  Role:     {role}")
    if display_name:
        print(f"  Display:  {display_name}")
    print("\nDone. Set AUTH_ENABLED=true in your .env to enforce login.")


if __name__ == "__main__":
    main()
