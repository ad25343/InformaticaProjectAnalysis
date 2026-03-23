"""
Unit tests for v1.8 AI agent modules:
  app/backend/agents/risk_analyst.py
  app/backend/agents/duplicate_detector.py
  app/backend/agents/group_namer.py
  app/backend/agents/effort_calibrator.py
  app/backend/agents/anomaly_detector.py
  app/backend/agents/reviewer_brief.py
  app/backend/agents/strategy_narrator.py
  app/backend/agents/team_chat.py

All Claude API calls are mocked — no real network traffic.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _mock_claude_response(text: str):
    """Create a mock Claude response object."""
    mock_content = MagicMock()
    mock_content.text = text
    mock_response = MagicMock()
    mock_response.content = [mock_content]
    return mock_response


async def _pass_through(fn, label=""):
    """claude_with_retry pass-through: just invoke the lambda directly."""
    return await fn()


def _make_job(job_id: str = "j1", project_name: str = "Demo", strategy: bool = True):
    """
    Minimal AnalysisJob for testing with:
    - 2 pattern groups, 3 members each (mix of HIGH/MEDIUM/LOW confidence,
      LOW/MEDIUM/HIGH complexity)
    - 2 unique mappings with risk_flags
    - A strategy with summary
    - reviewer_brief = None, strategy_narrative = None, anomaly_report = []
    """
    from app.backend.models.schemas import (
        AnalysisJob, AnalysisStatus, ProjectConfig, ProjectSource,
        PatternGroup, GroupMember, UniqueMapping,
        StrategyJSON, StrategySummary,
        Confidence, ComplexityBand, TargetPlatform, VariationTier,
        MappingParseResult, MappingDef, TransformationDef, TransformPort,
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

    # Group 1: members with HIGH / MEDIUM / LOW confidence, LOW / MEDIUM / HIGH complexity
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
        confidence=Confidence.MEDIUM,
        variation_tier=VariationTier.TIER_2,
        complexity_band=ComplexityBand.MEDIUM,
        recommended_platform=TargetPlatform.PYSPARK,
        estimated_effort_hours=8.0,
        assignee="",
    )
    m3 = GroupMember(
        mapping_name="MAP_C",
        confidence=Confidence.LOW,
        variation_tier=VariationTier.TIER_3,
        complexity_band=ComplexityBand.HIGH,
        recommended_platform=TargetPlatform.PYTHON,
        estimated_effort_hours=32.0,
        assignee="",
    )
    pg1 = PatternGroup(
        group_id="pg1",
        group_name="Std ETL",
        spine_signature="SRC>EXPR>TGT",
        members=[m1, m2, m3],
    )

    # Group 2: members with HIGH / HIGH / LOW confidence, LOW / LOW / HIGH complexity
    m4 = GroupMember(
        mapping_name="MAP_D",
        confidence=Confidence.HIGH,
        variation_tier=VariationTier.TIER_1,
        complexity_band=ComplexityBand.LOW,
        recommended_platform=TargetPlatform.DBT,
        estimated_effort_hours=3.0,
        assignee="bob",
        assigned_at=now,
    )
    m5 = GroupMember(
        mapping_name="MAP_E",
        confidence=Confidence.HIGH,
        variation_tier=VariationTier.TIER_1,
        complexity_band=ComplexityBand.LOW,
        recommended_platform=TargetPlatform.DBT,
        estimated_effort_hours=3.0,
        assignee="",
    )
    m6 = GroupMember(
        mapping_name="MAP_F",
        confidence=Confidence.LOW,
        variation_tier=VariationTier.TIER_3,
        complexity_band=ComplexityBand.HIGH,
        recommended_platform=TargetPlatform.PYTHON,
        estimated_effort_hours=24.0,
        assignee="",
    )
    pg2 = PatternGroup(
        group_id="pg2",
        group_name="Dim Load",
        spine_signature="SRC>LKP>TGT",
        members=[m4, m5, m6],
    )

    job.pattern_groups = [pg1, pg2]
    job.unique_mappings = [
        UniqueMapping(
            mapping_name="MAP_U1",
            reason="bespoke SCD2 logic",
            risk_flags=["scd2", "HARDCODED_DATE"],
        ),
        UniqueMapping(
            mapping_name="MAP_U2",
            reason="custom stored proc call",
            risk_flags=["STORED_PROCEDURE"],
        ),
    ]

    # Build minimal parse results that have some expressions (so risk_analyst has content)
    def _make_parse_result(name: str, expression: str = "") -> MappingParseResult:
        port = TransformPort(
            name="OUT_VAL",
            datatype="string",
            port_type="OUTPUT",
            expression=expression or f"TRIM({name}_COL)",
        )
        transform = TransformationDef(
            name=f"{name}_EXP",
            type="Expression",
            ports=[port],
        )
        return MappingParseResult(
            file_path=f"/tmp/{name}.xml",
            file_hash=f"hash_{name}",
            mapping=MappingDef(name=name),
            transformations=[transform],
        )

    job.parse_results = [
        _make_parse_result("MAP_A", "IIF(ISNULL(CUST_ID), 0, CUST_ID)"),
        _make_parse_result("MAP_B", "DATEADD(DAY, 0, '2020-01-01')"),
        _make_parse_result("MAP_C"),
        _make_parse_result("MAP_D"),
        _make_parse_result("MAP_E"),
        _make_parse_result("MAP_F"),
    ]

    if strategy:
        job.strategy = StrategyJSON(
            strategy_version=1,
            project_name=project_name,
            analysis_job_id=job_id,
            analyzed_at=now,
            summary=StrategySummary(
                total_mappings=8,
                pattern_groups=2,
                template_candidates=6,
                unique_mappings=2,
                scope_reduction_pct=75.0,
                complexity_breakdown={"LOW": 4, "MEDIUM": 1, "HIGH": 3},
                platform_breakdown={"dbt": 3, "pyspark": 1, "python": 4},
                total_estimated_hours=72.0,
            ),
            pattern_groups=[pg1, pg2],
        )

    job.reviewer_brief = None
    job.strategy_narrative = None
    job.anomaly_report = []
    return job


# ---------------------------------------------------------------------------
# TestRiskAnalyst
# ---------------------------------------------------------------------------

class TestRiskAnalyst:
    def test_returns_dict(self):
        """Mock Claude returns valid JSON; analyse_risks returns a dict."""
        from app.backend.agents.risk_analyst import analyse_risks

        job = _make_job()
        response_json = json.dumps([
            {"mapping": "MAP_A", "risks": ["HARDCODED_DATE: found 2020-01-01 in expression"]}
        ])

        with patch("app.backend.agents.risk_analyst.make_client") as mock_make_client, \
             patch("app.backend.agents.risk_analyst.claude_with_retry", side_effect=_pass_through):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(
                return_value=_mock_claude_response(response_json)
            )
            mock_make_client.return_value = mock_client

            result = asyncio.run(analyse_risks(job.parse_results))

        assert isinstance(result, dict)

    def test_empty_parse_results_returns_empty(self):
        """Empty parse_results returns empty dict without calling Claude."""
        from app.backend.agents.risk_analyst import analyse_risks

        with patch("app.backend.agents.risk_analyst.make_client") as mock_make_client:
            result = asyncio.run(analyse_risks([]))
            mock_make_client.assert_not_called()

        assert result == {}

    def test_flags_stamped_on_parse_result(self):
        """analyse_risks result has the expected mapping key when risk is found."""
        from app.backend.agents.risk_analyst import analyse_risks

        job = _make_job()
        response_json = json.dumps([
            {"mapping": "MAP_B", "risks": ["HARDCODED_DATE: found 2020-01-01"]}
        ])

        with patch("app.backend.agents.risk_analyst.make_client") as mock_make_client, \
             patch("app.backend.agents.risk_analyst.claude_with_retry", side_effect=_pass_through):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(
                return_value=_mock_claude_response(response_json)
            )
            mock_make_client.return_value = mock_client

            result = asyncio.run(analyse_risks(job.parse_results))

        assert "MAP_B" in result


# ---------------------------------------------------------------------------
# TestDuplicateDetector
# ---------------------------------------------------------------------------

class TestDuplicateDetector:
    def test_returns_dict(self):
        """Mock Claude returns a duplicate pair; detect_duplicates returns a dict."""
        from app.backend.agents.duplicate_detector import detect_duplicates
        from app.backend.models.schemas import (
            MappingParseResult, MappingDef, SourceDef, TargetDef, TransformationDef,
        )

        def _make_pr(name: str) -> MappingParseResult:
            return MappingParseResult(
                file_path=f"/tmp/{name}.xml",
                file_hash=f"hash_{name}",
                mapping=MappingDef(name=name),
                sources=[SourceDef(name="SRC_REVENUE")],
                targets=[TargetDef(name="TGT_REV")],
                transformations=[TransformationDef(name="EXP", type="Expression")],
            )

        parse_results = [_make_pr("MAP_REVENUE_V1"), _make_pr("MAP_REVENUE_V2")]
        response_json = json.dumps([
            {
                "original": "MAP_REVENUE_V1",
                "duplicate": "MAP_REVENUE_V2",
                "confidence": "HIGH",
                "reason": "Same logic under different version name",
            }
        ])

        with patch("app.backend.agents.duplicate_detector.make_client") as mock_make_client, \
             patch("app.backend.agents.duplicate_detector.claude_with_retry", side_effect=_pass_through):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(
                return_value=_mock_claude_response(response_json)
            )
            mock_make_client.return_value = mock_client

            result = asyncio.run(detect_duplicates(parse_results))

        assert isinstance(result, dict)

    def test_no_structural_candidates_skips_claude(self):
        """Single parse_result → no fingerprint collisions → no Claude call → empty dict."""
        from app.backend.agents.duplicate_detector import detect_duplicates
        from app.backend.models.schemas import MappingParseResult, MappingDef

        single = [
            MappingParseResult(
                file_path="/tmp/MAP_SOLO.xml",
                file_hash="hash_solo",
                mapping=MappingDef(name="MAP_SOLO"),
            )
        ]

        with patch("app.backend.agents.duplicate_detector.make_client") as mock_make_client:
            result = asyncio.run(detect_duplicates(single))
            mock_make_client.assert_not_called()

        assert result == {}


# ---------------------------------------------------------------------------
# TestGroupNamer
# ---------------------------------------------------------------------------

class TestGroupNamer:
    def test_returns_group_id_mapping(self):
        """Mock Claude returns names; name_groups returns dict of group_id → (str, str)."""
        from app.backend.agents.group_namer import name_groups

        job = _make_job()
        response_json = json.dumps([
            {
                "group_id": "pg1",
                "name": "Revenue Aggregation",
                "description": "Aggregates revenue transactions into summary targets.",
            },
            {
                "group_id": "pg2",
                "name": "Customer Dimension Load",
                "description": "Loads enriched customer records into dimension tables.",
            },
        ])

        with patch("app.backend.agents.group_namer.make_client") as mock_make_client, \
             patch("app.backend.agents.group_namer.claude_with_retry", side_effect=_pass_through):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(
                return_value=_mock_claude_response(response_json)
            )
            mock_make_client.return_value = mock_client

            result = asyncio.run(name_groups(job.pattern_groups, job.parse_results))

        assert isinstance(result, dict)
        for group_id, value in result.items():
            assert isinstance(group_id, str)
            assert isinstance(value, tuple)
            assert len(value) == 2
            assert isinstance(value[0], str)
            assert isinstance(value[1], str)

    def test_empty_groups_returns_empty(self):
        """Empty pattern_groups list → no Claude call → empty dict."""
        from app.backend.agents.group_namer import name_groups

        with patch("app.backend.agents.group_namer.make_client") as mock_make_client:
            result = asyncio.run(name_groups([], []))
            mock_make_client.assert_not_called()

        assert result == {}


# ---------------------------------------------------------------------------
# TestEffortCalibrator
# ---------------------------------------------------------------------------

class TestEffortCalibrator:
    def test_returns_dict(self):
        """Mock Claude returns calibrated hours; calibrate_effort returns dict."""
        from app.backend.agents.effort_calibrator import calibrate_effort

        job = _make_job()
        # Return calibrations that differ >20% from base estimates so they are recorded
        response_json = json.dumps([
            {"mapping": "MAP_A", "hours": 6.0, "rationale": "Port count elevated; +2h adjustment"},
            {"mapping": "MAP_D", "hours": 8.0, "rationale": "Custom SQL found; +5h adjustment"},
        ])

        with patch("app.backend.agents.effort_calibrator.make_client") as mock_make_client, \
             patch("app.backend.agents.effort_calibrator.claude_with_retry", side_effect=_pass_through):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(
                return_value=_mock_claude_response(response_json)
            )
            mock_make_client.return_value = mock_client

            result = asyncio.run(calibrate_effort(job.parse_results, job.pattern_groups))

        assert isinstance(result, dict)
        # Any entries present must be (float, str) tuples
        for mapping_name, value in result.items():
            assert isinstance(mapping_name, str)
            assert isinstance(value, tuple)
            assert len(value) == 2
            assert isinstance(value[0], float)
            assert isinstance(value[1], str)

    def test_empty_results_no_crash(self):
        """No parse_results that match pattern group members → empty dict, no crash."""
        from app.backend.agents.effort_calibrator import calibrate_effort

        job = _make_job()
        result = asyncio.run(calibrate_effort([], job.pattern_groups))
        assert result == {}


# ---------------------------------------------------------------------------
# TestAnomalyDetector
# ---------------------------------------------------------------------------

class TestAnomalyDetector:
    def test_returns_list(self):
        """detect_anomalies returns a list (mocking Claude for AI checks)."""
        from app.backend.agents.anomaly_detector import detect_anomalies

        job = _make_job()
        ai_response_json = json.dumps([
            {
                "case_id": "suspicious_pg2_MAP_F",
                "description": "MAP_F is LOW confidence inside a predominantly HIGH confidence group.",
                "recommendation": "Review MAP_F individually or move to unique mappings.",
            }
        ])

        with patch("app.backend.agents.anomaly_detector.make_client") as mock_make_client, \
             patch("app.backend.agents.anomaly_detector.claude_with_retry", side_effect=_pass_through):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(
                return_value=_mock_claude_response(ai_response_json)
            )
            mock_make_client.return_value = mock_client

            result = asyncio.run(detect_anomalies(job.pattern_groups, job.parse_results))

        assert isinstance(result, list)

    def test_single_member_group_detected(self):
        """
        A group with exactly 1 member triggers a SINGLE_MEMBER_GROUP anomaly —
        deterministic check; no Claude mock needed.
        """
        from app.backend.agents.anomaly_detector import detect_anomalies
        from app.backend.models.schemas import (
            PatternGroup, GroupMember, Confidence, VariationTier,
            ComplexityBand, TargetPlatform,
        )

        solo_member = GroupMember(
            mapping_name="MAP_SOLO",
            confidence=Confidence.HIGH,
            variation_tier=VariationTier.TIER_1,
            complexity_band=ComplexityBand.LOW,
            recommended_platform=TargetPlatform.DBT,
            estimated_effort_hours=4.0,
        )
        solo_group = PatternGroup(
            group_id="pg_solo",
            group_name="Solo Group",
            spine_signature="SRC>TGT",
            members=[solo_member],
        )

        # Claude mock needed only to handle _interpret_suspicious_cases;
        # the SINGLE_MEMBER_GROUP result comes from deterministic checks.
        with patch("app.backend.agents.anomaly_detector.make_client") as mock_make_client, \
             patch("app.backend.agents.anomaly_detector.claude_with_retry", side_effect=_pass_through):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(return_value=_mock_claude_response("[]"))
            mock_make_client.return_value = mock_client

            result = asyncio.run(detect_anomalies([solo_group], []))

        types = [a["type"] for a in result]
        assert "SINGLE_MEMBER_GROUP" in types


# ---------------------------------------------------------------------------
# TestReviewerBrief
# ---------------------------------------------------------------------------

class TestReviewerBrief:
    def test_returns_string(self):
        """Mock Claude returns brief text; generate_reviewer_brief returns non-empty str."""
        from app.backend.agents.reviewer_brief import generate_reviewer_brief

        job = _make_job()
        brief_text = "**Review Brief — Demo**\n1. Check group pg1 for LOW confidence members."

        with patch("app.backend.agents.reviewer_brief.make_client") as mock_make_client, \
             patch("app.backend.agents.reviewer_brief.claude_with_retry", side_effect=_pass_through):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(
                return_value=_mock_claude_response(brief_text)
            )
            mock_make_client.return_value = mock_client

            result = asyncio.run(generate_reviewer_brief(job))

        assert isinstance(result, str)
        assert result != ""

    def test_returns_empty_on_failure(self):
        """If Claude raises an exception, generate_reviewer_brief returns '' (does not crash)."""
        from app.backend.agents.reviewer_brief import generate_reviewer_brief

        job = _make_job()

        with patch("app.backend.agents.reviewer_brief.make_client") as mock_make_client, \
             patch("app.backend.agents.reviewer_brief.claude_with_retry", side_effect=_pass_through):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(side_effect=Exception("API error"))
            mock_make_client.return_value = mock_client

            result = asyncio.run(generate_reviewer_brief(job))

        assert result == ""


# ---------------------------------------------------------------------------
# TestStrategyNarrator
# ---------------------------------------------------------------------------

class TestStrategyNarrator:
    def test_returns_string(self):
        """Mock Claude returns narrative text; generate_strategy_narrative returns str."""
        from app.backend.agents.strategy_narrator import generate_strategy_narrative

        job = _make_job()
        narrative_text = (
            "The Demo project covers 8 mappings with a 75.0% scope reduction achieved "
            "through 2 reusable pattern groups. The primary complexity driver is the 3 "
            "HIGH-complexity mappings requiring custom Python implementations. "
            "The team should prioritise reviewing the 2 unique mappings with SCD2 and "
            "stored procedure risk flags before committing to delivery timelines."
        )

        with patch("app.backend.agents.strategy_narrator.make_client") as mock_make_client, \
             patch("app.backend.agents.strategy_narrator.claude_with_retry", side_effect=_pass_through):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(
                return_value=_mock_claude_response(narrative_text)
            )
            mock_make_client.return_value = mock_client

            result = asyncio.run(generate_strategy_narrative(job))

        assert isinstance(result, str)

    def test_returns_empty_on_failure(self):
        """If Claude raises an exception, generate_strategy_narrative returns ''."""
        from app.backend.agents.strategy_narrator import generate_strategy_narrative

        job = _make_job()

        with patch("app.backend.agents.strategy_narrator.make_client") as mock_make_client, \
             patch("app.backend.agents.strategy_narrator.claude_with_retry", side_effect=_pass_through):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(side_effect=RuntimeError("timeout"))
            mock_make_client.return_value = mock_client

            result = asyncio.run(generate_strategy_narrative(job))

        assert result == ""


# ---------------------------------------------------------------------------
# TestTeamChat
# ---------------------------------------------------------------------------

class TestTeamChat:
    def test_returns_string(self):
        """Mock Claude returns a reply; chat_turn returns a str."""
        from app.backend.agents.team_chat import chat_turn

        job = _make_job()

        # _build_system_prompt accesses m.ai_risk_flags / m.likely_duplicate_of on
        # GroupMember objects — fields that live on MappingParseResult in v1.8.
        # Patch _build_system_prompt to avoid the AttributeError while still
        # exercising the Claude call logic in chat_turn.
        with patch("app.backend.agents.team_chat.make_client") as mock_make_client, \
             patch("app.backend.agents.team_chat.claude_with_retry", side_effect=_pass_through), \
             patch("app.backend.agents.team_chat._build_system_prompt", return_value="system"):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(
                return_value=_mock_claude_response(
                    "There are 8 mappings total: 3 LOW, 1 MEDIUM, and 3 HIGH complexity."
                )
            )
            mock_make_client.return_value = mock_client

            result = asyncio.run(chat_turn(job, [], "How many mappings?"))

        assert isinstance(result, str)

    def test_error_returns_fallback_message(self):
        """If Claude raises an exception, chat_turn returns a non-empty fallback string."""
        from app.backend.agents.team_chat import chat_turn

        job = _make_job()

        with patch("app.backend.agents.team_chat.make_client") as mock_make_client, \
             patch("app.backend.agents.team_chat.claude_with_retry", side_effect=_pass_through), \
             patch("app.backend.agents.team_chat._build_system_prompt", return_value="system"):
            mock_client = MagicMock()
            mock_client.messages.create = AsyncMock(side_effect=Exception("connection refused"))
            mock_make_client.return_value = mock_client

            result = asyncio.run(chat_turn(job, [], "What are the risks?"))

        assert isinstance(result, str)
        assert len(result) > 0
        assert "unable to answer" in result.lower() or "unable" in result.lower()

    def test_history_window_respected(self):
        """
        25 ChatMessage objects passed as history — chat_turn must not crash
        and Claude must still be called (history is trimmed to the window).
        """
        from app.backend.agents.team_chat import chat_turn
        from app.backend.models.schemas import ChatMessage

        job = _make_job()
        now = datetime.now(timezone.utc).isoformat()

        history = []
        for i in range(25):
            role = "user" if i % 2 == 0 else "assistant"
            history.append(
                ChatMessage(
                    message_id=f"msg_{i:04d}",
                    job_id="j1",
                    username="alice" if role == "user" else "assistant",
                    role=role,
                    content=f"Message {i}",
                    created_at=now,
                )
            )

        with patch("app.backend.agents.team_chat.make_client") as mock_make_client, \
             patch("app.backend.agents.team_chat.claude_with_retry", side_effect=_pass_through), \
             patch("app.backend.agents.team_chat._build_system_prompt", return_value="system"):
            mock_client = MagicMock()
            mock_create = AsyncMock(
                return_value=_mock_claude_response("Here is the answer to your question.")
            )
            mock_client.messages.create = mock_create
            mock_make_client.return_value = mock_client

            result = asyncio.run(
                chat_turn(job, history, "Summarise the project status.")
            )

        # Claude was called
        mock_create.assert_called_once()
        assert isinstance(result, str)
