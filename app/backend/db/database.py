"""
SQLite persistence layer for analysis jobs.

Stores job metadata in scalar columns and the full AnalysisJob state
as a zlib-compressed JSON blob in state_json.
"""

from __future__ import annotations

import base64
import json
import logging
import sqlite3
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

logger = logging.getLogger(__name__)

_COMPRESS_PREFIX = "z:"
_DB_DIR = Path(__file__).resolve().parent.parent.parent / "data"
_DB_PATH = _DB_DIR / "jobs.db"

# Fields stored in the compressed state blob (everything else is a scalar column)
_STATE_FIELDS = frozenset([
    "project_config", "resolved_files", "parse_results",
    "project_graph", "spines", "pattern_groups",
    "unique_mappings", "strategy", "review", "audit_trail",
])


# ---------------------------------------------------------------------------
# Compression helpers
# ---------------------------------------------------------------------------

def _encode_state(state: dict) -> str:
    """Serialize state dict to compressed string: JSON -> zlib -> base64 -> z: prefix."""
    raw = json.dumps(state, separators=(",", ":"), default=str)
    compressed = zlib.compress(raw.encode("utf-8"), level=6)
    encoded = base64.b64encode(compressed).decode("ascii")
    return _COMPRESS_PREFIX + encoded


def _decode_state(stored: str) -> dict:
    """Decompress state string back to dict. Falls back to plain JSON for legacy."""
    if not stored:
        return {}
    try:
        if stored.startswith(_COMPRESS_PREFIX):
            payload = stored[len(_COMPRESS_PREFIX):]
            compressed = base64.b64decode(payload)
            raw = zlib.decompress(compressed)
            return json.loads(raw)
        return json.loads(stored)
    except Exception:
        logger.warning("Failed to decode state, returning empty dict")
        return {}


# ---------------------------------------------------------------------------
# Connection management
# ---------------------------------------------------------------------------

@contextmanager
def _connect() -> Generator[sqlite3.Connection, None, None]:
    """Open a connection with WAL mode and busy timeout."""
    conn = sqlite3.connect(str(_DB_PATH), timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Schema initialization
# ---------------------------------------------------------------------------

def init_db() -> None:
    """Create tables and indices. Safe to call multiple times."""
    _DB_DIR.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                job_id        TEXT PRIMARY KEY,
                project_name  TEXT NOT NULL,
                status        TEXT NOT NULL DEFAULT 'PENDING',
                current_phase INTEGER NOT NULL DEFAULT 0,
                state_json    TEXT NOT NULL DEFAULT '{}',
                created_at    TEXT NOT NULL,
                updated_at    TEXT NOT NULL,
                error         TEXT
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC)"
        )
        # v0.4.0: parse result cache keyed by file content hash
        conn.execute("""
            CREATE TABLE IF NOT EXISTS parse_cache (
                file_hash    TEXT PRIMARY KEY,
                mapping_name TEXT NOT NULL,
                result_json  TEXT NOT NULL,
                created_at   TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id    TEXT PRIMARY KEY,
                username   TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                role       TEXT NOT NULL DEFAULT 'TECH_LEAD',
                full_name  TEXT NOT NULL DEFAULT '',
                is_active  INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                last_login TEXT NOT NULL DEFAULT ''
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chat_messages (
                message_id TEXT PRIMARY KEY,
                job_id     TEXT NOT NULL,
                username   TEXT NOT NULL,
                role       TEXT NOT NULL,
                content    TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_job_id ON chat_messages(job_id, created_at)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS notifications (
                notif_id   TEXT PRIMARY KEY,
                event      TEXT NOT NULL,
                job_id     TEXT NOT NULL,
                title      TEXT NOT NULL,
                body       TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_notif_created ON notifications(created_at DESC)")
    logger.info("Database initialized at %s", _DB_PATH)


# ---------------------------------------------------------------------------
# CRUD operations
# ---------------------------------------------------------------------------

def create_job(
    job_id: str,
    project_name: str,
    status: str,
    current_phase: int,
    state: dict,
    created_at: str,
    updated_at: str,
    error: str | None = None,
) -> None:
    """Insert a new job row."""
    encoded = _encode_state(state)
    with _connect() as conn:
        conn.execute(
            """INSERT INTO jobs
               (job_id, project_name, status, current_phase, state_json,
                created_at, updated_at, error)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (job_id, project_name, status, current_phase, encoded,
             created_at, updated_at, error),
        )


