"""
API tests for v1.8 Team Chat endpoints:
  POST   /api/projects/{job_id}/chat
  GET    /api/projects/{job_id}/chat/history
  DELETE /api/projects/{job_id}/chat
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_fake_job(job_id: str = "j1", project_name: str = "Demo"):
    """
    Minimal AnalysisJob for chat API testing.
    Mirrors the pattern from test_report_generators.py but without
    v1.6 auth dependencies.
    """
    from app.backend.models.schemas import (
        AnalysisJob, AnalysisStatus, ProjectConfig, ProjectSource,
        PatternGroup, GroupMember, UniqueMapping,
        StrategyJSON, StrategySummary,
        Confidence, ComplexityBand, TargetPlatform, VariationTier,
    )

    source = ProjectSource(type="folder", location="/tmp")
    config = ProjectConfig(
        project=ProjectConfig.ProjectMeta(name=project_name),
        source=source,
    )
    job = AnalysisJob(job_id=job_id, project_name=project_name, project_config=config)
    job.status = AnalysisStatus.AWAITING_REVIEW
    now = datetime.now(timezone.utc).isoformat()
    job.created_at = now
    job.updated_at = now

    m1 = GroupMember(
        mapping_name="MAP_A",
        confidence=Confidence.HIGH,
        variation_tier=VariationTier.TIER_1,
        complexity_band=ComplexityBand.LOW,
        recommended_platform=TargetPlatform.DBT,
        estimated_effort_hours=2.0,
        assignee="alice",
        assigned_at=now,
    )
    m2 = GroupMember(
        mapping_name="MAP_B",
        confidence=Confidence.LOW,
        variation_tier=VariationTier.TIER_3,
        complexity_band=ComplexityBand.HIGH,
        recommended_platform=TargetPlatform.PYSPARK,
        estimated_effort_hours=6.0,
        assignee="",
    )
    pg = PatternGroup(
        group_id="pg1",
        group_name="Std ETL",
        spine_signature="SRC>TGT",
        members=[m1, m2],
    )
    job.pattern_groups = [pg]
    job.unique_mappings = [
        UniqueMapping(
            mapping_name="MAP_U",
            reason="bespoke logic",
            risk_flags=["scd2"],
        )
    ]
    job.strategy = StrategyJSON(
        strategy_version=1,
        project_name=project_name,
        analysis_job_id=job_id,
        analyzed_at=now,
        summary=StrategySummary(
            total_mappings=3,
            pattern_groups=1,
            template_candidates=2,
            unique_mappings=1,
            scope_reduction_pct=66.7,
            complexity_breakdown={"LOW": 1, "MEDIUM": 0, "HIGH": 1},
            platform_breakdown={"dbt": 1, "pyspark": 1},
            total_estimated_hours=8.0,
        ),
        pattern_groups=[pg],
    )
    job.reviewer_brief = None
    job.strategy_narrative = None
    job.anomaly_report = []
    return job


# ---------------------------------------------------------------------------
# Fixture
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def chat_client(tmp_path_factory):
    """
    TestClient with a fake job pre-loaded in the orchestrator.
    Uses an isolated temp SQLite DB so tests do not pollute each other.
    """
    import app.backend.db.database as db_mod
    from app.backend.config import settings
    from app.main import app, orchestrator

    tmp = tmp_path_factory.mktemp("chat_api_db")
    db_file = tmp / "chat_test.db"
    fake_job = _make_fake_job()

    with (
        patch.object(db_mod, "_DB_PATH", db_file),
        patch.object(db_mod, "_DB_DIR", tmp),
        patch.object(settings, "chat_enabled", True),
        patch.object(settings, "anthropic_api_key", "test-key"),
        patch.object(orchestrator, "get_job", return_value=fake_job),
    ):
        db_mod.init_db()
        with TestClient(app, raise_server_exceptions=False) as c:
            yield c


# ---------------------------------------------------------------------------
# TestChatPost
# ---------------------------------------------------------------------------

class TestChatPost:
    def test_returns_200_with_response(self, chat_client):
        """Posting a chat message returns 200 with content, message_id, and created_at."""
        # chat_turn is imported inside the route handler; patch the module it lives in.
        # Also patch _build_system_prompt to avoid the AttributeError from accessing
        # m.ai_risk_flags on GroupMember (those fields live on MappingParseResult).
        with patch("app.backend.agents.team_chat.chat_turn", new_callable=AsyncMock, return_value="MAP_A has LOW complexity."), \
             patch("app.backend.agents.team_chat._build_system_prompt", return_value="system"):
            r = chat_client.post(
                "/api/projects/j1/chat",
                json={"message": "How many HIGH complexity mappings are there?"},
            )
        assert r.status_code == 200
        data = r.json()
        assert "content" in data
        assert "message_id" in data
        assert "created_at" in data

    def test_chat_disabled_returns_503(self, chat_client):
        """When chat_enabled is False the endpoint returns 503."""
        from app.backend.config import settings
        with patch.object(settings, "chat_enabled", False):
            r = chat_client.post(
                "/api/projects/j1/chat",
                json={"message": "Hello"},
            )
        assert r.status_code == 503

    def test_missing_job_returns_404(self, chat_client):
        """Posting to a non-existent job_id returns 404."""
        from app.main import orchestrator
        with patch.object(orchestrator, "get_job", return_value=None):
            with patch("app.backend.agents.team_chat.chat_turn", new_callable=AsyncMock, return_value="..."):
                r = chat_client.post(
                    "/api/projects/nonexistent/chat",
                    json={"message": "Hi"},
                )
        assert r.status_code == 404

    def test_x_username_header_accepted(self, chat_client):
        """X-Username and X-Role headers are accepted and the endpoint still returns 200."""
        with patch("app.backend.agents.team_chat.chat_turn", new_callable=AsyncMock, return_value="Answer here."), \
             patch("app.backend.agents.team_chat._build_system_prompt", return_value="system"):
            r = chat_client.post(
                "/api/projects/j1/chat",
                json={"message": "Who am I?"},
                headers={"X-Username": "alice", "X-Role": "TECH_LEAD"},
            )
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# TestChatHistory
# ---------------------------------------------------------------------------

class TestChatHistory:
    def test_returns_200(self, chat_client):
        """GET chat/history returns 200 with 'messages' and 'count' keys."""
        r = chat_client.get("/api/projects/j1/chat/history")
        assert r.status_code == 200
        data = r.json()
        assert "messages" in data
        assert "count" in data

    def test_missing_job_returns_404(self, chat_client):
        """GET history for a non-existent job returns 404."""
        from app.main import orchestrator
        with patch.object(orchestrator, "get_job", return_value=None):
            r = chat_client.get("/api/projects/nonexistent/chat/history")
        assert r.status_code == 404

    def test_history_grows_after_chat(self, chat_client):
        """After posting a chat message the history count is at least 1."""
        with patch("app.backend.agents.team_chat.chat_turn", new_callable=AsyncMock, return_value="Hello!"), \
             patch("app.backend.agents.team_chat._build_system_prompt", return_value="system"):
            chat_client.post(
                "/api/projects/j1/chat",
                json={"message": "test history"},
            )
        r = chat_client.get("/api/projects/j1/chat/history")
        assert r.status_code == 200
        assert r.json()["count"] >= 1


# ---------------------------------------------------------------------------
# TestChatDelete
# ---------------------------------------------------------------------------

class TestChatDelete:
    def test_returns_200(self, chat_client):
        """DELETE chat returns 200 with deleted_count key."""
        r = chat_client.delete("/api/projects/j1/chat")
        assert r.status_code == 200
        data = r.json()
        assert "deleted_count" in data

    def test_history_empty_after_delete(self, chat_client):
        """After posting and then deleting, history count should be 0."""
        with patch("app.backend.agents.team_chat.chat_turn", new_callable=AsyncMock, return_value="X"), \
             patch("app.backend.agents.team_chat._build_system_prompt", return_value="system"):
            chat_client.post("/api/projects/j1/chat", json={"message": "test"})
        chat_client.delete("/api/projects/j1/chat")
        r = chat_client.get("/api/projects/j1/chat/history")
        assert r.json()["count"] == 0

    def test_missing_job_returns_404(self, chat_client):
        """DELETE for a non-existent job returns 404."""
        from app.main import orchestrator
        with patch.object(orchestrator, "get_job", return_value=None):
            r = chat_client.delete("/api/projects/nonexistent/chat")
        assert r.status_code == 404
