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
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.middleware.base import BaseHTTPMiddleware

from app.backend.agents.config_parser import ConfigParseError
from app.backend.auth import get_current_user, require_role
from app.backend.config import settings
from app.backend.db import database as db
from app.backend.models.schemas import (
    AssignmentRequest,
    CreateUserRequest,
    GroupNoteRequest,
    LoginRequest,
    OverrideRequest,
    ReconciliationResult,
    ReviewRequest,
    UpdateUserRequest,
    UserPublic,
    UserRole,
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
    version="1.7.0",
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
# Auth dependency (CI/CD API key — pre-existing)
# ---------------------------------------------------------------------------

def verify_api_key(x_api_key: str = Header(default="")) -> None:
    """Check X-API-Key header when settings.api_key is non-empty."""
    if settings.api_key and not secrets.compare_digest(x_api_key, settings.api_key):
        raise HTTPException(status_code=403, detail="Invalid API key")


# ---------------------------------------------------------------------------
# Auth endpoints (v1.6)
# ---------------------------------------------------------------------------

@app.post("/api/auth/login", response_model=dict)
def login(req: LoginRequest):
    """Authenticate and return a JWT access token."""
    from app.backend.auth import create_access_token, verify_password  # noqa: PLC0415
    user = db.get_user_by_username(req.username)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    db.touch_user_login(user.user_id)
    token = create_access_token(user.user_id, user.username, user.role.value)
    pub = UserPublic(
        user_id=user.user_id,
        username=user.username,
        role=user.role,
        display_name=user.display_name,
        is_active=user.is_active,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )
    return {"access_token": token, "token_type": "bearer", "user": pub.model_dump()}


@app.post("/api/auth/logout")
def logout(current_user: UserPublic = Depends(get_current_user)):
    """
    Invalidate the current session token (client-side).

    JWT is stateless — the server does not maintain a blocklist. Calling this
    endpoint signals intent to log out; the client must discard the token.
    Tokens expire naturally after 8 hours.
    """
    return {"ok": True, "message": "Token invalidated client-side. Please discard your access token."}


@app.get("/api/auth/me", response_model=UserPublic)
def me(current_user: UserPublic = Depends(get_current_user)):
    """Return the currently authenticated user."""
    return current_user


@app.get("/api/users")
def list_users(current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD))):
    """List all users. TECH_LEAD only."""
    users = db.list_users()
    return [UserPublic(
        user_id=u.user_id,
        username=u.username,
        role=u.role,
        display_name=u.display_name,
        is_active=u.is_active,
        created_at=u.created_at,
        last_login_at=u.last_login_at,
    ).model_dump() for u in users]


@app.post("/api/users", status_code=201)
def create_user(req: CreateUserRequest, current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD))):
    """Create a new user. TECH_LEAD only."""
    import uuid  # noqa: PLC0415
    from datetime import datetime, timezone  # noqa: PLC0415
    from app.backend.auth import hash_password  # noqa: PLC0415
    import sqlite3  # noqa: PLC0415

    user_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    try:
        db.create_user(
            user_id=user_id,
            username=req.username,
            password_hash=hash_password(req.password),
            role=req.role.value,
            display_name=req.display_name,
            created_at=created_at,
        )
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail=f"Username '{req.username}' already exists")

    return {"user_id": user_id, "username": req.username.lower(), "role": req.role.value}


@app.patch("/api/users/{user_id}")
def update_user(user_id: str, req: UpdateUserRequest, current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD))):
    """Update role / display name / active status. TECH_LEAD only."""
    updated = db.update_user(
        user_id,
        role=req.role.value if req.role is not None else None,
        display_name=req.display_name,
        is_active=req.is_active,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="User not found")
    return {"ok": True}


@app.delete("/api/users/{user_id}")
def deactivate_user(user_id: str, current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD))):
    """Deactivate (soft-delete) a user. TECH_LEAD only."""
    if user_id == current_user.user_id:
        raise HTTPException(status_code=400, detail="Cannot deactivate your own account")
    updated = db.update_user(user_id, is_active=False)
    if not updated:
        raise HTTPException(status_code=404, detail="User not found")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health():
    return {"status": "ok", "version": "1.6.0", "auth_enabled": settings.auth_enabled}


@app.post("/api/projects/folder")
@limiter.limit("10/minute")
def start_analysis_from_folder(
    request: Request,
    body: FolderRequest,
    current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD)),
):
    """Start analysis from a project config YAML file path (async via SSE). TECH_LEAD only."""
    import asyncio
    verify_api_key(request.headers.get("x-api-key", ""))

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
def trigger_analysis(
    request: Request,
    body: TriggerRequest,
    current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD)),
):
    """Trigger analysis with inline config (CI/CD use). TECH_LEAD only."""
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
async def start_analysis_from_zip(
    request: Request,
    current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD)),
):
    """Upload a ZIP file and start analysis. TECH_LEAD only."""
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
def submit_review(
    job_id: str,
    request: ReviewRequest,
    current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD)),
):
    """Submit APPROVE or REJECT decision. TECH_LEAD only."""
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


