# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.7.1] -- 2026-03-19

### Fixed (PO-required rework)

- AT RISK signal logic: `or` to `and` in the AT RISK threshold condition. Removed dead
  _STATUS_THRESHOLDS dict. Correct thresholds: ON TRACK (scope >=60% AND HIGH <=20%),
  AT RISK (scope >=40% AND HIGH <=35%), BLOCKED (else).
- Added test_at_risk_signal unit test covering the AT RISK path (no prior coverage).
- Extracted _executive_pdf_response, _developer_sheet_response, _portfolio_pdf_response,
  _techlead_pdf_response helpers in main.py. Both typed FastAPI endpoints and the generic
  router call the same helpers; Depends on typed endpoints remain meaningful.
  _REPORT_ROLE_MAP and _REPORT_REQUIRES_JOB_ID module constants keep roles in sync.
- Router job_id guard: raises 400 when job_id is absent for types requiring it.
  New tests: test_techlead_via_router_missing_job_id_returns_400 and
  test_executive_typed_endpoint_missing_job_id_returns_422.
- Tab count assertions: assert len(sheet_names)==4 and assert 'Assigned' in sheet_names
  added to unit and API tests.

249 tests passing.

## [1.7.0] — 2026-03-19

### Added — Persona-Aware Reporting

- **Executive Summary PDF** ().
  MANAGER and TECH_LEAD access only (403 for DEVELOPER/ANALYST).
  One-page leadership PDF with:
  - **Status signal banner** (ON TRACK / AT RISK / BLOCKED) with one-line rationale based on
    scope-reduction % and HIGH-complexity mapping share.
  - Key metrics table: total mappings, pattern groups, unique mappings, scope reduction %, total
    estimated effort (hours + dev-days), current analysis status.
  - Complexity heatmap (LOW/MEDIUM/HIGH bar chart coloured green/amber/red).
  - Target platform breakdown table.
  - Review status block (reviewer, decision, notes, reviewed-at).
  Renders cleanly even when strategy is not yet generated (shows NO DATA signal).

- **Developer Assignment Sheet** ().
  TECH_LEAD and DEVELOPER access only (403 for MANAGER/ANALYST).
  Openpyxl Excel workbook with role-differentiated content:
  - **TECH_LEAD view**: 4 tabs — All Assignments, Assigned, Unassigned, Summary (counts per developer).
  - **DEVELOPER view**: 1 tab — My Assignments (filtered to rows where ).
  Each row: mapping name, group, complexity band (colour-coded), estimated hours, target platform,
  assignee, assigned-at, confidence, override, risk flags.
  Unassigned cells styled in grey italic. Complexity column colour-coded (green/yellow/red).

- **Portfolio PDF** ().
  ANALYST and TECH_LEAD access only (403 for MANAGER/DEVELOPER).
  Programme-wide view across all analysis jobs:
  - **Portfolio status signal** (ON TRACK / IN PROGRESS / BLOCKED / NO PROJECTS).
  - Aggregate metrics: total projects, projects with strategy, combined mapping count, average scope
    reduction, combined estimated hours.
  - Per-project status register table: name, status (coloured), total mappings, scope reduction,
    effort, reviewer, last updated date.

- **Generic report router** ().
  Validates report type, enforces role check at the router layer (403 with helpful message),
  then delegates to the concrete typed endpoint. Recognised types: , ,
  ,  (alias for existing ).
  Unknown types return 400 with list of valid types.

- **47 new tests** (22 unit + 25 API) covering:
  - : PDF magic bytes, no-strategy render, signal logic (ON TRACK / AT RISK /
    BLOCKED / NO DATA), role access (TECH_LEAD ✓, MANAGER ✓, DEVELOPER ✗, ANALYST ✗), 404 on
    missing job.
  - : XLSX magic bytes, TECH_LEAD 4-tab workbook, DEVELOPER 1-tab workbook,
    DEVELOPER filtered rows verify only own mappings visible, role guards, empty job.
  - : PDF magic bytes, empty list renders, aggregate signal logic, multi-project
    render, role guards.
  - : unknown type → 400, delegation to typed endpoints, wrong-role via router
    → 403, techlead alias missing job_id → 400.

- **App version bumped to 1.7.0**.

## [1.6.1] — 2026-03-19

### Fixed (PO-required rework before v1.7)

