"""
Unit tests for the workflow XML parser (v1.3).

Tests cover:
- Parsing a valid simple workflow XML → correct session/mapping linkage
- Parsing a workflow with multiple sessions
- Pre SQL / Post SQL extraction
- Disabled workflow handling
- Missing Mapping Name attribute gracefully skipped
- Malformed XML returns parse error (no raise)
- build_mapping_to_workflow_index aggregation
- parse_workflow_files bulk parsing
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from app.backend.agents.workflow_parser import (
    build_mapping_to_workflow_index,
    parse_workflow_files,
    parse_workflow_xml,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_xml(content: str) -> Path:
    """Write XML to a temp file and return its path."""
    tmp = tempfile.NamedTemporaryFile(suffix=".xml", delete=False, mode="w", encoding="utf-8")
    tmp.write(content)
    tmp.flush()
    return Path(tmp.name)


_SIMPLE_WF = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE POWERMART SYSTEM "powrmart.dtd">
<POWERMART>
<REPOSITORY NAME="R">
<FOLDER NAME="F">
  <TASK NAME="s_m_dim_branch" TYPE="Session" ISVALID="YES">
    <ATTRIBUTE NAME="Mapping Name" VALUE="m_dim_branch_load"/>
    <ATTRIBUTE NAME="Commit Type" VALUE="Source"/>
    <ATTRIBUTE NAME="Row Count Commit Interval" VALUE="5000"/>
  </TASK>
  <WORKFLOW NAME="wf_m_dim_branch" ISENABLED="YES">
    <TASKINSTANCE NAME="s_m_dim_branch" TASKNAME="s_m_dim_branch" TASKTYPENAME="Session"/>
  </WORKFLOW>
</FOLDER>
</REPOSITORY>
</POWERMART>
"""

_MULTI_SESSION_WF = """<?xml version="1.0" encoding="UTF-8"?>
<POWERMART>
<REPOSITORY NAME="R">
<FOLDER NAME="F">
  <TASK NAME="s_m_a" TYPE="Session" ISVALID="YES">
    <ATTRIBUTE NAME="Mapping Name" VALUE="m_a"/>
    <ATTRIBUTE NAME="Commit Type" VALUE="Source"/>
    <ATTRIBUTE NAME="Row Count Commit Interval" VALUE="10000"/>
    <ATTRIBUTE NAME="Pre SQL" VALUE="TRUNCATE TABLE staging_a"/>
    <ATTRIBUTE NAME="Post SQL" VALUE="ANALYZE TABLE dw_a"/>
  </TASK>
  <TASK NAME="s_m_b" TYPE="Session" ISVALID="YES">
    <ATTRIBUTE NAME="Mapping Name" VALUE="m_b"/>
    <ATTRIBUTE NAME="Commit Type" VALUE="Target"/>
    <ATTRIBUTE NAME="Row Count Commit Interval" VALUE="10000"/>
  </TASK>
  <WORKFLOW NAME="wf_multi" ISENABLED="YES">
    <TASKINSTANCE NAME="s_m_a" TASKNAME="s_m_a" TASKTYPENAME="Session"/>
    <TASKINSTANCE NAME="s_m_b" TASKNAME="s_m_b" TASKTYPENAME="Session"/>
  </WORKFLOW>
</FOLDER>
</REPOSITORY>
</POWERMART>
"""

_DISABLED_WF = """<?xml version="1.0" encoding="UTF-8"?>
<POWERMART>
<REPOSITORY NAME="R">
<FOLDER NAME="F">
  <TASK NAME="s_m_x" TYPE="Session" ISVALID="YES">
    <ATTRIBUTE NAME="Mapping Name" VALUE="m_x"/>
    <ATTRIBUTE NAME="Commit Type" VALUE="Source"/>
    <ATTRIBUTE NAME="Row Count Commit Interval" VALUE="10000"/>
  </TASK>
  <WORKFLOW NAME="wf_disabled" ISENABLED="NO">
    <TASKINSTANCE NAME="s_m_x" TASKNAME="s_m_x" TASKTYPENAME="Session"/>
  </WORKFLOW>
</FOLDER>
</REPOSITORY>
</POWERMART>
"""

