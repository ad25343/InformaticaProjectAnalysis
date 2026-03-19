"""Unit tests for the SQLite database layer."""
from __future__ import annotations

from datetime import datetime, timezone


import app.backend.db.database as db


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def test_create_and_get_job(temp_db):
    db.create_job(
        job_id="j1",
        project_name="Proj",
        status="PENDING",
        current_phase=0,
        state={"foo": "bar"},
        created_at=_now(),
        updated_at=_now(),
    )
    row = db.get_job("j1")
    assert row is not None
    assert row["project_name"] == "Proj"
    assert row["state"]["foo"] == "bar"


def test_get_nonexistent_job_returns_none(temp_db):
    assert db.get_job("does_not_exist") is None


def test_update_job_status(temp_db):
    db.create_job("j2", "P", "PENDING", 0, {}, _now(), _now())
    db.update_job("j2", status="RUNNING", current_phase=1)
    row = db.get_job("j2")
    assert row["status"] == "RUNNING"
    assert row["current_phase"] == 1


def test_update_job_state(temp_db):
    db.create_job("j3", "P", "PENDING", 0, {"a": 1}, _now(), _now())
    db.update_job("j3", state={"a": 2, "b": 3})
    row = db.get_job("j3")
    assert row["state"]["a"] == 2
    assert row["state"]["b"] == 3


def test_list_jobs_returns_all(temp_db):
    for i in range(5):
        db.create_job(f"list_{i}", "P", "PENDING", 0, {}, _now(), _now())
    jobs = db.list_jobs()
    ids = [j["job_id"] for j in jobs]
    for i in range(5):
        assert f"list_{i}" in ids


def test_list_jobs_pagination(temp_db):
    for i in range(10):
        db.create_job(f"page_{i}", "P", "PENDING", 0, {}, _now(), _now())
    page1 = db.list_jobs(limit=5, offset=0)
    page2 = db.list_jobs(limit=5, offset=5)
    all_ids = {j["job_id"] for j in page1 + page2}
    # All 10 paginated IDs should be distinct
    assert len(all_ids) == 10


def test_parse_cache_round_trip(temp_db):
    import json
    payload = json.dumps({"mapping_name": "m_test", "sources": []})
    db.upsert_cached_parse("abc123", "m_test", payload, _now())
    result = db.get_cached_parse("abc123")
    assert result is not None
    data = json.loads(result["result_json"])
    assert data["mapping_name"] == "m_test"


def test_parse_cache_miss_returns_none(temp_db):
    assert db.get_cached_parse("nonexistent_hash") is None


def test_parse_cache_upsert_overwrites(temp_db):
    import json
    db.upsert_cached_parse("dup", "m_old", json.dumps({"v": 1}), _now())
    db.upsert_cached_parse("dup", "m_new", json.dumps({"v": 2}), _now())
    result = db.get_cached_parse("dup")
    data = json.loads(result["result_json"])
    assert data["v"] == 2
