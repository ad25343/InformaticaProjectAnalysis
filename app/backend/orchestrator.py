"""
Analysis orchestrator — runs the full 5-phase pipeline for a project.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.backend.agents.config_parser import parse_project_config
from app.backend.agents.project_graph import build_project_graph
from app.backend.agents.execution_order import compute_execution_order
from app.backend.agents.mapping_parser import parse_mapping_xml
from app.backend.agents.pattern_grouper import group_mappings
from app.backend.agents.source_resolver import resolve_source
from app.backend.agents.spine_extractor import extract_spine
from app.backend.db import database as db
from app.backend.models.schemas import (
    AnalysisJob,
    AnalysisStatus,
    GroupMember,
    MappingOverride,
    OverrideAction,
    PatternGroup,
    ProjectConfig,
    ReviewDecision,
    ReviewRecord,
    StrategySummary,
    StrategyJSON,
    UniqueMapping,
)

logger = logging.getLogger(__name__)

# Fields stored in the compressed state blob
_STATE_FIELDS = [
    "project_config", "resolved_files", "parse_results",
    "project_graph", "spines", "pattern_groups",
    "unique_mappings", "strategy", "review", "audit_trail",
]


def _job_to_state(job: AnalysisJob) -> dict:
    """Extract the state fields from an AnalysisJob for DB storage."""
    full = job.model_dump()
    return {k: full[k] for k in _STATE_FIELDS if k in full}


def _row_to_job(row: dict) -> AnalysisJob:
    """Reconstruct an AnalysisJob from a DB row (scalars + decoded state)."""
    merged = {
        "job_id": row["job_id"],
        "project_name": row["project_name"],
        "status": row["status"],
        "current_phase": row["current_phase"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "error": row.get("error"),
    }
    merged.update(row.get("state", {}))
    return AnalysisJob(**merged)


def _persist(job: AnalysisJob) -> None:
    """Persist current job state to the database."""
    db.update_job(
        job.job_id,
        status=job.status.value,
        current_phase=job.current_phase,
        state=_job_to_state(job),
        error=job.error,
    )


class AnalysisOrchestrator:
    """Runs the analysis pipeline and maintains job state."""

    def __init__(self) -> None:
        db.init_db()

    def create_job(self, config: ProjectConfig) -> AnalysisJob:
        """Create a new analysis job from a validated project config."""
        job_id = uuid.uuid4().hex[:12]
        now = datetime.now(timezone.utc).isoformat()

        job = AnalysisJob(
            job_id=job_id,
            project_name=config.project.name,
            project_config=config,
            status=AnalysisStatus.PENDING,
            current_phase=0,
            created_at=now,
            updated_at=now,
        )

        db.create_job(
            job_id=job.job_id,
            project_name=job.project_name,
            status=job.status.value,
            current_phase=job.current_phase,
            state=_job_to_state(job),
            created_at=now,
            updated_at=now,
        )

        logger.info("Created analysis job %s for %s", job_id, config.project.name)
        return job

    def create_job_from_yaml(self, config_path: str | Path) -> AnalysisJob:
        """Parse a YAML config file and create a job."""
        config = parse_project_config(config_path)
        return self.create_job(config)

    def update_job_config(self, job_id: str, config: ProjectConfig) -> None:
        """Update the project config for a job and persist."""
        job = self.get_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id}")
        job.project_config = config
        _persist(job)

    def run_analysis(self, job_id: str) -> AnalysisJob:
        """
        Run the full analysis pipeline for a job.

        Phases:
        1. Discovery (source resolution + parsing + project graph)
        2. Pattern grouping (fingerprinting + classification)
        3. Strategy generation

        Phases 4 (human gate) and 5 (delivery) are triggered separately.
        """
        job = self.get_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id}")

        try:
            self._run_phase_1(job)
            self._run_phase_2(job)
            self._run_phase_3(job)
        except Exception as e:
            job.status = AnalysisStatus.FAILED
            job.error = str(e)
            job.updated_at = datetime.now(timezone.utc).isoformat()
            _persist(job)
            logger.error("Job %s failed: %s", job_id, e, exc_info=True)
            raise

        return job

    def _run_phase_1(self, job: AnalysisJob) -> None:
        """Phase 1: Discovery — resolve source, parse all mappings, build graph."""
        config = job.project_config

        # Step 1.1: Source resolution
        job.status = AnalysisStatus.RESOLVING_SOURCE
        job.current_phase = 1
        job.updated_at = datetime.now(timezone.utc).isoformat()
        _persist(job)

        resolved_files = resolve_source(config)
        job.resolved_files = [str(f) for f in resolved_files]

        logger.info(
            "Phase 1.1: Resolved %d files for %s",
            len(resolved_files), job.project_name,
        )

        # Step 1.2: Parse all mapping XMLs
        job.status = AnalysisStatus.PARSING
        _persist(job)

        parse_results = []
        seen_hashes: set[str] = set()
        seen_names: set[str] = set()
        for file_path in resolved_files:
            try:
                result = parse_mapping_xml(file_path)
                if result.file_hash in seen_hashes:
                    logger.debug("Skipping duplicate (hash): %s", file_path)
                    continue
                if result.mapping_name in seen_names:
                    logger.debug("Skipping duplicate (name): %s", file_path)
                    continue
                seen_hashes.add(result.file_hash)
                seen_names.add(result.mapping_name)
                parse_results.append(result)
            except Exception as e:
                logger.warning("Failed to parse %s: %s", file_path, e)

        job.parse_results = parse_results

        logger.info(
            "Phase 1.2: Parsed %d/%d mappings",
            len(parse_results), len(resolved_files),
        )

        # Step 1.3: Build project graph
        job.status = AnalysisStatus.BUILDING_GRAPH
        _persist(job)

        project_graph = build_project_graph(
            parse_results,
            min_shared_refs=config.analysis.min_group_size,
        )
        job.project_graph = project_graph

        logger.info(
            "Phase 1.3: Project graph — %d dependencies, %d shared assets",
            len(project_graph.dependency_edges),
            len(project_graph.shared_assets),
        )
        _persist(job)

    def _run_phase_2(self, job: AnalysisJob) -> None:
        """Phase 2: Pattern grouping — extract spines and group by signature."""
        job.status = AnalysisStatus.GROUPING
        job.current_phase = 2
        job.updated_at = datetime.now(timezone.utc).isoformat()
        _persist(job)

        # Step 2.1: Extract spines
        spines = [extract_spine(pr) for pr in job.parse_results]
        job.spines = spines

        # Steps 2.2–2.3: Group and classify
        pattern_groups, unique_mappings = group_mappings(
            job.parse_results,
            spines,
            job.project_config.analysis,
        )

        job.pattern_groups = pattern_groups
        job.unique_mappings = unique_mappings

        logger.info(
            "Phase 2: %d pattern groups, %d unique mappings",
            len(pattern_groups), len(unique_mappings),
        )
        _persist(job)

    def _run_phase_3(self, job: AnalysisJob) -> None:
        """Phase 3: Generate strategy JSON."""
        job.status = AnalysisStatus.GENERATING_STRATEGY
        job.current_phase = 3
        job.updated_at = datetime.now(timezone.utc).isoformat()
        _persist(job)

        # Compute execution order
        all_mapping_names = [pr.mapping_name for pr in job.parse_results]
        edges = job.project_graph.dependency_edges if job.project_graph else []
        execution_order = compute_execution_order(all_mapping_names, edges)

        # Build summary
        template_candidates = sum(
            g.member_count for g in job.pattern_groups
        )
        total = len(job.parse_results)
        unique_count = len(job.unique_mappings)
        scope_reduction = (
            round((1 - (len(job.pattern_groups) + unique_count) / total) * 100, 1)
            if total > 0 else 0
        )

        summary = StrategySummary(
            total_mappings=total,
            pattern_groups=len(job.pattern_groups),
            template_candidates=template_candidates,
            unique_mappings=unique_count,
            scope_reduction_pct=scope_reduction,
        )

        strategy = StrategyJSON(
            project_name=job.project_name,
            analysis_job_id=job.job_id,
            analyzed_at=datetime.now(timezone.utc).isoformat(),
            summary=summary,
            pattern_groups=job.pattern_groups,
            unique_mappings=job.unique_mappings,
            shared_assets=job.project_graph.shared_assets if job.project_graph else [],
            dependency_dag=job.project_graph.dependency_edges if job.project_graph else [],
            execution_order=execution_order,
        )

        job.strategy = strategy
        job.status = AnalysisStatus.AWAITING_REVIEW
        job.updated_at = datetime.now(timezone.utc).isoformat()
        _persist(job)

        logger.info(
            "Phase 3: Strategy generated — %d groups, %d unique, %.1f%% scope reduction",
            summary.pattern_groups,
            summary.unique_mappings,
            summary.scope_reduction_pct,
        )

    # ------------------------------------------------------------------
    # Phase 4: Human Review Gate
    # ------------------------------------------------------------------

    def submit_review(
        self,
        job_id: str,
        decision: ReviewDecision,
        reviewer_name: str,
        reviewer_role: str = "",
        notes: str = "",
    ) -> AnalysisJob:
        """Record APPROVE or REJECT decision and update job status."""
        job = self.get_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id}")
        if job.status != AnalysisStatus.AWAITING_REVIEW:
            raise ValueError(
                f"Job {job_id} is not awaiting review (status: {job.status.value})"
            )

        now = datetime.now(timezone.utc).isoformat()

        review = ReviewRecord(
            reviewer_name=reviewer_name,
            reviewer_role=reviewer_role,
            review_date=now,
            decision=decision,
            notes=notes,
        )
        job.review = review

        if decision == ReviewDecision.APPROVED:
            job.status = AnalysisStatus.APPROVED
            # Attach review metadata to strategy JSON
            if job.strategy:
                job.strategy.review = {
                    "approved_at": now,
                    "approved_by": reviewer_name,
                    "overrides": [
                        entry["details"]
                        for entry in job.audit_trail
                        if entry.get("action", "").startswith("override:")
                    ],
                    "notes": notes,
                }
        else:
            job.status = AnalysisStatus.REJECTED

        job.updated_at = now

        job.audit_trail.append({
            "action": f"review:{decision.value.lower()}",
            "reviewer_name": reviewer_name,
            "timestamp": now,
            "details": {"decision": decision.value, "notes": notes},
        })

        _persist(job)
        logger.info("Job %s review: %s by %s", job_id, decision.value, reviewer_name)
        return job

    def apply_overrides(
        self,
        job_id: str,
        overrides: list[MappingOverride],
        reviewer_name: str,
    ) -> AnalysisJob:
        """Apply mapping overrides (confirm/move/individualize)."""
        job = self.get_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id}")
        if job.status != AnalysisStatus.AWAITING_REVIEW:
            raise ValueError(
                f"Job {job_id} is not awaiting review (status: {job.status.value})"
            )

        now = datetime.now(timezone.utc).isoformat()

        for ov in overrides:
            if ov.action == OverrideAction.CONFIRM:
                self._confirm_mapping(job, ov.mapping_name, ov.from_group)
            elif ov.action == OverrideAction.MOVE:
                self._move_mapping(job, ov.mapping_name, ov.from_group, ov.to_group)
            elif ov.action == OverrideAction.INDIVIDUALIZE:
                self._individualize_mapping(job, ov.mapping_name, ov.from_group)

            job.audit_trail.append({
                "action": f"override:{ov.action.value}",
                "reviewer_name": reviewer_name,
                "timestamp": now,
                "details": ov.model_dump(),
            })

        self._rebuild_strategy_summary(job)
        job.updated_at = now
        _persist(job)

        return job

    def add_group_note(
        self,
        job_id: str,
        group_id: str,
        note: str,
        reviewer_name: str,
    ) -> AnalysisJob:
        """Add a reviewer note to a pattern group."""
        job = self.get_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id}")

        now = datetime.now(timezone.utc).isoformat()
        for g in job.pattern_groups:
            if g.group_id == group_id:
                g.notes.append({
                    "reviewer": reviewer_name,
                    "note": note,
                    "timestamp": now,
                })
                break
        else:
            raise ValueError(f"Group not found: {group_id}")

        job.audit_trail.append({
            "action": "note:added",
            "reviewer_name": reviewer_name,
            "timestamp": now,
            "details": {"group_id": group_id, "note": note},
        })

        job.updated_at = now
        _persist(job)
        return job

    def _confirm_mapping(
        self, job: AnalysisJob, mapping_name: str, from_group: str | None
    ) -> None:
        """Mark a mapping as confirmed in its group."""
        for g in job.pattern_groups:
            if from_group and g.group_id != from_group:
                continue
            for m in g.members:
                if m.mapping_name == mapping_name:
                    m.override = "confirmed"
                    return
        raise ValueError(f"Mapping {mapping_name} not found in groups")

    def _move_mapping(
        self,
        job: AnalysisJob,
        mapping_name: str,
        from_group: str | None,
        to_group: str | None,
    ) -> None:
        """Move a mapping from one group to another."""
        if not to_group:
            raise ValueError("to_group is required for move action")

        # Find and remove from source group
        member: GroupMember | None = None
        for g in job.pattern_groups:
            if from_group and g.group_id != from_group:
                continue
            for m in g.members:
                if m.mapping_name == mapping_name:
                    member = m
                    g.members.remove(m)
                    break
            if member:
                break

        if member is None:
            raise ValueError(f"Mapping {mapping_name} not found in groups")

        # Add to target group
        for g in job.pattern_groups:
            if g.group_id == to_group:
                member.override = f"moved from {from_group}"
                g.members.append(member)
                return

        raise ValueError(f"Target group {to_group} not found")

    def _individualize_mapping(
        self, job: AnalysisJob, mapping_name: str, from_group: str | None
    ) -> None:
        """Remove mapping from group and add to unique_mappings."""
        for g in job.pattern_groups:
            if from_group and g.group_id != from_group:
                continue
            for m in g.members:
                if m.mapping_name == mapping_name:
                    g.members.remove(m)
                    job.unique_mappings.append(UniqueMapping(
                        mapping_name=mapping_name,
                        reason=f"Individualized by reviewer (was in {g.group_id})",
                        risk_flags=[],
                    ))
                    return

        raise ValueError(f"Mapping {mapping_name} not found in groups")

    def _rebuild_strategy_summary(self, job: AnalysisJob) -> None:
        """Recalculate strategy summary after overrides."""
        # Remove empty groups
        job.pattern_groups = [g for g in job.pattern_groups if g.members]

        if job.strategy:
            total = job.strategy.summary.total_mappings
            template_candidates = sum(g.member_count for g in job.pattern_groups)
            unique_count = len(job.unique_mappings)
            scope_reduction = (
                round((1 - (len(job.pattern_groups) + unique_count) / total) * 100, 1)
                if total > 0 else 0
            )
            job.strategy.summary.pattern_groups = len(job.pattern_groups)
            job.strategy.summary.template_candidates = template_candidates
            job.strategy.summary.unique_mappings = unique_count
            job.strategy.summary.scope_reduction_pct = scope_reduction
            job.strategy.pattern_groups = job.pattern_groups
            job.strategy.unique_mappings = job.unique_mappings

    # ------------------------------------------------------------------
    # Job retrieval
    # ------------------------------------------------------------------

    def get_job(self, job_id: str) -> AnalysisJob | None:
        """Get a job by ID from the database."""
        row = db.get_job(job_id)
        if row is None:
            return None
        return _row_to_job(row)

    def list_jobs(self) -> list[dict]:
        """List all jobs (lightweight — no state decompression)."""
        return db.list_jobs()