@app.post("/api/projects/{job_id}/override")
def submit_overrides(
    job_id: str,
    request: OverrideRequest,
    current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD)),
):
    """Apply mapping overrides (confirm/move/individualize). TECH_LEAD only."""
    try:
        job = orchestrator.apply_overrides(
            job_id=job_id,
            overrides=request.overrides,
            reviewer_name=request.reviewer_name,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return [g.model_dump() for g in job.pattern_groups]


@app.patch("/api/projects/{job_id}/mappings/{mapping_name}/assign")
def assign_mapping(
    job_id: str,
    mapping_name: str,
    request: AssignmentRequest,
    current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD)),
):
    """
    Assign a mapping to a developer (by username). TECH_LEAD only.

    Set assignee to empty string to unassign. The assignee username is stored
    on GroupMember.assignee and visible via /api/projects/{id}/groups.
    v1.7 uses this field to populate the Developer Assignment Sheet.
    """
    from datetime import datetime, timezone  # noqa: PLC0415
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    assigned_at = datetime.now(timezone.utc).isoformat()
    found = False
    for group in job.pattern_groups:
        for member in group.members:
            if member.mapping_name == mapping_name:
                member.assignee = request.assignee.strip()
                member.assigned_at = assigned_at if request.assignee.strip() else ""
                found = True
                break
        if found:
            break

    if not found:
        raise HTTPException(status_code=404, detail=f"Mapping not found: {mapping_name}")

    orchestrator._persist(job)
    return {
        "mapping_name": mapping_name,
        "assignee": request.assignee.strip(),
        "assigned_at": assigned_at if request.assignee.strip() else "",
    }


@app.get("/api/projects/{job_id}/assignments")
def get_assignments(
    job_id: str,
    current_user: UserPublic = Depends(get_current_user),
):
    """
    List mapping assignments for a job.

    DEVELOPER role sees only their own assignments.
    All other roles see all assignments.
    """
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    assignments = []
    for group in job.pattern_groups:
        for member in group.members:
            # DEVELOPERs see only their own work
            if current_user.role == UserRole.DEVELOPER and member.assignee != current_user.username:
                continue
            if member.assignee:
                assignments.append({
                    "mapping_name": member.mapping_name,
                    "group_id": group.group_id,
                    "group_name": group.group_name,
                    "assignee": member.assignee,
                    "assigned_at": member.assigned_at,
                    "complexity_band": member.complexity_band.value,
                    "recommended_platform": member.recommended_platform.value,
                    "estimated_effort_hours": member.estimated_effort_hours,
                })

    return {"job_id": job_id, "assignments": assignments, "total": len(assignments)}


