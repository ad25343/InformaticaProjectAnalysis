"""
Workflow XML parser for Informatica PowerCenter export files (v1.3).

Parses POWERMART/WORKFLOW files to extract:
  - WORKFLOW → session (TASKINSTANCE) linkage
  - TASK TYPE="Session" → Mapping Name attribute
  - Session-level config: Commit Type, Commit Interval
  - Pre SQL / Post SQL (session attributes, if present)

Usage:
    from app.backend.agents.workflow_parser import parse_workflow_xml, parse_workflow_files

    result = parse_workflow_xml(Path("wf_m_dim_branch.xml"))
    # result.workflows[0].sessions[0].mapping_name → "m_dim_branch_load"

Parsing is XXE-hardened via defusedxml.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import defusedxml.ElementTree as ET

from app.backend.models.schemas import (
    SessionDef,
    WorkflowDef,
    WorkflowParseResult,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_workflow_xml(path: Path) -> WorkflowParseResult:
    """
    Parse a single Informatica workflow XML file.

    Returns a WorkflowParseResult; parse_errors is populated on partial failure.
    Never raises — errors are captured in parse_errors.
    """
    file_hash = _sha256(path)
    errors: list[str] = []
    workflows: list[WorkflowDef] = []

    try:
        tree = ET.parse(str(path))
        root = tree.getroot()
    except Exception as exc:
        return WorkflowParseResult(
            file_path=str(path),
            file_hash=file_hash,
            parse_errors=[f"XML parse failed: {exc}"],
        )

    # Navigate to FOLDER element (may be nested under REPOSITORY → POWERMART)
    folder_elements = root.findall(".//FOLDER") or [root]

    for folder in folder_elements:
        # Build session_name → SessionDef map from TASK elements
        session_map: dict[str, SessionDef] = {}
        for task_el in folder.findall("TASK"):
            if task_el.get("TYPE") != "Session":
                continue
            session_name = task_el.get("NAME", "")
            is_valid = task_el.get("ISVALID", "YES").upper() == "YES"

            # Extract attributes
            attrs: dict[str, str] = {
                a.get("NAME", ""): a.get("VALUE", "")
                for a in task_el.findall("ATTRIBUTE")
            }

            mapping_name = attrs.get("Mapping Name", "").strip()
            commit_type = attrs.get("Commit Type", "Source").strip()
            commit_interval_str = attrs.get("Row Count Commit Interval", "10000").strip()
            try:
                commit_interval = int(commit_interval_str)
            except ValueError:
                commit_interval = 10000

            pre_sql = attrs.get("Pre SQL", "").strip()
            post_sql = attrs.get("Post SQL", "").strip()

            if not mapping_name:
                logger.debug(
                    "Session '%s' in %s has no Mapping Name attribute — skipped",
                    session_name, path.name,
                )
                continue

            session_map[session_name] = SessionDef(
                session_name=session_name,
                mapping_name=mapping_name,
                commit_type=commit_type,
                commit_interval=commit_interval,
                pre_sql=pre_sql,
                post_sql=post_sql,
                is_valid=is_valid,
            )

        # Parse WORKFLOW elements and link to sessions
        for wf_el in folder.findall("WORKFLOW"):
            wf_name = wf_el.get("NAME", "")
            is_enabled = wf_el.get("ISENABLED", "YES").upper() == "YES"

            sessions: list[SessionDef] = []
            for ti_el in wf_el.findall("TASKINSTANCE"):
                task_name = ti_el.get("TASKNAME", "") or ti_el.get("NAME", "")
                if task_name in session_map:
                    sessions.append(session_map[task_name])
                elif ti_el.get("TASKTYPENAME", "").lower() == "session":
                    # Inline session reference not found in TASK list — log and continue
                    logger.debug(
                        "Workflow '%s': session '%s' not found in TASK definitions",
                        wf_name, task_name,
                    )

            if wf_name:
                workflows.append(WorkflowDef(
                    workflow_name=wf_name,
                    is_enabled=is_enabled,
                    sessions=sessions,
                ))

    if not workflows:
        errors.append(f"No WORKFLOW elements found in {path.name}")

    return WorkflowParseResult(
        file_path=str(path),
        file_hash=file_hash,
        workflows=workflows,
        parse_errors=errors,
    )


def parse_workflow_files(
    paths: list[Path],
    max_workers: int = 4,
) -> list[WorkflowParseResult]:
    """
    Parse multiple workflow XML files in parallel.

    Returns results in the same order as input paths.
    Never raises — per-file errors are captured in parse_errors.
    """
    if not paths:
        return []

    if len(paths) < 4:
        # Don't spin up a thread pool for a handful of files
        return [parse_workflow_xml(p) for p in paths]

    results: dict[int, WorkflowParseResult] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(parse_workflow_xml, p): i for i, p in enumerate(paths)}
        for future in as_completed(futures):
            idx = futures[future]
            try:
                results[idx] = future.result()
            except Exception as exc:
                p = paths[idx]
                results[idx] = WorkflowParseResult(
                    file_path=str(p),
                    file_hash=_sha256(p),
                    parse_errors=[f"Unexpected error: {exc}"],
                )

    return [results[i] for i in range(len(paths))]


def build_mapping_to_workflow_index(
    workflow_results: list[WorkflowParseResult],
) -> dict[str, str]:
    """
    Build a mapping_name → workflow_name index from a list of parse results.

    If a mapping appears in multiple workflows, the last one wins (unusual but handled).
    """
    index: dict[str, str] = {}
    for wr in workflow_results:
        for wf in wr.workflows:
            for session in wf.sessions:
                if session.mapping_name:
                    index[session.mapping_name] = wf.workflow_name
    return index


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file; returns empty string on error."""
    try:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""