- **[HIGH] Role enforcement on core pipeline write endpoints.** `require_role(UserRole.TECH_LEAD)`
  applied to all state-changing endpoints: `POST /api/projects/folder`, `POST /api/projects/trigger`,
  `POST /api/projects/zip`, `POST /api/projects/{id}/review`, `POST /api/projects/{id}/override`,
  `POST /api/projects/{id}/groups/{id}/notes`, `POST /api/projects/{id}/reconciliation/results`.
  A MANAGER or ANALYST with a valid JWT now gets HTTP 403 on all write operations, not just user
  management. Unauthenticated requests get 401.

- **[MEDIUM] `POST /api/auth/logout` stub added.** Returns `{"ok": true, "message": "..."}`.
  JWT is stateless (no server-side blocklist needed for dept-tool tier); the endpoint satisfies
  the PRD §20.6 spec and the frontend's sign-out call. Requires a valid Bearer token (401 if absent).

- **[MEDIUM] DEVELOPER role differentiation — mapping assignment.** Added:
  - `GroupMember.assignee` (str) + `GroupMember.assigned_at` (ISO timestamp) fields.
  - `PATCH /api/projects/{id}/mappings/{mapping_name}/assign` — TECH_LEAD assigns a developer by
    username. Accepts `{"assignee": "jane.smith"}`. Empty string = unassign.
  - `GET /api/projects/{id}/assignments` — lists assigned mappings with complexity/platform/effort
    data. DEVELOPER role sees only mappings assigned to them (filtered by username). All other
    roles see all assignments. This is the data source for v1.7 Developer Assignment Sheet.

### Added

- **22 new role-enforcement tests** in `tests/api/test_role_enforcement.py`:
  - MANAGER/DEVELOPER/ANALYST get 403 on trigger, review, override, notes, assign endpoints
  - Unauthenticated gets 401 on write endpoints
  - All authenticated roles can GET /api/projects (read access open)
  - All authenticated roles can POST /api/auth/logout
  - Unauthenticated logout returns 401

## [1.6.0] — 2026-03-19

### Added
- **Persona-Based Authentication** — lightweight login system with four roles:
  `TECH_LEAD` (full access), `MANAGER` (read-only), `DEVELOPER` (own mappings
  only), `ANALYST` (all GET endpoints + portfolio).
- **JWT authentication** — `POST /api/auth/login` returns a signed JWT
  (HS256, 8-hour expiry). Token stored in `localStorage`, sent as `Authorization:
  Bearer …` header on all API calls. Auto-clears token and reloads on 401.
- **`/api/auth/me`** — returns the currently authenticated user (public fields
  only; password hash never exposed).
- **User management endpoints** (TECH_LEAD only):
  - `GET /api/users` — list all users
  - `POST /api/users` — create a user (bcrypt hashed password, 12 rounds)
  - `PATCH /api/users/{id}` — update role, display name, active status
  - `DELETE /api/users/{id}` — soft-deactivate (cannot deactivate own account)
- **`users` SQLite table** — `user_id`, `username` (unique, stored lower-case),
  `password_hash`, `role`, `display_name`, `is_active`, `created_at`,
  `last_login_at`. Created by `init_db()` via `CREATE TABLE IF NOT EXISTS`.
- **`AUTH_ENABLED` config flag** — defaults to `False` (no login required).
  Set `AUTH_ENABLED=true` in `.env` to enforce login. When disabled, the
  `get_current_user` dependency returns a synthetic TECH_LEAD for backward compat.
- **`app/backend/auth.py`** — `hash_password`, `verify_password`, `create_access_token`,
  `decode_access_token`, `get_current_user` FastAPI dependency, `require_role()` factory.
- **`app/backend/setup_users.py`** — CLI first-run script. Run with:
  `python -m app.backend.setup_users`. Creates the first TECH_LEAD interactively.
  Safe to re-run (offers to add another user if one already exists).
- **Login page UI** — full-screen login form rendered when auth is enabled and
  no valid token is in `localStorage`. Shows username + password fields, error
  display, spinner during submit.
- **User Management UI tab** — available to TECH_LEAD role from header. Shows
  user table with inline role dropdown, active/inactive toggle, deactivation button.
  TECH_LEAD cannot deactivate their own account via the UI.
- **Role badge in header** — authenticated user's display name + colour-coded
  role badge visible in app header and start panel.
- **Sign-out button** — clears JWT from `localStorage` and returns to login page.
- **`patchJSON` / `deleteJSON` helpers** — new API helpers in frontend alongside
  existing `fetchJSON` / `postJSON`, all wiring in the `Authorization` header.
