# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
