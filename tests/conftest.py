"""
Shared pytest fixtures for all test modules.
"""
from __future__ import annotations

from pathlib import Path

import pytest

# ── Sample data paths ──────────────────────────────────────────────────────
REPO_ROOT = Path(__file__).parent.parent
SAMPLE_DIR = REPO_ROOT / "ConversionFolder/sample_data/firstbank/all_mappings"
SAMPLE_YAML = REPO_ROOT / "ConversionFolder/sample_data/firstbank/firstbank_migration.project.yaml"


def _pick_sample_xml(name: str) -> Path:
    """Return path to a specific sample XML mapping."""
    p = SAMPLE_DIR / f"{name}.xml"
    if not p.exists():
        pytest.skip(f"Sample XML not found: {p}")
    return p


@pytest.fixture(scope="session")
def sample_xml_path():
    """Path to a simple, well-formed sample mapping XML."""
    return _pick_sample_xml("m_dim_branch_load")


@pytest.fixture(scope="session")
def sample_xml_medium():
    """Path to a medium-complexity sample mapping XML."""
    return _pick_sample_xml("m_fct_daily_transactions")


@pytest.fixture(scope="session")
def sample_yaml_path():
    """Path to the firstbank project YAML config."""
    if not SAMPLE_YAML.exists():
        pytest.skip(f"Sample YAML not found: {SAMPLE_YAML}")
    return SAMPLE_YAML


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    """
    Monkeypatches the database module to use an isolated temp SQLite file.
    Returns the Path to the temp DB.
    """
    import app.backend.db.database as db_mod

    db_file = tmp_path / "test_jobs.db"
    monkeypatch.setattr(db_mod, "_DB_PATH", db_file)
    monkeypatch.setattr(db_mod, "_DB_DIR", tmp_path)
    db_mod.init_db()
    return db_file


@pytest.fixture()
def mock_claude_response(monkeypatch):
    """
    Returns a factory that stubs AsyncAnthropic client methods so that
    real HTTP calls are never made in unit tests.

    Usage::
        def test_something(mock_claude_response):
            mock_claude_response("SIMPLE_CALC")  # sets response text
    """
    import unittest.mock as mock

    patches = []

    def _setup(text: str = "SIMPLE_CALC"):
        msg = mock.MagicMock()
        msg.content = [mock.MagicMock(text=text)]

        async def _fake_create(**kwargs):
            return msg

        patcher = mock.patch(
            "anthropic.AsyncAnthropic.messages",
            new_callable=mock.MagicMock,
        )
        m = patcher.start()
        m.create = _fake_create
        patches.append(patcher)
        return m

    yield _setup

    for p in patches:
        p.stop()