- **32 new tests**: `tests/unit/test_auth.py` (17 tests — bcrypt, JWT,
  user CRUD, role enum) and `tests/api/test_auth_endpoints.py` (15 tests —
  login, /me, CRUD with role enforcement, 409/404 edge cases).
- **New dependencies**: `python-jose[cryptography]>=3.3,<4.0`, `passlib[bcrypt]>=1.7,<2.0`.

### Changed
- `app.version` bumped to `1.6.0`.
- `/api/health` response now includes `auth_enabled` field.
- All `fetchJSON` / `postJSON` calls in frontend include `Authorization: Bearer`
  header when a token is present.
- `StartPanel` renders user identity (display name + role badge) and Sign out /
  Users management shortcut when auth is active.
- `GET /api/users` and write endpoints require `TECH_LEAD` via `require_role()`.

## [1.5.0] — 2026-03-19

### Added
- **Programme / Portfolio grouping** — `project.programme` field added to
  `ProjectConfig.ProjectMeta` (set in project YAML under `project:`). Zero-cost
  schema change; defaults to empty string for backwards compatibility.
- **`GET /api/programmes`** — lists all distinct programme names across jobs,
  with project names and counts per programme.
- **`GET /api/programmes/{name}`** — portfolio aggregate endpoint: per-project
  summary (status, mappings, hours, scope reduction, SCD2 count) plus
  programme totals (total mappings, total hours, complexity breakdown, platform
  breakdown, SCD2 count).
- **Portfolio UI tab** — new "Portfolio" tab in the React SPA showing:
  - Programme selector (card grid)
  - Programme totals (total mappings, estimated hours, SCD2 count, projects)
  - Complexity distribution legend (colour-coded H/M/L)
  - Target platform mix legend
  - Per-project comparison table (status, mappings, hours, scope reduction, SCD2)
- Frontend version badge updated to v1.5.0.

---

## [1.4.0] — 2026-03-19

### Added
- **SCD2-aware reconciliation** — detects the SCD2 pattern (presence of Update
  Strategy transformation) and generates SCD2-specific validation checks:
  - Current-flag isolation check (IS_CURRENT, CURRENT_FLAG, ACTIVE_IND, etc.)
  - Effective-date range integrity check (EFF_START/EFF_END, VALID_FROM/VALID_TO, etc.)
  - Open-ended row count check
  - Row-ratio advisory (target rows ≥ source rows for history retention)
  - Warning checks when expected SCD2 columns are absent
- `MappingReconciliation` now carries `reconciliation_pattern` (STANDARD | SCD2)
  and `scd2_checks: list[str]`.
- `row_count_check` automatically suppressed for SCD2 mappings (target row count
  deliberately exceeds source due to history rows).
- Reconciliation XLSX: `Pattern` column added to Mapping Checks sheet; SCD2 rows
  highlighted amber; new **SCD2 Checks** sheet (Sheet 4) emitted when SCD2
  mappings are present.
- PDF Section 3 (reconciliation): SCD2 pattern visible in Notes column.

### Tests
- 18 new unit tests in `tests/unit/test_scd2_reconciliation.py` covering
  detection, column-name variants, missing-column warnings, STANDARD unchanged,
  row-count suppression, and mixed-pattern manifests.

---

## [1.3.0] — 2026-03-19

### Added
- **Workflow XML parser** — parses Informatica PowerCenter workflow exports
  to extract session→mapping linkage, session config (commit type, interval),
  and pre/post session SQL.  XXE-hardened via defusedxml.
  New module: `app/backend/agents/workflow_parser.py`
- **Workflow source resolver** — `resolve_workflow_source()` in
  `source_resolver.py`; uses `scope.workflows.include` globs from project YAML.
  `_resolve_folder_globs()` shared helper DRYs folder and workflow resolution.
- **Orchestrator integration** — Phase 1 now parses workflow XMLs when
  `scope.workflows.include` is configured; results stored in
  `job.workflow_parse_results` (non-fatal; parse errors logged and skipped).
- **New endpoint** `GET /api/projects/{id}/workflows` — returns
  `workflow_file_count`, `workflow_count`, `mapping_to_workflow` index, and any
  per-file parse errors.
- Artifacts endpoint now lists `workflows.json` when workflow data is present.
- New schemas: `SessionDef`, `WorkflowDef`, `WorkflowParseResult`; new field
  `workflow_parse_results` on `AnalysisJob`.