_NO_MAPPING_ATTR_WF = """<?xml version="1.0" encoding="UTF-8"?>
<POWERMART>
<REPOSITORY NAME="R">
<FOLDER NAME="F">
  <TASK NAME="s_no_map" TYPE="Session" ISVALID="YES">
    <ATTRIBUTE NAME="Commit Type" VALUE="Source"/>
    <ATTRIBUTE NAME="Row Count Commit Interval" VALUE="10000"/>
  </TASK>
  <WORKFLOW NAME="wf_no_map" ISENABLED="YES">
    <TASKINSTANCE NAME="s_no_map" TASKNAME="s_no_map" TASKTYPENAME="Session"/>
  </WORKFLOW>
</FOLDER>
</REPOSITORY>
</POWERMART>
"""

_MALFORMED_XML = "<<< THIS IS NOT XML >>>"


# ---------------------------------------------------------------------------
# Basic parsing
# ---------------------------------------------------------------------------

class TestParseWorkflowXml:
    def test_simple_workflow_returns_workflow(self):
        path = _write_xml(_SIMPLE_WF)
        result = parse_workflow_xml(path)
        assert len(result.workflows) == 1
        wf = result.workflows[0]
        assert wf.workflow_name == "wf_m_dim_branch"

    def test_simple_workflow_session_mapping_linkage(self):
        path = _write_xml(_SIMPLE_WF)
        result = parse_workflow_xml(path)
        session = result.workflows[0].sessions[0]
        assert session.session_name == "s_m_dim_branch"
        assert session.mapping_name == "m_dim_branch_load"

    def test_commit_interval_parsed(self):
        path = _write_xml(_SIMPLE_WF)
        result = parse_workflow_xml(path)
        session = result.workflows[0].sessions[0]
        assert session.commit_interval == 5000

    def test_commit_type_parsed(self):
        path = _write_xml(_SIMPLE_WF)
        result = parse_workflow_xml(path)
        session = result.workflows[0].sessions[0]
        assert session.commit_type == "Source"

    def test_file_hash_populated(self):
        path = _write_xml(_SIMPLE_WF)
        result = parse_workflow_xml(path)
        assert len(result.file_hash) == 64  # SHA-256 hex

    def test_no_parse_errors_on_valid_xml(self):
        path = _write_xml(_SIMPLE_WF)
        result = parse_workflow_xml(path)
        assert result.parse_errors == []


# ---------------------------------------------------------------------------
# Multi-session workflow
# ---------------------------------------------------------------------------

class TestMultiSessionWorkflow:
    def test_two_sessions_extracted(self):
        path = _write_xml(_MULTI_SESSION_WF)
        result = parse_workflow_xml(path)
        sessions = result.workflows[0].sessions
        assert len(sessions) == 2

    def test_mapping_names_correct(self):
        path = _write_xml(_MULTI_SESSION_WF)
        result = parse_workflow_xml(path)
        names = {s.mapping_name for s in result.workflows[0].sessions}
        assert names == {"m_a", "m_b"}

    def test_pre_sql_extracted(self):
        path = _write_xml(_MULTI_SESSION_WF)
        result = parse_workflow_xml(path)
        session_a = next(s for s in result.workflows[0].sessions if s.mapping_name == "m_a")
        assert "TRUNCATE" in session_a.pre_sql

    def test_post_sql_extracted(self):
        path = _write_xml(_MULTI_SESSION_WF)
        result = parse_workflow_xml(path)
        session_a = next(s for s in result.workflows[0].sessions if s.mapping_name == "m_a")
        assert "ANALYZE" in session_a.post_sql

    def test_workflow_mapping_names_property(self):
        path = _write_xml(_MULTI_SESSION_WF)
        result = parse_workflow_xml(path)
        wf = result.workflows[0]
        assert set(wf.mapping_names) == {"m_a", "m_b"}


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_disabled_workflow_is_enabled_false(self):
        path = _write_xml(_DISABLED_WF)
        result = parse_workflow_xml(path)
        assert result.workflows[0].is_enabled is False

    def test_no_mapping_attribute_session_skipped(self):
        """Session without Mapping Name attr should not appear in results."""
        path = _write_xml(_NO_MAPPING_ATTR_WF)
        result = parse_workflow_xml(path)
        # The workflow exists but has no sessions (session had no mapping name)
        assert result.workflows[0].sessions == []

    def test_malformed_xml_returns_error_not_raise(self):
        path = _write_xml(_MALFORMED_XML)
        result = parse_workflow_xml(path)
        assert len(result.parse_errors) > 0
        assert result.workflows == []

    def test_nonexistent_file_returns_error(self):
        path = Path("/tmp/does_not_exist_xyz.xml")
        result = parse_workflow_xml(path)
        assert len(result.parse_errors) > 0