def get_job(job_id: str) -> dict | None:
    """Fetch a job by ID with full decoded state. Returns None if not found."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
        ).fetchone()

    if row is None:
        return None

    result = dict(row)
    result["state"] = _decode_state(result.pop("state_json"))
    return result


def update_job(
    job_id: str,
    *,
    status: str | None = None,
    current_phase: int | None = None,
    state: dict | None = None,
    error: str | None = ...,  # type: ignore[assignment]
) -> None:
    """Update a job. Only provided fields are changed. State is full-replace."""
    updates: list[str] = []
    params: list[Any] = []

    now = datetime.now(timezone.utc).isoformat()
    updates.append("updated_at = ?")
    params.append(now)

    if status is not None:
        updates.append("status = ?")
        params.append(status)

    if current_phase is not None:
        updates.append("current_phase = ?")
        params.append(current_phase)

    if state is not None:
        updates.append("state_json = ?")
        params.append(_encode_state(state))

    if error is not ...:
        updates.append("error = ?")
        params.append(error)

    params.append(job_id)

    with _connect() as conn:
        conn.execute(
            f"UPDATE jobs SET {', '.join(updates)} WHERE job_id = ?",
            params,
        )


def list_jobs(limit: int = 50, offset: int = 0) -> list[dict]:
    """List all jobs (scalar columns only — no state decompression)."""
    with _connect() as conn:
        rows = conn.execute(
            """SELECT job_id, project_name, status, current_phase,
                      created_at, updated_at, error
               FROM jobs ORDER BY created_at DESC LIMIT ? OFFSET ?""",
            (limit, offset),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_job(job_id: str) -> bool:
    """Delete a job. Returns True if a row was deleted."""
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Parse cache CRUD (v0.4.0)
# ---------------------------------------------------------------------------

def get_cached_parse(file_hash: str) -> dict | None:
    """Fetch a cached parse result by file content hash. Returns None if not found."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM parse_cache WHERE file_hash = ?", (file_hash,)
        ).fetchone()
    return dict(row) if row else None


def upsert_cached_parse(
    file_hash: str, mapping_name: str, result_json: str, created_at: str
) -> None:
    """Insert or replace a cached parse result."""
    with _connect() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO parse_cache
               (file_hash, mapping_name, result_json, created_at)
               VALUES (?, ?, ?, ?)""",
            (file_hash, mapping_name, result_json, created_at),
        )


# ---------------------------------------------------------------------------
# Chat CRUD (v1.8)
# ---------------------------------------------------------------------------

def save_chat_message(
    message_id: str,
    job_id: str,
    username: str,
    role: str,
    content: str,
    created_at: str,
) -> None:
    """Persist a chat message turn."""
    with _connect() as conn:
        conn.execute(
            """INSERT INTO chat_messages
               (message_id, job_id, username, role, content, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (message_id, job_id, username, role, content, created_at),
        )


def get_chat_history(job_id: str, limit: int = 100) -> list[dict]:
    """Return chat messages for a job, oldest-first, capped at limit."""
    with _connect() as conn:
        rows = conn.execute(
            """SELECT message_id, job_id, username, role, content, created_at
               FROM chat_messages
               WHERE job_id = ?
               ORDER BY created_at ASC
               LIMIT ?""",
            (job_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def clear_chat_history(job_id: str) -> int:
    """Delete all chat messages for a job. Returns deleted count."""
    with _connect() as conn:
        cursor = conn.execute(
            "DELETE FROM chat_messages WHERE job_id = ?", (job_id,)
        )
        return cursor.rowcount


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------

def insert_notification(notif_id: str, event: str, job_id: str,
                        title: str, body: str, created_at: str) -> None:
    """Persist a new notification."""
    with _connect() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO notifications
               (notif_id, event, job_id, title, body, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (notif_id, event, job_id, title, body, created_at),
        )


def get_notifications(limit: int = 20) -> list[dict]:
    """Return the most recent notifications, newest first."""
    with _connect() as conn:
        rows = conn.execute(
            """SELECT notif_id, event, job_id, title, body, created_at
               FROM notifications
               ORDER BY created_at DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]