### Tests
- 23 new unit tests in `tests/unit/test_workflow_parser.py` covering valid
  parsing, multi-session workflows, pre/post SQL, disabled workflows, missing
  attributes, malformed XML, index builder, bulk parsing, and sample data
  integration (all firstbank workflow XMLs).

---

## [1.2.0] — 2026-03-19

### Added
- **Complexity Classifier** — deterministic per-mapping complexity band (LOW /
  MEDIUM / HIGH) and target platform recommendation (dbt / pyspark / python)
  derived from transformation types, source count, SQL override presence, and
  AI expression classifications.  No AI call required — runs in Phase 2.
  New module: `app/backend/agents/complexity_classifier.py`
- **Effort Estimation** — configurable hours per complexity band
  (`effort_hours_per_band` in `AnalysisSettings`; defaults LOW=4, MEDIUM=12,
  HIGH=32h). Per-mapping hours stamped on each `GroupMember`.
- **Strategy Summary enriched** — `complexity_breakdown`, `platform_breakdown`,
  and `total_estimated_hours` added to `StrategySummary` (strategy JSON and PDF).
- **PDF: Mapping Complexity & Target Platform table** — new table in Section 2
  showing per-mapping band and platform, with HIGH rows highlighted amber.
- **PDF: Effort KPIs** — Executive Summary (Section 1) now includes total
  estimated hours, complexity distribution, and platform mix.
- **PDF Section 3: Reconciliation Test Manifest** — per-mapping check table and
  group templates section appended when a reconciliation manifest is present;
  AI-annotated rows highlighted green. Caps at 50 rows with overflow note.
- New schemas: `ComplexityBand` enum, `TargetPlatform` enum; new fields on
  `GroupMember`: `complexity_band`, `recommended_platform`, `complexity_signals`,
  `estimated_effort_hours`. New fields on `AnalysisSettings`:
  `classify_complexity`, `effort_hours_per_band`.

### Tests
- 22 new unit tests in `tests/unit/test_complexity_classifier.py`
  covering LOW/MEDIUM/HIGH classification, platform selection, custom effort
  hours, and bulk classification.

---

## [1.1.1] — 2026-03-19

### Fixed
- **MOVE override preservation** — `apply_overrides` was not storing MOVE
  overrides in `preserved_overrides` (only CONFIRM/INDIVIDUALIZE were stored).
  On re-analysis, tech lead's manual group moves were silently discarded and the
  grouper's original decision reinstated.  Now all three override types are
  persisted and re-applied across re-runs.  MOVE re-application skips overrides
  where the target group no longer exists (with a debug log entry).

---

## [1.1.0] — 2026-03-19

### Added
- **Reconciliation Test Manifest** — deterministic per-mapping test plan derived
  from parse data (source tables, target table, join keys, column checks, null
  checks, suggested SQL). Generated automatically at end of Phase 3.
  New module: `app/backend/agents/reconciliation_builder.py`
- **AI reconciliation annotation** — optional AI pass that enriches entries for
  mappings with SQL overrides or complex expression logic; annotates with caveats
  (e.g. "join cardinality check required"). Gated by `ANTHROPIC_API_KEY`.
  New module: `app/backend/agents/reconciliation_annotator.py`
- **Reconciliation Excel workbook** — 3-sheet workbook (Mapping Checks, Group
  Templates, Suggested SQL) via `GET /api/projects/{id}/reconciliation.xlsx`.
  New module: `app/backend/agents/reconciliation_xlsx.py`
- **Group reconciliation templates** — parameterised test plan per pattern group
  (2+ members); identifies which fields vary across members (source_table,
  target_table, join_key).
- **New endpoints:**
  - `GET /api/projects/{id}/reconciliation.json` — download full manifest
  - `GET /api/projects/{id}/reconciliation.xlsx` — download 3-sheet workbook
  - `POST /api/projects/{id}/reconciliation/results` — optional POST-back from
    conversion tool reporting PASS/FAIL/PARTIAL per mapping
- Artifacts listing (`GET /api/projects/{id}/artifacts`) now includes
  reconciliation.json and reconciliation.xlsx when manifest is available
- `ReconciliationManifest`, `MappingReconciliation`, `GroupReconciliationTemplate`,
  `GroupReconciliationMember`, `SuggestedSQL`, `ReconciliationResult` models
- `generate_reconciliation_manifest: bool = True` and
  `reconciliation_key_hint: str` added to `AnalysisSettings`