# ---------------------------------------------------------------------------
# Index builder
# ---------------------------------------------------------------------------

class TestBuildMappingToWorkflowIndex:
    def test_builds_correct_index(self):
        path_a = _write_xml(_SIMPLE_WF)
        path_b = _write_xml(_MULTI_SESSION_WF)
        results = [parse_workflow_xml(path_a), parse_workflow_xml(path_b)]
        index = build_mapping_to_workflow_index(results)
        assert index["m_dim_branch_load"] == "wf_m_dim_branch"
        assert index["m_a"] == "wf_multi"
        assert index["m_b"] == "wf_multi"

    def test_empty_results_returns_empty_dict(self):
        assert build_mapping_to_workflow_index([]) == {}


# ---------------------------------------------------------------------------
# Bulk parsing
# ---------------------------------------------------------------------------

class TestParseWorkflowFiles:
    def test_parses_multiple_files(self):
        paths = [_write_xml(_SIMPLE_WF), _write_xml(_MULTI_SESSION_WF)]
        results = parse_workflow_files(paths)
        assert len(results) == 2

    def test_empty_list_returns_empty(self):
        assert parse_workflow_files([]) == []

    def test_single_file_no_thread_pool(self):
        path = _write_xml(_SIMPLE_WF)
        results = parse_workflow_files([path])
        assert len(results) == 1
        assert results[0].workflows[0].workflow_name == "wf_m_dim_branch"


# ---------------------------------------------------------------------------
# Sample data integration (skip if not present)
# ---------------------------------------------------------------------------

SAMPLE_WF_DIR = Path(__file__).parent.parent.parent / \
    "ConversionFolder/sample_data/firstbank/workflows"


@pytest.mark.skipif(
    not SAMPLE_WF_DIR.exists(),
    reason="Sample workflow data not present"
)
class TestSampleData:
    def test_parses_all_sample_workflows(self):
        paths = list(SAMPLE_WF_DIR.rglob("*.xml"))
        assert len(paths) > 0
        results = parse_workflow_files(paths)
        total_workflows = sum(len(r.workflows) for r in results)
        total_sessions = sum(
            len(wf.sessions)
            for r in results
            for wf in r.workflows
        )
        assert total_workflows >= len(paths)  # at least one workflow per file
        assert total_sessions >= total_workflows  # at least one session per workflow

    def test_no_critical_parse_errors_in_sample_data(self):
        paths = list(SAMPLE_WF_DIR.rglob("*.xml"))
        results = parse_workflow_files(paths)
        errors = [r.parse_errors for r in results if r.parse_errors]
        # Allow parse_errors only if they're "no workflow found" (not actual XML errors)
        xml_errors = [
            e for errs in errors
            for e in errs
            if "XML parse failed" in e
        ]
        assert xml_errors == [], f"XML parse failures: {xml_errors}"

    def test_index_covers_expected_mappings(self):
        paths = list(SAMPLE_WF_DIR.rglob("*.xml"))
        results = parse_workflow_files(paths)
        index = build_mapping_to_workflow_index(results)
        # Every indexed mapping should have a non-empty workflow name
        for mapping_name, wf_name in index.items():
            assert wf_name, f"Empty workflow name for mapping {mapping_name}"
