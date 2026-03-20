"""
Analysis orchestrator — runs the full 5-phase pipeline for a project.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import queue as stdlib_queue
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from app.backend.agents.config_parser import parse_project_config
from app.backend.agents.project_graph import build_project_graph
from app.backend.agents.execution_order import compute_execution_order
from app.backend.agents.mapping_parser import parse_mapping_xml
from app.backend.agents.pattern_grouper import group_mappings
from app.backend.agents.source_resolver import resolve_source, resolve_workflow_source
from app.backend.agents.spine_extractor import extract_spine
from app.backend.config import settings
from app.backend.db import database as db
from app.backend.models.schemas import (
    AnalysisJob,
    AnalysisStatus,
    GroupMember,
    MappingOverride,
    OverrideAction,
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
    "preserved_overrides", "diff_report",
    # v1.1
    "reconciliation_manifest", "reconciliation_results",
    # v1.3
    "workflow_parse_results",
    # v1.8
    "reviewer_brief", "strategy_narrative", "anomaly_report",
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


def _push_notification(event: str, job_id: str, title: str, body: str) -> None:
    """Persist an in-app notification to the database (non-fatal)."""
    try:
        import uuid as _uuid
        db.insert_notification(
            notif_id=str(_uuid.uuid4()),
            event=event,
            job_id=job_id,
            title=title,
            body=body,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
    except Exception as exc:
        logger.warning("Failed to persist notification (%s): %s", event, exc)


def _notify_sync(event: str, payload: dict) -> None:
    """Fire webhook notification synchronously (safe to call from thread)."""
    if not settings.webhook_url:
        return
    try:
        from app.backend.notifier import notify
        loop = asyncio.new_event_loop()
        loop.run_until_complete(notify(event, payload))
        loop.close()
    except Exception as exc:
        logger.warning("Webhook notification failed: %s", exc)


def _parse_one(file_path: Path) -> object:
    """Parse a single mapping XML — used by ThreadPoolExecutor."""
    return parse_mapping_xml(file_path)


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

    def _persist(self, job: AnalysisJob) -> None:
        """Instance-level persist shim (delegates to module-level helper)."""
        _persist(job)

    def update_job_config(self, job_id: str, config: ProjectConfig) -> None:
        """Update the project config for a job and persist."""
        job = self.get_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id}")
        job.project_config = config
        _persist(job)

    def run_analysis_with_progress(self, job_id: str, q: stdlib_queue.Queue) -> None:
        """Run analysis in a background thread, emitting progress events to queue q."""
        self._progress_q = q

        def _emit(phase: int, step: str, message: str, pct: int) -> None:
            q.put_nowait({"phase": phase, "step": step, "message": message, "pct": pct})

        try:
            _emit(0, "starting", "Initialising analysis…", 2)
            _notify_sync("analysis_started", {"job_id": job_id})
            self.run_analysis(job_id, progress_cb=_emit)
            job = self.get_job(job_id)
            _emit(3, "complete", "Analysis complete", 100)
            _notify_sync("analysis_complete", {"job_id": job_id, "project_name": job.project_name if job else ""})
            _push_notification(
                "analysis_complete", job_id,
                f"Analysis ready — {job.project_name if job else job_id}",
                "Analysis complete. Strategy is awaiting your review.",
            )
        except Exception as exc:
            q.put_nowait({"error": str(exc), "phase": -1, "step": "error", "message": str(exc), "pct": 0})
            _notify_sync("analysis_failed", {"job_id": job_id, "error": str(exc)})
        finally:
            q.put_nowait(None)  # sentinel
            self._progress_q = None

    def run_analysis(self, job_id: str, progress_cb=None) -> AnalysisJob:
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
            self._run_phase_1(job, progress_cb=progress_cb)
            self._run_phase_2(job, progress_cb=progress_cb)
            self._run_phase_3(job, progress_cb=progress_cb)
        except Exception as e:
            job.status = AnalysisStatus.FAILED
            job.error = str(e)
            job.updated_at = datetime.now(timezone.utc).isoformat()
            _persist(job)
            logger.error("Job %s failed: %s", job_id, e, exc_info=True)
            raise

        return job

    def _run_phase_1(self, job: AnalysisJob, progress_cb=None) -> None:
        """Phase 1: Discovery — resolve source, parse all mappings, build graph."""
        config = job.project_config
        _cb = progress_cb or (lambda *a: None)

        # Step 1.1: Source resolution
        job.status = AnalysisStatus.RESOLVING_SOURCE
        job.current_phase = 1
        job.updated_at = datetime.now(timezone.utc).isoformat()
        _persist(job)
        _cb(1, "resolve", "Resolving source files…", 5)

        resolved_files = resolve_source(config)
        job.resolved_files = [str(f) for f in resolved_files]
        _cb(1, "resolve", f"Found {len(resolved_files)} XML files", 10)

        logger.info("Phase 1.1: Resolved %d files for %s", len(resolved_files), job.project_name)

        # Step 1.2: Parse all mapping XMLs (with parse cache + optional parallelism)
        job.status = AnalysisStatus.PARSING
        _persist(job)

        parse_results = []
        seen_hashes: set[str] = set()
        seen_names: set[str] = set()
        cache_hits = 0
        now_str = datetime.now(timezone.utc).isoformat()

        total_files = len(resolved_files)

        def _get_or_parse(file_path: Path):
            raw = file_path.read_bytes()
            file_hash = hashlib.sha256(raw).hexdigest()
            cached = db.get_cached_parse(file_hash)
            if cached:
                from app.backend.models.schemas import MappingParseResult
                return MappingParseResult.model_validate_json(cached["result_json"]), True
            result = parse_mapping_xml(file_path)
            db.upsert_cached_parse(result.file_hash, result.mapping_name,
                                   result.model_dump_json(), now_str)
            return result, False

        if total_files >= 8:
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = {pool.submit(_get_or_parse, f): f for f in resolved_files}
                done = 0
                for future in as_completed(futures):
                    done += 1
                    pct = 10 + int((done / total_files) * 20)
                    _cb(1, "parse", f"Parsed {done}/{total_files} mappings…", pct)
                    try:
                        result, from_cache = future.result()
                        if result.file_hash in seen_hashes or result.mapping_name in seen_names:
                            continue
                        seen_hashes.add(result.file_hash)
                        seen_names.add(result.mapping_name)
                        parse_results.append(result)
                        if from_cache:
                            cache_hits += 1
                    except Exception as e:
                        logger.warning("Failed to parse %s: %s", futures[future], e)
        else:
            for i, file_path in enumerate(resolved_files):
                pct = 10 + int(((i + 1) / max(total_files, 1)) * 20)
                _cb(1, "parse", f"Parsing {file_path.name}…", pct)
                try:
                    result, from_cache = _get_or_parse(file_path)
                    if result.file_hash in seen_hashes or result.mapping_name in seen_names:
                        continue
                    seen_hashes.add(result.file_hash)
                    seen_names.add(result.mapping_name)
                    parse_results.append(result)
                    if from_cache:
                        cache_hits += 1
                except Exception as e:
                    logger.warning("Failed to parse %s: %s", file_path, e)

        job.parse_results = parse_results
        logger.info("Phase 1.2: Parsed %d/%d mappings (%d cache hits)",
                    len(parse_results), total_files, cache_hits)

        # Diff report vs. most recent previous job for same project
        self._generate_diff_report(job)

        # AI: SQL interpretation (optional, gated by config flag)
        if getattr(config.analysis, "interpret_sql", True) and settings.anthropic_api_key:
            _cb(1, "ai_sql", "Running AI SQL interpretation…", 32)
            try:
                from app.backend.agents.sql_interpreter import interpret_sql_queries
                interpretations = asyncio.run(interpret_sql_queries(parse_results))
                name_to_pr = {pr.mapping_name: pr for pr in parse_results}
                for mapping_name, interp in interpretations.items():
                    if mapping_name in name_to_pr:
                        name_to_pr[mapping_name].sql_interpretations = interp
                logger.info("Phase 1 AI: SQL interpreted %d mappings", len(interpretations))
            except Exception as exc:
                logger.warning("SQL interpretation failed (non-fatal): %s", exc)

        # v1.3: Workflow XML parsing (non-fatal — enrichment only)
        try:
            from app.backend.agents.workflow_parser import parse_workflow_files
            workflow_paths = resolve_workflow_source(config)
            if workflow_paths:
                _cb(1, "workflows", f"Parsing {len(workflow_paths)} workflow files…", 36)
                job.workflow_parse_results = parse_workflow_files(workflow_paths)
                wf_count = sum(len(wr.workflows) for wr in job.workflow_parse_results)
                logger.info(
                    "Phase 1: Parsed %d workflow files → %d workflows",
                    len(workflow_paths), wf_count,
                )
        except Exception as exc:
            logger.warning("Workflow parsing failed (non-fatal): %s", exc)

        # Step 1.3: Build project graph
        job.status = AnalysisStatus.BUILDING_GRAPH
        _persist(job)
        _cb(1, "graph", "Building dependency graph…", 38)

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
        _cb(1, "graph", f"Graph built — {len(project_graph.dependency_edges)} edges", 40)
        _persist(job)

    def _generate_diff_report(self, job: AnalysisJob) -> None:
        """Compare current parse results to the most recent previous job for same project."""
        try:
            all_jobs = db.list_jobs()
            prev_row = next(
                (r for r in all_jobs
                 if r["project_name"] == job.project_name and r["job_id"] != job.job_id),
                None
            )
            if prev_row is None:
                return
            prev = _row_to_job(db.get_job(prev_row["job_id"]))
            if not prev or not prev.parse_results:
                return
            current_names = {pr.mapping_name: pr.file_hash for pr in job.parse_results}
            prev_names = {pr.mapping_name: pr.file_hash for pr in prev.parse_results}
            added = sorted(set(current_names) - set(prev_names))
            removed = sorted(set(prev_names) - set(current_names))
            changed = sorted(
                n for n in set(current_names) & set(prev_names)
                if current_names[n] != prev_names[n]
            )
            job.diff_report = {
                "compared_to_job": prev_row["job_id"],
                "added": added,
                "removed": removed,
                "changed": changed,
            }
            logger.info("Diff: +%d -%d ~%d mappings vs job %s",
                        len(added), len(removed), len(changed), prev_row["job_id"])
        except Exception as exc:
            logger.debug("Diff report generation failed (non-fatal): %s", exc)

    def _run_phase_2(self, job: AnalysisJob, progress_cb=None) -> None:
        """Phase 2: Pattern grouping — extract spines and group by signature."""
        _cb = progress_cb or (lambda *a: None)

        job.status = AnalysisStatus.GROUPING
        job.current_phase = 2
        job.updated_at = datetime.now(timezone.utc).isoformat()
        _persist(job)
        _cb(2, "spines", "Extracting mapping spines…", 45)

        # Step 2.1: Extract spines
        spines = [extract_spine(pr) for pr in job.parse_results]
        job.spines = spines
        _cb(2, "group", "Grouping by pattern signature…", 55)

        # Steps 2.2–2.3: Group and classify
        pattern_groups, unique_mappings = group_mappings(
            job.parse_results,
            spines,
            job.project_config.analysis,
        )

        job.pattern_groups = pattern_groups
        job.unique_mappings = unique_mappings

        logger.info("Phase 2: %d pattern groups, %d unique mappings",
                    len(pattern_groups), len(unique_mappings))

        # AI: expression classification (optional)
        if getattr(job.project_config.analysis, "classify_expressions", False) and settings.anthropic_api_key:
            _cb(2, "ai_expr", "AI: classifying expressions…", 62)
            try:
                from app.backend.agents.expression_classifier import classify_expressions
                classifications = asyncio.run(classify_expressions(job.parse_results))
                name_to_pr = {pr.mapping_name: pr for pr in job.parse_results}
                for key, label in classifications.items():
                    mname, _, port = key.partition("::")
                    if mname in name_to_pr:
                        name_to_pr[mname].expression_classifications[port] = label
                logger.info("Phase 2 AI: classified %d expressions", len(classifications))
            except Exception as exc:
                logger.warning("Expression classification failed (non-fatal): %s", exc)

        # AI: confidence refinement (optional, default off — adds latency)
        if getattr(job.project_config.analysis, "ai_refine_confidence", False) and settings.anthropic_api_key:
            _cb(2, "ai_conf", "AI: refining confidence scores…", 70)
            try:
                from app.backend.agents.confidence_refiner import refine_confidence
                job.pattern_groups = asyncio.run(
                    refine_confidence(job.pattern_groups, job.parse_results)
                )
            except Exception as exc:
                logger.warning("Confidence refinement failed (non-fatal): %s", exc)

        # v1.2: Complexity classification + platform recommendation (deterministic)
        if getattr(job.project_config.analysis, "classify_complexity", True):
            _cb(2, "complexity", "Classifying mapping complexity and target platforms…", 72)
            try:
                from app.backend.agents.complexity_classifier import classify_all_mappings
                effort_hours = getattr(
                    job.project_config.analysis, "effort_hours_per_band",
                    {"LOW": 4.0, "MEDIUM": 12.0, "HIGH": 32.0}
                )
                classifications = classify_all_mappings(job.parse_results, effort_hours)
                # Stamp each GroupMember with its classification
                for group in job.pattern_groups:
                    for member in group.members:
                        if member.mapping_name in classifications:
                            band, platform, signals, hours = classifications[member.mapping_name]
                            member.complexity_band = band
                            member.recommended_platform = platform
                            member.complexity_signals = signals
                            member.estimated_effort_hours = hours
                logger.info(
                    "Phase 2: complexity classified %d mappings", len(classifications)
                )
            except Exception as exc:
                logger.warning("Complexity classification failed (non-fatal): %s", exc)

        # Re-apply preserved overrides from previous run
        self._apply_preserved_overrides(job)

        _cb(2, "group", f"Grouped — {len(pattern_groups)} patterns, {len(unique_mappings)} unique", 75)
        _persist(job)

    def _run_phase_3(self, job: AnalysisJob, progress_cb=None) -> None:
        """Phase 3: Generate strategy JSON + reconciliation manifest."""
        _cb = progress_cb or (lambda *a: None)
        _cb(3, "strategy", "Generating strategy document…", 80)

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

        # v1.2: aggregate complexity + effort across all GroupMembers
        complexity_breakdown: dict[str, int] = {}
        platform_breakdown: dict[str, int] = {}
        total_hours = 0.0
        for group in job.pattern_groups:
            for member in group.members:
                band_val = member.complexity_band.value
                platform_val = member.recommended_platform.value
                complexity_breakdown[band_val] = complexity_breakdown.get(band_val, 0) + 1
                platform_breakdown[platform_val] = platform_breakdown.get(platform_val, 0) + 1
                total_hours += member.estimated_effort_hours

        summary = StrategySummary(
            total_mappings=total,
            pattern_groups=len(job.pattern_groups),
            template_candidates=template_candidates,
            unique_mappings=unique_count,
            scope_reduction_pct=scope_reduction,
            complexity_breakdown=complexity_breakdown,
            platform_breakdown=platform_breakdown,
            total_estimated_hours=total_hours,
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
        job.updated_at = datetime.now(timezone.utc).isoformat()
        _persist(job)

        _cb(3, "strategy", f"Strategy ready — {summary.scope_reduction_pct}% scope reduction", 88)

        # v1.1: Reconciliation manifest generation (deterministic — always runs if enabled)
        if getattr(job.project_config.analysis, "generate_reconciliation_manifest", True):
            _cb(3, "reconciliation", "Building reconciliation test manifest…", 96)
            try:
                from app.backend.agents.reconciliation_builder import build_reconciliation_manifest
                job.reconciliation_manifest = build_reconciliation_manifest(job)
                logger.info("Phase 3: Reconciliation manifest — %d mappings, %d group templates",
                            job.reconciliation_manifest.mapping_count,
                            len(job.reconciliation_manifest.group_templates))
            except Exception as exc:
                logger.warning("Reconciliation manifest build failed (non-fatal): %s", exc)

            # AI annotation (optional — only if API key present)
            if settings.anthropic_api_key and job.reconciliation_manifest:
                _cb(3, "reconciliation_ai", "AI: annotating complex reconciliation checks…", 97)
                try:
                    from app.backend.agents.reconciliation_annotator import annotate_reconciliation_manifest
                    job.reconciliation_manifest = asyncio.run(
                        annotate_reconciliation_manifest(job.reconciliation_manifest, job)
                    )
                except Exception as exc:
                    logger.warning("Reconciliation AI annotation failed (non-fatal): %s", exc)

        # ── v1.8 AI agents ────────────────────────────────────────────────────
        if settings.anthropic_api_key:
            # AI: Risk analysis (semantic hazard detection per mapping)
            if settings.ai_risk_analysis:
                _cb(3, "ai_risk", "AI: analysing migration risks…", 88)
                try:
                    from app.backend.agents.risk_analyst import analyse_risks
                    risk_results = asyncio.run(analyse_risks(job.parse_results))
                    name_to_pr = {pr.mapping_name: pr for pr in job.parse_results}
                    for mname, flags in risk_results.items():
                        if mname in name_to_pr:
                            name_to_pr[mname].ai_risk_flags = flags
                    logger.info("Phase 3 AI: risk analysis flagged %d mappings", len(risk_results))
                except Exception as exc:
                    logger.warning("Risk analysis failed (non-fatal): %s", exc)

            # AI: Duplicate detection (structural fingerprint + Claude validation)
            if settings.ai_duplicate_detection:
                _cb(3, "ai_dup", "AI: detecting duplicate mappings…", 89)
                try:
                    from app.backend.agents.duplicate_detector import detect_duplicates
                    dup_results = asyncio.run(detect_duplicates(job.parse_results))
                    name_to_pr = {pr.mapping_name: pr for pr in job.parse_results}
                    for dup_name, orig_name in dup_results.items():
                        if dup_name in name_to_pr:
                            name_to_pr[dup_name].likely_duplicate_of = orig_name
                    logger.info("Phase 3 AI: detected %d duplicate mappings", len(dup_results))
                except Exception as exc:
                    logger.warning("Duplicate detection failed (non-fatal): %s", exc)

            # AI: Group naming (human-readable business labels for pattern groups)
            if settings.ai_group_naming:
                _cb(3, "ai_name", "AI: naming pattern groups…", 90)
                try:
                    from app.backend.agents.group_namer import name_groups
                    name_results = asyncio.run(name_groups(job.pattern_groups, job.parse_results))
                    for pg in job.pattern_groups:
                        if pg.group_id in name_results:
                            pg.ai_name, pg.ai_description = name_results[pg.group_id]
                    logger.info("Phase 3 AI: named %d groups", len(name_results))
                except Exception as exc:
                    logger.warning("Group naming failed (non-fatal): %s", exc)

            # AI: Effort calibration (refine hour estimates with context awareness)
            if settings.ai_effort_calibration:
                _cb(3, "ai_effort", "AI: calibrating effort estimates…", 91)
                try:
                    from app.backend.agents.effort_calibrator import calibrate_effort
                    effort_results = asyncio.run(
                        calibrate_effort(job.parse_results, job.pattern_groups)
                    )
                    name_to_member: dict[str, "GroupMember"] = {}
                    for pg in job.pattern_groups:
                        for m in pg.members:
                            name_to_member[m.mapping_name] = m
                    for mname, (cal_hours, rationale) in effort_results.items():
                        if mname in name_to_member:
                            name_to_member[mname].calibrated_effort_hours = cal_hours
                            name_to_member[mname].effort_rationale = rationale
                    logger.info("Phase 3 AI: calibrated effort for %d mappings", len(effort_results))
                except Exception as exc:
                    logger.warning("Effort calibration failed (non-fatal): %s", exc)

            # AI: Anomaly detection (hybrid statistical + Claude)
            if settings.ai_anomaly_detection:
                _cb(3, "ai_anomaly", "AI: detecting anomalies…", 92)
                try:
                    from app.backend.agents.anomaly_detector import detect_anomalies
                    anomalies = asyncio.run(detect_anomalies(job.pattern_groups, job.parse_results))
                    job.anomaly_report = anomalies
                    logger.info("Phase 3 AI: detected %d anomalies", len(anomalies))
                except Exception as exc:
                    logger.warning("Anomaly detection failed (non-fatal): %s", exc)

            # AI: Reviewer brief (markdown summary for Tech Lead pre-approval)
            if settings.ai_reviewer_brief:
                _cb(3, "ai_brief", "AI: generating reviewer brief…", 93)
                try:
                    from app.backend.agents.reviewer_brief import generate_reviewer_brief
                    job.reviewer_brief = asyncio.run(generate_reviewer_brief(job))
                    logger.info("Phase 3 AI: reviewer brief generated (%d chars)", len(job.reviewer_brief or ""))
                except Exception as exc:
                    logger.warning("Reviewer brief failed (non-fatal): %s", exc)

            # AI: Strategy narrative (executive plain-text paragraph for PDFs/reports)
            if settings.ai_strategy_narrative:
                _cb(3, "ai_narrative", "AI: generating strategy narrative…", 94)
                try:
                    from app.backend.agents.strategy_narrator import generate_strategy_narrative
                    job.strategy_narrative = asyncio.run(generate_strategy_narrative(job))
                    logger.info("Phase 3 AI: strategy narrative generated (%d chars)", len(job.strategy_narrative or ""))
                except Exception as exc:
                    logger.warning("Strategy narrative failed (non-fatal): %s", exc)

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

    def _apply_preserved_overrides(self, job: AnalysisJob) -> None:
        """Re-apply CONFIRM / MOVE / INDIVIDUALIZE overrides from a previous run."""
        if not job.preserved_overrides:
            return
        applied = 0
        for ov in job.preserved_overrides:
            action = ov.get("action")
            mapping_name = ov.get("mapping_name")
            from_group = ov.get("from_group")
            to_group = ov.get("to_group")
            try:
                if action == OverrideAction.CONFIRM.value:
                    self._confirm_mapping(job, mapping_name, from_group)
                    applied += 1
                elif action == OverrideAction.INDIVIDUALIZE.value:
                    self._individualize_mapping(job, mapping_name, from_group)
                    applied += 1
                elif action == OverrideAction.MOVE.value:
                    # Only re-apply if the target group still exists
                    target_ids = {g.group_id for g in job.pattern_groups}
                    if to_group and to_group in target_ids:
                        self._move_mapping(job, mapping_name, from_group, to_group)
                        applied += 1
                    else:
                        logger.debug(
                            "Preserved MOVE skipped (target group %s no longer exists): %s",
                            to_group, mapping_name,
                        )
            except ValueError:
                logger.debug("Preserved override skipped (mapping not found): %s", mapping_name)
        if applied:
            logger.info("Re-applied %d/%d preserved overrides", applied, len(job.preserved_overrides))

    def submit_review(
        self,
        job_id: str,
        decision: ReviewDecision,
        reviewer_name: str,
        reviewer_role: str = "",
        notes: str = "",
    ) -> AnalysisJob:
        """Record APPROVE or REJECT decision and update job status."""
        # Accept both ReviewDecision enum and plain string (e.g. "APPROVED")
        if isinstance(decision, str):
            decision = ReviewDecision(decision)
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
            _notify_sync("review_approved", {"job_id": job_id, "reviewer": reviewer_name})
            _push_notification(
                "review_approved", job_id,
                f"Strategy approved — {job.project_name}",
                f"Approved by {reviewer_name}. Ready to export.",
            )
        else:
            job.status = AnalysisStatus.REJECTED
            _notify_sync("review_rejected", {"job_id": job_id, "reviewer": reviewer_name})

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

    def reopen_job(
        self,
        job_id: str,
        reviewer_name: str,
        reason: str = "",
    ) -> AnalysisJob:
        """Re-open an APPROVED job back to AWAITING_REVIEW for amendment.

        The approval record is preserved in the audit trail. A new audit
        entry is appended recording who re-opened and why.
        """
        job = self.get_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id}")
        if job.status != AnalysisStatus.APPROVED:
            raise ValueError(
                f"Job {job_id} cannot be re-opened (status: {job.status.value}). "
                "Only APPROVED jobs can be re-opened."
            )

        now = datetime.now(timezone.utc).isoformat()
        job.status = AnalysisStatus.AWAITING_REVIEW
        job.updated_at = now
        job.audit_trail.append({
            "action": "review:reopened",
            "reviewer_name": reviewer_name,
            "timestamp": now,
            "details": {"reason": reason},
        })

        _push_notification(
            "review_reopened", job_id,
            f"Strategy re-opened — {job.project_name}",
            f"Re-opened by {reviewer_name}. {('Reason: ' + reason) if reason else 'Awaiting amendment.'}",
        )
        _persist(job)
        logger.info(
            "Job %s re-opened by %s (reason: %s)", job_id, reviewer_name, reason or "none"
        )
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

            # Track for override preservation across re-runs
            if ov.action in (OverrideAction.CONFIRM, OverrideAction.INDIVIDUALIZE, OverrideAction.MOVE):
                job.preserved_overrides.append({
                    "action": ov.action.value,
                    "mapping_name": ov.mapping_name,
                    "from_group": ov.from_group,
                    "to_group": ov.to_group,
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
            # v1.2: re-aggregate complexity/effort after override mutations
            complexity_breakdown: dict[str, int] = {}
            platform_breakdown: dict[str, int] = {}
            total_hours = 0.0
            for group in job.pattern_groups:
                for member in group.members:
                    band_val = member.complexity_band.value
                    plat_val = member.recommended_platform.value
                    complexity_breakdown[band_val] = complexity_breakdown.get(band_val, 0) + 1
                    platform_breakdown[plat_val] = platform_breakdown.get(plat_val, 0) + 1
                    total_hours += member.estimated_effort_hours
            job.strategy.summary.complexity_breakdown = complexity_breakdown
            job.strategy.summary.platform_breakdown = platform_breakdown
            job.strategy.summary.total_estimated_hours = total_hours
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

    def list_jobs(self, limit: int = 50, offset: int = 0) -> list[dict]:
        """List all jobs (lightweight — no state decompression)."""
        return db.list_jobs(limit=limit, offset=offset)