- `reconciliation_manifest` and `reconciliation_results` fields on `AnalysisJob`
- 24 new unit tests covering key inference, null checks, SQL generation,
  manifest build, group templates, and Excel workbook structure

### Changed
- Phase 3 progress range adjusted: strategy at 88%, reconciliation at 92%,
  AI annotation at 95%, status set to AWAITING_REVIEW after all Phase 3 work

---

## [0.2.0] — 2026-03-18

### Added
- **SQLite persistence** — jobs now survive server restarts. State stored as
  zlib-compressed JSON in `app/data/jobs.db` with WAL mode for concurrent reads.
  New module: `app/backend/db/database.py`
- **Phase 4 — Human review gate** — tech leads can approve/reject strategies,
  confirm/move/individualize mapping assignments, and add notes per group.
  New endpoints: `POST /api/projects/{id}/review`, `POST /api/projects/{id}/override`,
  `POST /api/projects/{id}/groups/{gid}/notes`. Full audit trail per job.
- **Excel workbook output** — 5-sheet strategy workbook (Pattern Groups, Dependency
  Graph, Shared Assets, Per-Mapping Assignments, Risk Flags) via
  `GET /api/projects/{id}/strategy.xlsx`. New module: `app/backend/agents/excel_generator.py`
- Review request/response models: `ReviewRequest`, `OverrideRequest`, `GroupNoteRequest`
- `audit_trail` field on `AnalysisJob` for tracking all review actions
- `notes` field on `PatternGroup` for reviewer annotations
- Excel download button in Dashboard header
- Override controls (Confirm / Move / Individualize) in Pattern Groups view
- Group notes section with reviewer attribution in Pattern Groups view
- ReviewGate component wired to real API with reviewer name prompt

### Changed
- Orchestrator refactored from in-memory dict to SQLite-backed persistence
- `list_jobs()` now returns lightweight dicts (no state decompression) for speed
- Version bumped to 0.2.0 in health endpoint and frontend header
- Integration test updated to work with DB-backed orchestrator

### Dependencies
- Added `openpyxl>=3.1,<4.0` to requirements.txt

## [1.0.0] — 2026-03-19

### Added
- **Full test suite** — 57 tests across unit (43), API (14), and integration (skipped
  when sample data absent). New modules:
  `tests/conftest.py` (shared fixtures: `temp_db`, `sample_xml_path`, `sample_yaml_path`),
  `tests/unit/test_config_parser.py`,
  `tests/unit/test_mapping_parser.py`,
  `tests/unit/test_spine_extractor.py`,
  `tests/unit/test_pattern_grouper.py`,
  `tests/unit/test_excel_generator.py`,
  `tests/unit/test_pdf_generator.py`,
  `tests/unit/test_database.py`,
  `tests/unit/test_notifier.py`,
  `tests/integration/test_pipeline.py`,
  `tests/api/test_endpoints.py`
- **GitHub Actions CI** (`.github/workflows/ci.yml`) — ubuntu-latest, Python 3.11,
  pip cache, ruff lint, unit + API tests required, integration tests continue-on-error