@app.post("/api/projects/{job_id}/groups/{group_id}/notes")
def add_group_note(
    job_id: str,
    group_id: str,
    request: GroupNoteRequest,
    current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD)),
):
    """Add a reviewer note to a pattern group. TECH_LEAD only."""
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
def post_reconciliation_results(
    job_id: str,
    result: ReconciliationResult,
    request: Request,
    current_user: UserPublic = Depends(require_role(UserRole.TECH_LEAD)),
):
    """
    Optional POST-back from the conversion tool reporting reconciliation test outcomes.
    Stores the result on the job for visibility in the UI. TECH_LEAD only.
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


# ---------------------------------------------------------------------------
# v1.7 Persona-Aware Reports
#
# Architecture: each report type has a private helper (_executive_pdf_response,
# etc.) that accepts an already-validated job + current_user and returns a
# StreamingResponse.  Both the typed FastAPI endpoint (with its Depends role
# guard) AND the generic router call the same helper.  This means the Depends
# on each typed endpoint remain meaningful and the router never calls a
# function whose declared role guard would be bypassed.
# ---------------------------------------------------------------------------

# Role map used by both the typed endpoints and the router to stay in sync.
_REPORT_ROLE_MAP: dict[str, set["UserRole"]] = {
    "executive": {UserRole.TECH_LEAD, UserRole.MANAGER},
    "developer": {UserRole.TECH_LEAD, UserRole.DEVELOPER},
    "portfolio": {UserRole.TECH_LEAD, UserRole.ANALYST},
    "techlead":  {UserRole.TECH_LEAD},
}

# Reports that require a job_id query parameter.
_REPORT_REQUIRES_JOB_ID = {"executive", "developer", "techlead"}


def _executive_pdf_response(job_id: str, current_user: UserPublic) -> StreamingResponse:
    """Core logic for the executive PDF — called by endpoint and router."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    from app.backend.agents.executive_pdf import generate_executive_pdf  # noqa: PLC0415

    buf = generate_executive_pdf(job)
    filename = f"{job.project_name}_executive_summary.pdf"
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _developer_sheet_response(job_id: str, current_user: UserPublic) -> StreamingResponse:
    """Core logic for the developer assignment sheet — called by endpoint and router."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    from app.backend.agents.assignment_sheet import generate_assignment_sheet  # noqa: PLC0415

    is_lead = current_user.role == UserRole.TECH_LEAD
    buf = generate_assignment_sheet(
        job,
        viewer_username=current_user.username,
        is_tech_lead=is_lead,
    )
    filename = (
        f"{job.project_name}_assignments_all.xlsx"
        if is_lead
        else f"{job.project_name}_assignments_{current_user.username}.xlsx"
    )
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _portfolio_pdf_response(current_user: UserPublic) -> StreamingResponse:
    """Core logic for the portfolio PDF — called by endpoint and router."""
    from app.backend.agents.portfolio_pdf import generate_portfolio_pdf  # noqa: PLC0415
    from datetime import datetime, timezone  # noqa: PLC0415

    jobs = orchestrator.list_jobs()
    buf = generate_portfolio_pdf(jobs)
    now_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
    filename = f"migration_portfolio_{now_tag}.pdf"
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _techlead_pdf_response(job_id: str, current_user: UserPublic) -> StreamingResponse:
    """Core logic for the tech-lead strategy PDF alias."""
    job = orchestrator.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    if job.strategy is None:
        raise HTTPException(
            status_code=400,
            detail=f"Strategy not yet generated. Job status: {job.status}",
        )
    from app.backend.agents.pdf_generator import generate_strategy_pdf  # noqa: PLC0415

    buf = generate_strategy_pdf(job)
    filename = f"{job.project_name}_strategy.pdf"
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/reports/executive")
def get_executive_pdf(
    job_id: str = Query(..., description="Job to report on"),
    current_user: UserPublic = Depends(
        require_role(UserRole.TECH_LEAD, UserRole.MANAGER)
    ),
):
    """Executive Summary PDF — MANAGER and TECH_LEAD only."""
    return _executive_pdf_response(job_id, current_user)


@app.get("/api/reports/developer")
def get_developer_assignment_sheet(
    job_id: str = Query(..., description="Job to report on"),
    current_user: UserPublic = Depends(
        require_role(UserRole.TECH_LEAD, UserRole.DEVELOPER)
    ),
):
    """Developer Assignment Sheet — DEVELOPER (own rows) and TECH_LEAD (all rows)."""
    return _developer_sheet_response(job_id, current_user)


@app.get("/api/reports/portfolio")
def get_portfolio_pdf(
    current_user: UserPublic = Depends(
        require_role(UserRole.TECH_LEAD, UserRole.ANALYST)
    ),
):
    """Portfolio PDF — ANALYST and TECH_LEAD only."""
    return _portfolio_pdf_response(current_user)


@app.get("/api/reports/{report_type}")
def report_router(
    report_type: str,
    job_id: str | None = Query(default=None),
    current_user: UserPublic = Depends(get_current_user),
):
    """
    Generic report router — maps report_type to concrete report helpers.

    Types recognised:
      executive   → Executive Summary PDF  (MANAGER, TECH_LEAD)
      developer   → Developer Assignment Sheet  (DEVELOPER, TECH_LEAD)
      portfolio   → Portfolio PDF  (ANALYST, TECH_LEAD)
      techlead    → Strategy PDF alias  (TECH_LEAD)

    Unknown types return 400. Wrong role returns 403.
    job_id is required for: executive, developer, techlead.
    """
    if report_type not in _REPORT_ROLE_MAP:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown report type '{report_type}'. "
                   f"Valid types: {sorted(_REPORT_ROLE_MAP)}",
        )

    allowed = _REPORT_ROLE_MAP[report_type]
    if current_user.role not in allowed:
        raise HTTPException(
            status_code=403,
            detail=f"Role {current_user.role.value} cannot access '{report_type}' reports.",
        )

    # Validate job_id presence before delegating
    if report_type in _REPORT_REQUIRES_JOB_ID and job_id is None:
        raise HTTPException(
            status_code=400,
            detail=f"job_id is required for '{report_type}' reports.",
        )

    # Delegate to typed helpers (Depends not re-invoked — role already checked above)
    if report_type == "executive":
        return _executive_pdf_response(job_id, current_user)
    if report_type == "developer":
        return _developer_sheet_response(job_id, current_user)
    if report_type == "portfolio":
        return _portfolio_pdf_response(current_user)
    if report_type == "techlead":
        return _techlead_pdf_response(job_id, current_user)
