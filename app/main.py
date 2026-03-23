"""
InformaticaProjectAnalysis — FastAPI application.

Entry point: python -m app.main
"""

import logging
import queue
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.middleware.base import BaseHTTPMiddleware

from app.backend.agents.config_parser import ConfigParseError
from app.backend.config import settings
from app.backend.db import database as db
from app.backend.models.schemas import (
    ChatRequest,
    ChatResponse,
    GroupNoteRequest,
    OverrideRequest,
    ReconciliationResult,
    ReopenRequest,
    ReviewRequest,
)
from app.backend.orchestrator import AnalysisOrchestrator

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_APP_DIR = Path(__file__).resolve().parent
_FRONTEND_DIR = _APP_DIR / "frontend"

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)-8s %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# SSE progress queues  (job_id → stdlib queue, populated by worker thread)
# ---------------------------------------------------------------------------

_progress_queues: dict[str, queue.Queue] = {}

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

orchestrator = AnalysisOrchestrator()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    logger.info("Database initialized")
    if settings.watcher_enabled:
        import asyncio
        from app.backend.watcher import run_watcher_loop
        asyncio.create_task(
            run_watcher_loop(orchestrator, settings.watcher_dir, settings.watcher_poll_interval_secs)
        )
        logger.info("Watcher started on %s", settings.watcher_dir)
    yield