- **`pytest.ini`** — `asyncio_mode = auto`, `filterwarnings = ignore::DeprecationWarning`
- **Rate limiting** — `slowapi` 10/minute on all write endpoints
- **Security headers middleware** — `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, HSTS when `HTTPS_MODE=true`
- **Input validation** — reject `../` in `config_path` and `source_location` parameters
- **Parallel parsing** — `ThreadPoolExecutor(max_workers=4)` for projects with ≥8 files
- **Paginated job list** — `GET /api/projects?limit=N&offset=M` query params
- **CAPABILITIES.md** — functional reference document (what the tool analyzes, all
  source types, 3-phase pipeline detail, all output types, review workflow, webhooks,
  metric definitions)

### Changed
- CORS origins now read from `CORS_ORIGINS` env var (space-separated list); defaults to `*`
- Removed `from __future__ import annotations` from `app/main.py` (incompatible with
  Pydantic v2 TypeAdapter + FastAPI route annotation resolution)

### Dependencies
- Added `slowapi>=0.1.9,<1.0` to requirements.txt
- Added `pytest>=8.0,<9.0`, `pytest-asyncio>=0.23,<1.0`, `ruff>=0.4,<1.0`

---

## [0.5.0] — 2026-03-19

### Added
- **Git repository source** — `source.type: repo` clones a Git URL (shallow, depth=1)
  via GitPython into a temp dir, applies scope globs, then cleans up. Optional `branch`
  and `path` fields.
- **ZIP upload source** — `POST /api/projects/zip` accepts `multipart/form-data` with
  a ZIP file + project config fields. Path traversal validation; size limit from
  `MAX_UPLOAD_SIZE_MB`.
- **CI/CD trigger endpoint** — `POST /api/projects/trigger` accepts inline JSON config
  (`project_name`, `source_type`, `source_location`, `source_branch`, `include`/`exclude`
  globs, `previous_job_id`). Requires `X-API-Key` header when `API_KEY` env var is set.
- **API key auth** — `verify_api_key` FastAPI dependency uses `secrets.compare_digest()`
  on all write endpoints.
- **Artifacts listing** — `GET /api/projects/{id}/artifacts` lists available download
  formats (JSON, XLSX, PDF) based on job state.

### Dependencies
- Added `gitpython>=3.1,<4.0` to requirements.txt

---

## [0.4.0] — 2026-03-19

### Added
- **Parse cache** — `parse_cache` table in SQLite (`file_hash`, `mapping_name`,
  `result_json`, `created_at`). SHA-256 keyed. Only new or changed XMLs are re-parsed
  on incremental runs.
- **Diff report** — `job.diff_report` compares against the previous job for the same
  project name. `GET /api/projects/{id}/diff` returns added/removed/changed mappings.
- **Override preservation** — `job.preserved_overrides` accumulates CONFIRM/INDIVIDUALIZE
  decisions across runs. Re-applied automatically after Phase 2 on incremental re-analysis
  unless the underlying XML changed.
- **Webhook notifier** — `app/backend/notifier.py`. HMAC-SHA256 signed POSTs via
  `httpx.AsyncClient`. Events: `analysis_started`, `analysis_complete`, `analysis_failed`,
  `review_approved`, `review_rejected`. Noop when `WEBHOOK_URL` is unset.
- **Folder watcher** — `app/backend/watcher.py`. Polls a directory for `*.project.yaml`.
  On detection: creates job and submits to thread pool. Files move to `processed/` or
  `failed/` (with `.error` sidecar). Enabled via `WATCHER_ENABLED=true`.
- `list_jobs()` now accepts `limit` and `offset` for pagination.
- `FolderRequest.previous_job_id` — carry forward `preserved_overrides` across incremental runs.

### Changed
- Server lifespan migrated from `@app.on_event("startup")` to `@asynccontextmanager`
  lifespan pattern (FastAPI 0.103+)

### Dependencies
- Added `httpx>=0.27,<1.0` to requirements.txt

---

## [0.3.0] — 2026-03-19

### Added
- **AI expression classifier** — `app/backend/agents/expression_classifier.py`.
  Classifies non-trivial Expression transformation ports (>20 chars or function calls)
  into: `SIMPLE_CALC`, `LOOKUP_CHAIN`, `CUSTOM_FUNCTION`, `SQL_OVERRIDE`,
  `REGEX_TRANSFORM`, `UNKNOWN`. Batched ≤50 per Claude call.
- **AI SQL interpreter** — `app/backend/agents/sql_interpreter.py`.
  Extracts structured intent from Source Qualifier SQL overrides: `source_tables`,
  `join_conditions`, `filter_logic`, `business_intent`. Results stored on
  `MappingParseResult.sql_interpretations`.
- **AI confidence refiner** — `app/backend/agents/confidence_refiner.py`.
  Re-scores MEDIUM/LOW group members using Claude: "does this mapping fit this group?"
  → updated confidence level + reason.
- **Interactive dependency graph** — vis-network v9.1.9 CDN replacing static stage-lane
  layout. Hierarchical UD layout, nodes colored by execution stage, shared assets as
  diamond nodes. Click node → upstream/downstream/shared asset detail panel.
- **SSE progress bar** — `EventSource` in frontend replaces status polling. `ProgressScreen`
  component with phase labels and Tailwind width-transition progress bar.
- `MappingParseResult.expression_classifications` and `.sql_interpretations` fields.
- `AnalysisSettings.interpret_sql`, `.ai_refine_confidence` settings.
- `AnalysisJob.preserved_overrides`, `.diff_report` fields.
- **PDF download button** in Dashboard header alongside JSON/Excel buttons.

### Changed
- Orchestrator wires AI agents as optional post-processing steps:
  Phase 1.1: SQL interpretation (if `interpret_sql` enabled)
  Phase 2: expression classification; confidence refinement (if `ai_refine_confidence` enabled)
- `asyncio.run()` used safely inside thread pool worker (no existing event loop in thread)

---

## [0.2.0] — 2026-03-18

### Added
- **SQLite persistence** — jobs now survive server restarts. State stored as
  zlib-compressed JSON in `app/data/jobs.db` with WAL mode for concurrent reads.
  New module: `app/backend/db/database.py`
- **Phase 4 — Human review gate** — tech leads can approve/reject strategies,
  confirm/move/individualize mapping assignments, and add notes per group.
  New endpoints: `POST /api/projects/{id}/review`, `POST /api/projects/{id}/override`,
  `POST /api/projects/{id}/groups/{gid}/notes`. Full audit trail per job.
- **Excel workbook output** — 5-sheet strategy workbook (Pattern Groups, Dependency
  Graph, Shared Assets, Per-Mapping Assignments, Risk Flags) via
  `GET /api/projects/{id}/strategy.xlsx`. New module: `app/backend/agents/excel_generator.py`
- Review request/response models: `ReviewRequest`, `OverrideRequest`, `GroupNoteRequest`
- `audit_trail` field on `AnalysisJob` for tracking all review actions
- `notes` field on `PatternGroup` for reviewer annotations
- Excel download button in Dashboard header
- Override controls (Confirm / Move / Individualize) in Pattern Groups view
- Group notes section with reviewer attribution in Pattern Groups view
- ReviewGate component wired to real API with reviewer name prompt

### Changed
- Orchestrator refactored from in-memory dict to SQLite-backed persistence
- `list_jobs()` now returns lightweight dicts (no state decompression) for speed
- Version bumped to 0.2.0 in health endpoint and frontend header
- Integration test updated to work with DB-backed orchestrator

### Dependencies
- Added `openpyxl>=3.1,<4.0` to requirements.txt

---

## [1.8.2] — 2026-03-20

### Added
- **Programme metrics bar** on the landing page — five live KPIs drawn from
  `GET /api/stats`: total projects, total mappings, average scope reduction %
  (the headline ROI number), awaiting-review count (with pulse indicator),
  and approved strategy count.
- **ZIP drag-and-drop upload** on the landing page (Path A) — drop a `.zip` of
  Informatica XML files; the tool auto-configures and starts analysis with no
  YAML needed. Calls existing `POST /api/projects/zip`.
- **Job cards** replace the plain job list — status badge (colour-coded),
  time-ago label, and a primary CTA. Awaiting-review jobs float to the top
  with an amber "Review now →" button.
- **Empty-state guide** on the landing page — shown when no analyses exist;
  3-step quick start (Create YAML → Run analysis → Review & export).
  Disappears once the first job completes.
- **YAML example with Copy button** — collapsible inline on the landing page;
  one click copies a ready-to-use project config to clipboard.
- **Pattern Groups search box** — live text filter on the left sidebar;
  filters by `ai_name` or `group_name` as you type.
- **Confidence filter pills** — ALL / HIGH / MEDIUM / LOW filter buttons in
  the Pattern Groups sidebar; shows match count (`12 of 40`).
- **"Why this confidence?" section** in group detail — data-driven bullet
  reasons (member count, mixed variation tiers, risk flag count, LOW-confidence
  members within group); no AI call, derived from existing member data.
- **T-shirt sizing** replaces raw effort hours in the Dashboard groups table —
  S / M / L / XL badges with hover tooltip showing dev-day ranges. Sums
  `calibrated_effort_hours` (falling back to `estimated_effort_hours`) per group.
- **Re-open approved strategy** — "Re-open for amendment" button on the Review
  Gate. Reverts status to `AWAITING_REVIEW`; original approval event preserved
  in the audit trail. Tech Lead provides name and reason.
- **`GET /api/stats`** — programme-level aggregate: total projects, total
  mappings, total pattern groups, avg scope reduction %, awaiting-review count,
  approved count. Powers the landing page metrics bar.
- **`POST /api/projects/{id}/reopen`** — re-opens an APPROVED job to
  `AWAITING_REVIEW`. Appends a `review:reopened` audit event with reviewer name
  and reason. Only APPROVED jobs can be re-opened.
- **`ReopenRequest`** schema added to `models/schemas.py`.
- **`Orchestrator.reopen_job()`** method with full audit trail append.

### Changed
- Landing page completely rebuilt: two-column layout (start analysis / recent
  jobs), ZIP as the primary entry point, YAML path as advanced option.
- Version badge updated to `v1.8.2` in frontend header.

---

## [1.8.1] — 2026-03-20

### Fixed
- Chat history fetch used wrong URL (`/chat` instead of `/chat/history`).
- Chat clear used `POST /chat/clear` instead of `DELETE /chat`.
- Chat response read `resp.reply || resp.message` instead of `resp.content`
  (the actual field returned by `ChatResponse`).

### Added
- **AI data now visible in UI:**
  - Pattern group sidebar and Dashboard table use `ai_name` (human label from
    Group Namer agent) instead of raw `group_name`; machine ID shown as subtitle.
  - `ai_description` from Group Namer displayed in group detail header.
  - **AI Flags column** in member table — `ai_risk_flags` rendered as red mono
    tags (up to 2 shown, overflow count for more).
  - **Dup badge** — purple `dup` badge on mapping name when `likely_duplicate_of`
    is set; tooltip shows the duplicate target.
  - **AI Reviewer Brief panel** on Dashboard — collapsible, lazy-loaded from
    `GET /api/projects/{id}/reviewer-brief`.
  - **Anomaly Report panel** on Dashboard — collapsible, lazy-loaded from
    `GET /api/projects/{id}/anomalies`; cards show severity badge, description,
    and recommendation.
- **Help / Instructions tab** — new `? Help` tab with:
  - User Workflow flowchart (CSS/React, no lib) showing path from YAML creation
    through Approve/Reject decision.
  - Analysis Pipeline flowchart — 4 labelled phases (Parse, Group, AI
    Enhancement with 7 agent nodes, Strategy + Gate).
  - 7 reference sections: Getting Started, YAML config, Tab Guide, Override
    Controls, AI Features, Exports, Environment Variables.

---

## [1.8.0] — 2026-03-20

### Added
- **7 AI Enhancement agents** wired into orchestrator Phase 3 (all non-fatal,
  all guarded by `ANTHROPIC_API_KEY` and individual feature flags):
  - `risk_analyst` — per-mapping `ai_risk_flags` list (HARDCODED_DATE,
    COMPLEX_SQL, MISSING_ERROR_HANDLER, etc.)
  - `duplicate_detector` — sets `likely_duplicate_of` on mappings with
    near-identical logic
  - `group_namer` — assigns `ai_name` and `ai_description` to pattern groups
  - `effort_calibrator` — refines `calibrated_effort_hours` per mapping
  - `anomaly_detector` — populates `job.anomaly_report` (statistical outliers)
  - `reviewer_brief` — generates `job.reviewer_brief` (Tech Lead pre-approval
    markdown checklist)
  - `strategy_narrator` — generates `job.strategy_narrative` (executive summary)
- **Team Chat** (`POST/GET/DELETE /api/projects/{id}/chat`) — multi-turn AI
  assistant with full project strategy injected as system prompt. 20-turn
  history window. Role-aware via `X-Username` / `X-Role` headers.
  `GET /api/projects/{id}/chat/history` — paginated history (default 50 msgs).
  `DELETE /api/projects/{id}/chat` — clears all messages for a job.
- **`GET /api/projects/{id}/anomalies`** — returns the anomaly report.
- **`GET /api/projects/{id}/reviewer-brief`** — returns the reviewer brief.
- **Dark "dev" theme** throughout the React SPA — slate-900/sky-400 palette,
  JetBrains Mono, dot-grid background, card glow hover effect, gradient
  progress bar (`from-sky-500 to-indigo-500`), cyberpunk STAGE_COLORS.
- **Strategy narrative in PDF** — new "Strategic Overview" subsection.
- **Anomaly table in PDF** (Tech Lead Detail section, top 10).
- **Reviewer Brief appendix in PDF** — new page after Section 3 when present.
- **18 new unit tests** in `tests/unit/test_ai_agents_v18.py` covering all 7
  agents and team chat (177 total, all passing).
- **10 new API tests** in `tests/api/test_chat_endpoints.py`.

### Changed
- `job.reviewer_brief`, `job.strategy_narrative`, `job.anomaly_report` added
  to `_STATE_FIELDS` for DB persistence round-trips.
- `submit_review()` now coerces `str` decision to `ReviewDecision` enum
  (makes API more forgiving for string callers).
- Version bumped to `1.8.0`.

---

## [Unreleased]