app = FastAPI(
    title="InformaticaProjectAnalysis",
    version="1.8.0",
    description="Informatica PowerCenter project analysis and pattern grouping tool",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins or ["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Security headers middleware
# ---------------------------------------------------------------------------

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        if settings.https_mode:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response


app.add_middleware(SecurityHeadersMiddleware)


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------

limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------

class FolderRequest(BaseModel):
    config_path: str
    previous_job_id: str | None = None


class TriggerRequest(BaseModel):
    project_name: str
    source_type: str = "folder"
    source_location: str
    source_branch: str | None = None
    include_globs: list[str] = []
    exclude_globs: list[str] = []
    previous_job_id: str | None = None


class JobSummary(BaseModel):
    job_id: str
    project_name: str
    status: str
    current_phase: int
    created_at: str
    updated_at: str
    error: str | None = None


# ---------------------------------------------------------------------------
# Auth dependency
# ---------------------------------------------------------------------------

def verify_api_key(x_api_key: str = Header(default="")) -> None:
    """Check X-API-Key header when settings.api_key is non-empty."""
    if settings.api_key and not secrets.compare_digest(x_api_key, settings.api_key):
        raise HTTPException(status_code=403, detail="Invalid API key")


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health():
    return {"status": "ok", "version": "1.8.0"}


@app.post("/api/projects/folder")
@limiter.limit("10/minute")
def start_analysis_from_folder(request: Request, body: FolderRequest, _auth=None):
    """Start analysis from a project config YAML file path (async via SSE)."""
    import asyncio
    _auth = verify_api_key(request.headers.get("x-api-key", ""))

    # Validate path
    if ".." in body.config_path:
        raise HTTPException(status_code=400, detail="Invalid config path")

    try:
        job = orchestrator.create_job_from_yaml(body.config_path)
    except ConfigParseError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Copy preserved overrides from previous job if requested
    if body.previous_job_id:
        prev = orchestrator.get_job(body.previous_job_id)
        if prev and prev.preserved_overrides:
            job.preserved_overrides = list(prev.preserved_overrides)
            orchestrator._persist(job)

    # Start analysis in a background thread and set up SSE queue
    q: queue.Queue = queue.Queue()
    _progress_queues[job.job_id] = q
    loop = asyncio.get_event_loop()
    loop.run_in_executor(None, orchestrator.run_analysis_with_progress, job.job_id, q)

    return _job_summary(orchestrator.get_job(job.job_id))


@app.post("/api/projects/trigger")
@limiter.limit("10/minute")
def trigger_analysis(request: Request, body: TriggerRequest):
    """Trigger analysis with inline config (CI/CD use)."""
    import asyncio
    from app.backend.models.schemas import (
        AnalysisSettings, OutputConfig, ProjectConfig, ProjectScope, ProjectSource, ReviewConfig,
    )
    verify_api_key(request.headers.get("x-api-key", ""))

    if ".." in body.source_location:
        raise HTTPException(status_code=400, detail="Invalid source location")

    source = ProjectSource(type=body.source_type, location=body.source_location, branch=body.source_branch)
    scope = ProjectScope()
    if body.include_globs:
        scope.mappings.include = body.include_globs
    if body.exclude_globs:
        scope.mappings.exclude = body.exclude_globs

    config = ProjectConfig(
        project=ProjectConfig.ProjectMeta(name=body.project_name),
        source=source,
        scope=scope,
        analysis=AnalysisSettings(),
        review=ReviewConfig(),
        output=OutputConfig(),
    )

    job = orchestrator.create_job(config)

    if body.previous_job_id:
        prev = orchestrator.get_job(body.previous_job_id)
        if prev and prev.preserved_overrides:
            job.preserved_overrides = list(prev.preserved_overrides)
            orchestrator._persist(job)

    q: queue.Queue = queue.Queue()
    _progress_queues[job.job_id] = q
    loop = asyncio.get_event_loop()
    loop.run_in_executor(None, orchestrator.run_analysis_with_progress, job.job_id, q)

    return _job_summary(orchestrator.get_job(job.job_id))


@app.post("/api/projects/zip")
@limiter.limit("5/minute")
async def start_analysis_from_zip(request: Request):
    """Upload a ZIP file and start analysis."""
    import asyncio
    from fastapi import UploadFile
    from app.backend.models.schemas import (
        AnalysisSettings, OutputConfig, ProjectConfig, ProjectScope, ProjectSource, ReviewConfig,
    )
    verify_api_key(request.headers.get("x-api-key", ""))

    form = await request.form()
    file: UploadFile = form.get("file")
    project_name: str = form.get("project_name", "uploaded_project")

    if file is None:
        raise HTTPException(status_code=400, detail="No file uploaded")

    # Size check
    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    content = await file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise HTTPException(status_code=413, detail=f"File exceeds {settings.max_upload_size_mb} MB limit")

    # Save ZIP
    import uuid
    upload_dir = Path(settings.output_dir) / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    zip_path = upload_dir / f"{uuid.uuid4().hex}.zip"
    zip_path.write_bytes(content)

    source = ProjectSource(type="zip", location=str(zip_path))
    config = ProjectConfig(
        project=ProjectConfig.ProjectMeta(name=project_name),
        source=source,
        scope=ProjectScope(),
        analysis=AnalysisSettings(),
        review=ReviewConfig(),
        output=OutputConfig(),
    )

    job = orchestrator.create_job(config)
    q: queue.Queue = queue.Queue()
    _progress_queues[job.job_id] = q
    loop = asyncio.get_event_loop()
    loop.run_in_executor(None, orchestrator.run_analysis_with_progress, job.job_id, q)

    return _job_summary(orchestrator.get_job(job.job_id))


@app.get("/api/projects")
def list_projects(limit: int = Query(default=50, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    """List all analysis jobs (paginated)."""
    rows = orchestrator.list_jobs(limit=limit, offset=offset)
    return [
        JobSummary(
            job_id=r["job_id"],
            project_name=r["project_name"],
            status=r["status"],
            current_phase=r["current_phase"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
            error=r.get("error"),
        ).model_dump()
        for r in rows
    ]


@app.get("/api/projects/{job_id}")
def get_project(job_id: str):
    """Get analysis job state."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    return _job_summary(job)


@app.get("/api/projects/{job_id}/progress")
async def stream_progress(job_id: str):
    """SSE endpoint streaming analysis progress events."""
    import asyncio
    import json as _json

    async def _gen():
        loop = asyncio.get_event_loop()
        q = _progress_queues.get(job_id)
        if q is None:
            # Job either already done or never started with SSE
            yield f"data: {_json.dumps({'phase': 0, 'step': 'done', 'message': 'No active stream', 'pct': 100})}\n\n"
            return
        while True:
            try:
                msg = await loop.run_in_executor(None, q.get, True, 30.0)
            except Exception:
                break
            if msg is None:
                break
            yield f"data: {_json.dumps(msg)}\n\n"
        _progress_queues.pop(job_id, None)

    return StreamingResponse(_gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/projects/{job_id}/strategy.json")
def get_strategy_json(job_id: str):
    """Download strategy JSON (streams for large payloads)."""
    import json as _json
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    if job.strategy is None:
        raise HTTPException(
            status_code=400,
            detail=f"Strategy not yet generated. Job status: {job.status}",
        )

    content = job.strategy.model_dump()
    json_bytes = _json.dumps(content).encode()
    if len(json_bytes) > 1_000_000:
        return StreamingResponse(iter([json_bytes]), media_type="application/json")
    return JSONResponse(content=content)


@app.get("/api/projects/{job_id}/strategy.pdf")
def get_strategy_pdf(job_id: str):
    """Download strategy as PDF report."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    if job.strategy is None:
        raise HTTPException(status_code=400, detail=f"Strategy not yet generated. Job status: {job.status}")

    from app.backend.agents.pdf_generator import generate_strategy_pdf

    buf = generate_strategy_pdf(job)
    filename = f"{job.project_name}_strategy.pdf"
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/projects/{job_id}/strategy.xlsx")
def get_strategy_excel(job_id: str):
    """Download strategy as Excel workbook."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    if job.strategy is None:
        raise HTTPException(
            status_code=400,
            detail=f"Strategy not yet generated. Job status: {job.status}",
        )

    from app.backend.agents.excel_generator import generate_strategy_workbook

    buf = generate_strategy_workbook(job)
    filename = f"{job.project_name}_strategy.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.delete("/api/projects/{job_id}")
def delete_project(job_id: str):
    """Permanently delete a job and all its data."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    deleted = db.delete_job(job_id)
    if not deleted:
        raise HTTPException(status_code=500, detail="Failed to delete job")
    return {"deleted": True, "job_id": job_id}


@app.get("/api/projects/{job_id}/groups")
def get_pattern_groups(job_id: str):
    """Get pattern groups with members."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return [g.model_dump() for g in job.pattern_groups]


@app.get("/api/projects/{job_id}/groups/{group_id}")
def get_pattern_group(job_id: str, group_id: str):
    """Get a single pattern group detail."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    for g in job.pattern_groups:
        if g.group_id == group_id:
            return g.model_dump()

    raise HTTPException(status_code=404, detail=f"Group not found: {group_id}")


@app.get("/api/projects/{job_id}/graph")
def get_dependency_graph(job_id: str):
    """Get dependency graph data."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    if job.project_graph is None:
        raise HTTPException(
            status_code=400,
            detail="Project graph not yet built",
        )

    return {
        "dependency_edges": [e.model_dump() for e in job.project_graph.dependency_edges],
        "shared_assets": [a.model_dump() for a in job.project_graph.shared_assets],
        "mapping_count": job.project_graph.mapping_count,
    }


# ---------------------------------------------------------------------------
# Phase 4: Review Gate
# ---------------------------------------------------------------------------

@app.post("/api/projects/{job_id}/review")
def submit_review(job_id: str, request: ReviewRequest):
    """Submit APPROVE or REJECT decision."""
    try:
        job = orchestrator.submit_review(
            job_id=job_id,
            decision=request.decision,
            reviewer_name=request.reviewer_name,
            reviewer_role=request.reviewer_role,
            notes=request.notes,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return _job_summary(job)


@app.post("/api/projects/{job_id}/reopen")
@limiter.limit("10/minute")
async def reopen_job(job_id: str, body: ReopenRequest, request: Request):
    """
    Re-open an APPROVED job back to AWAITING_REVIEW for amendment.

    Preserves the original approval in the audit trail and appends
    a re-open event. Override controls re-activate.
    """
    try:
        job = orchestrator.reopen_job(
            job_id,
            reviewer_name=body.reviewer_name,
            reason=body.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return _job_summary(job)


@app.post("/api/projects/{job_id}/override")
def submit_overrides(job_id: str, request: OverrideRequest):
    """Apply mapping overrides (confirm/move/individualize)."""
    try:
        job = orchestrator.apply_overrides(
            job_id=job_id,
            overrides=request.overrides,
            reviewer_name=request.reviewer_name,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return [g.model_dump() for g in job.pattern_groups]


@app.post("/api/projects/{job_id}/groups/{group_id}/notes")
def add_group_note(job_id: str, group_id: str, request: GroupNoteRequest):
    """Add a reviewer note to a pattern group."""
    try:
        job = orchestrator.add_group_note(
            job_id=job_id,
            group_id=group_id,
            note=request.note,
            reviewer_name=request.reviewer_name,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    for g in job.pattern_groups:
        if g.group_id == group_id:
            return g.model_dump()

    raise HTTPException(status_code=404, detail=f"Group not found: {group_id}")


@app.get("/api/projects/{job_id}/diff")
def get_diff_report(job_id: str):
    """Get diff report comparing this job to the previous run for the same project."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    return {"diff_report": job.diff_report}


@app.get("/api/projects/{job_id}/recommendations")
async def get_recommendations(job_id: str, refresh: bool = False):
    """
    Get pre-migration recommendations for a job (deterministic + AI).
    Results are cached in job state after first generation.
    Pass ?refresh=true to force regeneration (new AI pass).
    """
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    if job.strategy is None:
        raise HTTPException(status_code=400, detail="Analysis not complete yet")

    # Serve from cache unless forced refresh
    if job.recommendations and not refresh:
        return {
            "job_id": job_id,
            "project_name": job.project_name,
            "recommendation_count": len(job.recommendations),
            "recommendations": job.recommendations,
            "cached": True,
        }

    # Generate, persist, return
    from app.backend.agents.recommendations_engine import generate_recommendations
    recs = await generate_recommendations(job)

    state = db.get_job(job_id)["state"]
    state["recommendations"] = recs
    db.update_job(job_id, state=state)

    return {
        "job_id": job_id,
        "project_name": job.project_name,
        "recommendation_count": len(recs),
        "recommendations": recs,
        "cached": False,
    }


@app.get("/api/projects/{job_id}/anomalies")
def get_anomaly_report(job_id: str):
    """Get the AI-detected anomaly report for a job (v1.8)."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    return {
        "job_id": job_id,
        "anomaly_count": len(job.anomaly_report),
        "anomalies": job.anomaly_report,
    }


@app.get("/api/projects/{job_id}/reviewer-brief")
def get_reviewer_brief(job_id: str):
    """Get the AI-generated reviewer brief for a job (v1.8)."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    return {
        "job_id": job_id,
        "reviewer_brief": job.reviewer_brief,
    }


@app.get("/api/projects/{job_id}/artifacts")
def get_artifacts(job_id: str):
    """List available download artifacts for a job."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    artifacts = []
    if job.strategy is not None:
        base = f"/api/projects/{job_id}"
        artifacts = [
            {"name": "strategy.json", "url": f"{base}/strategy.json", "media_type": "application/json"},
            {"name": "strategy.xlsx", "url": f"{base}/strategy.xlsx", "media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
            {"name": "strategy.pdf", "url": f"{base}/strategy.pdf", "media_type": "application/pdf"},
        ]
        if job.reconciliation_manifest is not None:
            artifacts += [
                {"name": "reconciliation.json", "url": f"{base}/reconciliation.json", "media_type": "application/json"},
                {"name": "reconciliation.xlsx", "url": f"{base}/reconciliation.xlsx", "media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
            ]
        if getattr(job, "workflow_parse_results", None):
            artifacts.append(
                {"name": "workflows.json", "url": f"{base}/workflows", "media_type": "application/json"}
            )
    return {"artifacts": artifacts}


@app.get("/api/projects/{job_id}/reconciliation.json")
def get_reconciliation_json(job_id: str):
    """Download the reconciliation test manifest as JSON."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    if job.reconciliation_manifest is None:
        raise HTTPException(status_code=404, detail="Reconciliation manifest not yet generated")
    filename = f"{job.project_name}_reconciliation.json"
    return StreamingResponse(
        iter([job.reconciliation_manifest.model_dump_json(indent=2).encode()]),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/projects/{job_id}/reconciliation.xlsx")
def get_reconciliation_xlsx(job_id: str):
    """Download the reconciliation test manifest as Excel."""
    from io import BytesIO
    from app.backend.agents.reconciliation_xlsx import generate_reconciliation_xlsx

    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    if job.reconciliation_manifest is None:
        raise HTTPException(status_code=404, detail="Reconciliation manifest not yet generated")
    buf: BytesIO = generate_reconciliation_xlsx(job.reconciliation_manifest)
    filename = f"{job.project_name}_reconciliation.xlsx"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/projects/{job_id}/reconciliation/results")
@limiter.limit("10/minute")
def post_reconciliation_results(job_id: str, result: ReconciliationResult, request: Request):
    """
    Optional POST-back from the conversion tool reporting reconciliation test outcomes.
    Stores the result on the job for visibility in the UI.
    """
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    from datetime import datetime, timezone
    result.job_id = job_id
    result.tested_at = result.tested_at or datetime.now(timezone.utc).isoformat()
    # Replace existing result for the same mapping, or append
    existing = [r for r in job.reconciliation_results if r.mapping_name != result.mapping_name]
    existing.append(result)
    job.reconciliation_results = existing
    from app.backend.orchestrator import _persist
    _persist(job)
    return {"status": "ok", "mapping_name": result.mapping_name, "result": result.result}


@app.get("/api/projects/{job_id}/workflows")
def get_workflows(job_id: str):
    """
    Summary of workflow→session→mapping linkage discovered during Phase 1.

    Returns the list of WorkflowParseResult objects (v1.3).
    If no workflow XMLs were parsed, returns an empty list.
    """
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    results = getattr(job, "workflow_parse_results", [])
    # Build a flat index: mapping_name → workflow_name for convenience
    index: dict[str, str] = {}
    for wr in results:
        for wf in wr.workflows:
            for session in wf.sessions:
                if session.mapping_name:
                    index[session.mapping_name] = wf.workflow_name
    return {
        "workflow_file_count": len(results),
        "workflow_count": sum(len(wr.workflows) for wr in results),
        "mapping_to_workflow": index,
        "parse_errors": [
            {"file": wr.file_path, "errors": wr.parse_errors}
            for wr in results if wr.parse_errors
        ],
    }


@app.get("/api/programmes")
def list_programmes():
    """
    List all distinct programme names across all jobs (v1.5).
    A programme is a portfolio grouping key set in project.programme in the YAML.
    Returns programmes with basic project counts.
    """
    all_jobs = orchestrator.list_jobs(limit=1000)
    programme_projects: dict[str, list[str]] = {}
    for row in all_jobs:
        job = orchestrator.get_job(row["job_id"])
        if job is None:
            continue
        prog = getattr(job.project_config.project, "programme", "") or ""
        if not prog:
            continue
        if prog not in programme_projects:
            programme_projects[prog] = []
        if job.project_name not in programme_projects[prog]:
            programme_projects[prog].append(job.project_name)
    return {
        "programmes": [
            {"name": p, "project_count": len(projs), "projects": projs}
            for p, projs in sorted(programme_projects.items())
        ]
    }


@app.get("/api/programmes/{programme_name}")
def get_programme(programme_name: str):
    """
    Portfolio aggregate view for a named programme (v1.5).

    Aggregates metrics across all APPROVED or AWAITING_REVIEW jobs whose
    project.programme matches the given programme name.

    Returns:
    - per-project summary (mappings, status, effort hours, complexity)
    - portfolio totals (total mappings, effort, complexity breakdown, platform mix)
    - SCD2 mapping count across the programme
    """
    all_jobs = orchestrator.list_jobs(limit=1000)

    matched_jobs = []
    for row in all_jobs:
        job = orchestrator.get_job(row["job_id"])
        if job is None:
            continue
        prog = getattr(job.project_config.project, "programme", "") or ""
        if prog.lower() != programme_name.lower():
            continue
        matched_jobs.append(job)

    if not matched_jobs:
        raise HTTPException(
            status_code=404,
            detail=f"No jobs found for programme '{programme_name}'"
        )

    # Aggregate
    total_mappings = 0
    total_hours = 0.0
    complexity_totals: dict[str, int] = {}
    platform_totals: dict[str, int] = {}
    scd2_count = 0
    projects = []

    for job in matched_jobs:
        s = job.strategy.summary if job.strategy else None
        proj_mappings = s.total_mappings if s else len(job.parse_results)
        proj_hours = s.total_estimated_hours if s else 0.0
        proj_complexity = s.complexity_breakdown if s else {}
        proj_platforms = s.platform_breakdown if s else {}
        proj_scd2 = sum(
            1 for m in (job.reconciliation_manifest.mappings if job.reconciliation_manifest else [])
            if getattr(m, "reconciliation_pattern", "") == "SCD2"
        )

        total_mappings += proj_mappings
        total_hours += proj_hours
        scd2_count += proj_scd2
        for band, cnt in proj_complexity.items():
            complexity_totals[band] = complexity_totals.get(band, 0) + cnt
        for plat, cnt in proj_platforms.items():
            platform_totals[plat] = platform_totals.get(plat, 0) + cnt

        projects.append({
            "job_id": job.job_id,
            "project_name": job.project_name,
            "status": job.status.value if hasattr(job.status, "value") else str(job.status),
            "total_mappings": proj_mappings,
            "estimated_hours": proj_hours,
            "complexity_breakdown": proj_complexity,
            "scd2_mapping_count": proj_scd2,
            "scope_reduction_pct": s.scope_reduction_pct if s else 0,
        })

    return {
        "programme": programme_name,
        "project_count": len(matched_jobs),
        "projects": projects,
        "totals": {
            "total_mappings": total_mappings,
            "total_estimated_hours": round(total_hours, 1),
            "complexity_breakdown": complexity_totals,
            "platform_breakdown": platform_totals,
            "scd2_mapping_count": scd2_count,
        },
    }


@app.get("/api/audit")
def get_audit_trail(job_id: str | None = Query(default=None)):
    """Audit trail of review decisions and overrides."""
    if job_id:
        job = orchestrator.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
        return {"audit_entries": job.audit_trail}
    return {"audit_entries": []}


# ---------------------------------------------------------------------------
# v1.8 Team Chat  (all roles — open; username from X-Username header)
# ---------------------------------------------------------------------------

@app.post("/api/projects/{job_id}/chat")
@limiter.limit("30/minute")
async def post_chat_message(job_id: str, body: ChatRequest, request: Request):
    """
    Send a message to the project's AI chat assistant.

    The assistant has full context of the analysis strategy, groups, risks,
    and anomalies. All team members can use this.

    Optional: pass X-Username and X-Role headers to personalize responses.
    """
    if not settings.chat_enabled:
        raise HTTPException(status_code=503, detail="Team chat is not enabled on this server")

    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    if not settings.anthropic_api_key:
        raise HTTPException(
            status_code=503,
            detail="AI features require ANTHROPIC_API_KEY to be configured"
        )

    username = request.headers.get("X-Username", "user")
    role     = request.headers.get("X-Role", "")

    # Fetch conversation history for this job
    history_rows = db.get_chat_history(job_id, limit=settings.chat_history_limit)
    from app.backend.models.schemas import ChatMessage as ChatMsg
    history = [
        ChatMsg(
            message_id=r["message_id"],
            job_id=r["job_id"],
            username=r["username"],
            role=r["role"],
            content=r["content"],
            created_at=r["created_at"],
        )
        for r in history_rows
    ]

    # Persist the user message
    from datetime import datetime, timezone
    import uuid as _uuid
    now = datetime.now(timezone.utc).isoformat()
    user_msg_id = _uuid.uuid4().hex[:16]
    db.save_chat_message(
        message_id=user_msg_id,
        job_id=job_id,
        username=username,
        role="user",
        content=body.message,
        created_at=now,
    )

    # Run the AI chat turn
    from app.backend.agents.team_chat import chat_turn
    reply = await chat_turn(job, history, body.message, username=username, role=role)

    # Persist the assistant reply
    asst_msg_id = _uuid.uuid4().hex[:16]
    now2 = datetime.now(timezone.utc).isoformat()
    db.save_chat_message(
        message_id=asst_msg_id,
        job_id=job_id,
        username="assistant",
        role="assistant",
        content=reply,
        created_at=now2,
    )

    return ChatResponse(
        message_id=asst_msg_id,
        content=reply,
        created_at=now2,
    )


@app.get("/api/projects/{job_id}/chat/history")
def get_chat_history(
    job_id: str,
    limit: int = Query(default=50, ge=1, le=200),
):
    """
    Retrieve the chat history for a project.

    Returns messages oldest-first so the UI can render the conversation
    in chronological order.
    """
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    rows = db.get_chat_history(job_id, limit=limit)
    return {
        "job_id": job_id,
        "messages": rows,
        "count": len(rows),
    }


@app.delete("/api/projects/{job_id}/chat")
def clear_chat_history(job_id: str):
    """
    Clear all chat messages for a project.

    Useful for resetting context when starting a new review cycle.
    """
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    deleted = db.clear_chat_history(job_id)
    return {"job_id": job_id, "deleted_count": deleted}


@app.get("/api/stats")
def get_programme_stats():
    """
    Return aggregate statistics across all analysis jobs.
    Used by the landing page metrics bar.
    """
    all_jobs = orchestrator.list_jobs(limit=1000)
    total_projects = len(all_jobs)
    awaiting_review = sum(1 for j in all_jobs if j.get("status") == "AWAITING_REVIEW")
    approved = sum(1 for j in all_jobs if j.get("status") == "APPROVED")

    # For mapping counts and scope reduction we need to load full jobs
    total_mappings = 0
    scope_reductions: list[float] = []
    total_pattern_groups = 0

    for row in all_jobs:
        job = orchestrator.get_job(row["job_id"])
        if job is None:
            continue
        s = job.strategy.summary if job.strategy else None
        if s:
            total_mappings += s.total_mappings
            if s.scope_reduction_pct:
                scope_reductions.append(s.scope_reduction_pct)
            total_pattern_groups += s.pattern_groups

    avg_scope_reduction = (
        round(sum(scope_reductions) / len(scope_reductions), 1)
        if scope_reductions else 0.0
    )

    return {
        "total_projects": total_projects,
        "total_mappings": total_mappings,
        "avg_scope_reduction": avg_scope_reduction,
        "awaiting_review": awaiting_review,
        "approved": approved,
        "total_pattern_groups": total_pattern_groups,
    }


# ---------------------------------------------------------------------------
# In-app notifications
# ---------------------------------------------------------------------------

@app.get("/api/notifications")
def get_notifications(limit: int = Query(default=20, ge=1, le=100)):
    """Return the most recent in-app notifications, newest first."""
    return db.get_notifications(limit=limit)


# ---------------------------------------------------------------------------
# System status & demo
# ---------------------------------------------------------------------------

@app.get("/api/system/status")
def system_status():
    """Return system capability flags — used by the UI to show/hide features."""
    return {
        "ai_enabled": bool(settings.anthropic_api_key),
        "version": "1.8.2",
    }


@app.get("/api/demo/download")
def download_demo_zip():
    """Serve the bundled ACME DW demo ZIP (10 synthetic mappings)."""
    demo_path = _FRONTEND_DIR / "demo" / "acme_dw_demo.zip"
    if not demo_path.exists():
        raise HTTPException(status_code=404, detail="Demo file not found")
    return FileResponse(
        demo_path,
        media_type="application/zip",
        filename="acme_dw_demo.zip",
    )


# ---------------------------------------------------------------------------
# Frontend
# ---------------------------------------------------------------------------

@app.get("/")
def serve_frontend():
    """Serve the single-page React frontend."""
    return FileResponse(_FRONTEND_DIR / "index.html", media_type="text/html")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _job_summary(job) -> dict:
    return JobSummary(
        job_id=job.job_id,
        project_name=job.project_name,
        status=job.status.value if hasattr(job.status, "value") else job.status,
        current_phase=job.current_phase,
        created_at=job.created_at,
        updated_at=job.updated_at,
        error=job.error,
    ).model_dump()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logger.info("Starting InformaticaProjectAnalysis on %s:%d", settings.host, settings.port)
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=True,
        log_level=settings.log_level.lower(),
    )
