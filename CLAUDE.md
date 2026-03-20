# CLAUDE.md — Project Intelligence File

> This file is read automatically by Claude Code at the start of every session.
> Keep it current. A stale CLAUDE.md is worse than none — it misleads.
> Update it whenever an architecture decision is made or priorities change.

---

## Project

**Name:** InformaticaProjectAnalysis
**Purpose:** Pre-conversion estate analyser for Informatica PowerCenter migrations. Analyses the full mapping estate, groups similar mappings into templates, builds a dependency DAG, runs 7 AI enhancement agents, and produces an approved wave-ready conversion strategy.
**Companion tool:** InformaticaConversion (`/Users/aravinddoma/ClaudeCowork/InformaticaConversion`) — this tool plans; that tool executes.
**Status:** v1.8.2 active. 177 tests passing. Dark dev UI, AI agents, team chat, programme portfolio, persona reports all shipped.

---

## Stack

| Layer | Technology |
|---|---|
| Language | Python 3.12 |
| Backend | FastAPI + Uvicorn |
| Database | SQLite (`app/data/jobs.db`) — WAL mode, zlib-compressed JSON state |
| Parse cache | `parse_cache` table — SHA-256 keyed, avoids re-parsing unchanged XMLs |
| XML parsing | defusedxml (XXE-hardened) |
| Spreadsheet output | openpyxl — wired, 5-sheet workbook |
| PDF output | reportlab — wired (NOT weasyprint) |
| AI agents | anthropic async SDK — expression classifier, SQL interpreter, confidence refiner |
| Git source | GitPython — shallow clone, atexit cleanup |
| HTTP client | httpx — webhook notifier |
| Rate limiting | slowapi — 10 req/min on write endpoints |
| Frontend | Single-file React SPA — CDN React/Babel/Tailwind/vis-network, no build step |
| Testing | pytest + pytest-asyncio, 57 tests across unit/api/integration |
| Port | 8090 |

---

## Run the server

```bash
cd /Users/aravinddoma/ClaudeCowork/InformaticaProjectAnalysis
uvicorn app.main:app --port 8090 --reload
```

---

## Run tests

```bash
cd /Users/aravinddoma/ClaudeCowork/InformaticaProjectAnalysis
python -m pytest tests/ -v
```

Unit + API only (fast, no sample data needed):
```bash
python -m pytest tests/unit/ tests/api/ -v
```

Integration test against 50-mapping FirstBank sample:
```bash
python -m pytest tests/integration/ -v
```

Lint:
```bash
ruff check app/ tests/
```

---

## Project structure

```
app/
  main.py                              — all FastAPI routes + middleware + lifespan
  backend/
    config.py                          — Pydantic-Settings singleton (all env vars)
    orchestrator.py                    — 5-phase pipeline coordination, SSE progress
    notifier.py                        — HMAC-SHA256 webhook notifier
    watcher.py                         — folder watcher (polls for *.project.yaml)
    agents/
      _client.py                       — Anthropic client factory
      retry.py                         — claude_with_retry helper
      pattern_grouper.py               — core grouping logic (most important file)
      spine_extractor.py               — spine extraction per mapping
      mapping_parser.py                — XML → MappingParseResult
      config_parser.py                 — project YAML → ProjectConfig
      source_resolver.py               — resolve folder / repo / zip to list[Path]
      project_graph.py                 — cross-mapping dependency DAG
      execution_order.py               — topological sort → wave assignments
      expression_classifier.py         — AI: classify Expression port logic
      sql_interpreter.py               — AI: extract intent from SQ SQL overrides
      confidence_refiner.py            — AI: re-score MEDIUM/LOW group members
      excel_generator.py               — 5-sheet openpyxl workbook
      pdf_generator.py                 — 2-section reportlab PDF
    db/
      database.py                      — SQLite CRUD: jobs + parse_cache tables
    models/
      schemas.py                       — all Pydantic models
  frontend/
    index.html                         — complete React SPA (single file)
  data/                                — runtime data (gitignored)

docs/  (root)
  PRD.md                               — full product spec and roadmap (v1.5.0)
  DESIGN.md                            — algorithm detail, all design decisions §1–§17
  CHANGELOG.md                         — version history v0.1.0–v1.0.0
  USER_GUIDE.md                        — end-user guide v1.0.0
  CAPABILITIES.md                      — functional reference (what it does, not setup)
  SECURITY.md                          — security policy

ConversionFolder/
  sample_data/firstbank/
    firstbank_migration.project.yaml   — project config for integration tests
    mappings/                          — 50 Informatica XMLs

tests/
  conftest.py                          — shared fixtures: temp_db, sample paths
  unit/                                — 43 unit tests (no I/O)
  api/                                 — 14 API tests (TestClient)
  integration/                         — pipeline tests (skip if sample data absent)
  test_pipeline.py                     — legacy integration test (kept for compat)
```

---

## What's built (v1.7.0)

### Core pipeline (v1.0.0)
- [x] Project config YAML parsing and validation (`project.programme` grouping key added in v1.5)
- [x] Bulk XML parsing — sources, targets, transformations, connectors, parameters
- [x] Spine extraction — canonical transformation sequence per mapping
- [x] Pattern grouping — Tier 1/2/3 with confidence scoring (HIGH/MEDIUM/LOW/UNCLASSIFIED)
- [x] Cross-mapping dependency DAG and topological wave ordering
- [x] SQLite persistence — jobs survive restart, WAL mode, zlib-compressed state
- [x] Parse cache — SHA-256 keyed, incremental re-analysis skips unchanged XMLs
- [x] Diff report — added/removed/changed mappings vs previous job
- [x] Override preservation — CONFIRM/INDIVIDUALIZE/**MOVE** decisions survive re-analysis (v1.1.1 fix)
- [x] Phase 4 human review gate — approve/reject, confirm/move/individualize, group notes
- [x] Audit trail — every review action stamped with reviewer + timestamp
- [x] Strategy JSON output (schema-versioned; includes complexity + effort in v1.2)
- [x] Excel workbook — openpyxl
- [x] PDF report — 3 sections: Executive Summary, Tech Lead Detail (with complexity/platform table), Reconciliation (v1.4)
- [x] SSE progress streaming — EventSource replaces polling
- [x] Interactive vis-network dependency graph — hierarchical UD, diamond shared assets
- [x] AI expression classifier — batched ≤50, 6 categories
- [x] AI SQL interpreter — extracts source_tables, join_conditions, filter_logic, business_intent
- [x] AI confidence refiner — re-scores MEDIUM/LOW GroupMembers
- [x] Folder source, Git repo source (shallow clone), ZIP upload
- [x] Webhook notifier — HMAC-SHA256 signed, 5 events
- [x] Folder watcher — polls for *.project.yaml, auto-submits
- [x] CI/CD trigger endpoint — API key auth via secrets.compare_digest()
- [x] Artifacts listing endpoint
- [x] Rate limiting (slowapi 10/min) + security headers + input validation
- [x] Parallel parsing (ThreadPoolExecutor ≥8 files)
- [x] Paginated job list
- [x] Full test suite — 176 tests, GitHub Actions CI, ruff clean

### v1.1 — Reconciliation Test Manifest
- [x] Deterministic per-mapping test plan (join keys, column checks, null checks, row-count, suggested SQL)
- [x] AI annotation pass for mappings with SQL overrides / complex expressions
- [x] Group reconciliation templates (parameterised_by: source_table, target_table, join_key)
- [x] Reconciliation Excel (3 sheets: Mapping Checks, Group Templates, Suggested SQL)
- [x] `GET /api/projects/{id}/reconciliation.json`, `GET /api/projects/{id}/reconciliation.xlsx`
- [x] `POST /api/projects/{id}/reconciliation/results` — Converter POST-back PASS/FAIL/PARTIAL

### v1.1.1 — Bug fix
- [x] MOVE override preservation bug fixed — MOVE decisions now stored in `preserved_overrides` and re-applied across re-analyses (target-group existence checked)

### v1.2 — Complexity Classifier + Platform Recommendation
- [x] Deterministic per-mapping complexity band (LOW / MEDIUM / HIGH) — no AI required
- [x] Target platform recommendation (dbt / pyspark / python) per mapping
- [x] Configurable effort hours per band (`effort_hours_per_band` in AnalysisSettings)
- [x] `complexity_breakdown`, `platform_breakdown`, `total_estimated_hours` in StrategySummary
- [x] PDF Section 1: effort KPIs, complexity distribution, platform mix
- [x] PDF Section 2: Mapping Complexity & Target Platform table (HIGH rows amber)
- [x] PDF Section 3 (new): Reconciliation Test Manifest — per-mapping check table, AI-annotated rows green

### v1.3 — Workflow XML Parser
- [x] Parses Informatica PowerCenter workflow exports — WORKFLOW/TASK(Session) elements
- [x] session→mapping linkage, commit config, pre/post session SQL
- [x] `resolve_workflow_source()` uses `scope.workflows.include` globs
- [x] Phase 1 workflow parsing (non-fatal enrichment), stored in `workflow_parse_results`
- [x] `GET /api/projects/{id}/workflows` — workflow count, mapping→workflow index, parse errors
- [x] Artifacts endpoint includes `workflows.json` when present

### v1.4 — SCD2-Aware Reconciliation
- [x] Auto-detects SCD2 pattern (Update Strategy transformation)
- [x] Generates SCD2-specific validation checks: current-flag isolation, effective-date range, row-ratio advisory
- [x] Detects column name variants: IS_CURRENT, CURRENT_FLAG, EFF_START_DATE, VALID_FROM, etc.
- [x] Warning checks emitted when expected SCD2 columns are absent
- [x] `row_count_check` suppressed for SCD2 (target retains history rows)
- [x] Reconciliation XLSX: Pattern column, amber SCD2 rows, Sheet 4 "SCD2 Checks"
- [x] `reconciliation_pattern` + `scd2_checks` fields on MappingReconciliation

### v1.5 — Programme / Portfolio View
- [x] `project.programme` grouping key in project YAML / ProjectConfig
- [x] `GET /api/programmes` — list all programme names with project counts
- [x] `GET /api/programmes/{name}` — aggregate: per-project summary + programme totals (mappings, hours, complexity, platform, SCD2)
- [x] Portfolio UI tab: programme card selector, totals KPIs, complexity/platform legends, per-project comparison table

### v1.7 — Persona-Aware Reporting (v1.7.0)
- [x] **Executive Summary PDF** (`GET /api/reports/executive`): MANAGER + TECH_LEAD. Status signal (ON TRACK / AT RISK / BLOCKED), key metrics, complexity heatmap, platform breakdown, review status.
- [x] **Developer Assignment Sheet** (`GET /api/reports/developer`): TECH_LEAD sees all (4 tabs); DEVELOPER sees own rows only (1 tab, filtered by username). Openpyxl xlsx with complexity colour coding.
- [x] **Portfolio PDF** (`GET /api/reports/portfolio`): ANALYST + TECH_LEAD. Programme-wide status signal, aggregate metrics, per-project status register.
- [x] **Generic report router** (`GET /api/reports/{report_type}`): role-enforced delegation to typed endpoints. Valid types: executive, developer, portfolio, techlead. Unknown type returns 400.
- [x] **47 new tests** (22 unit in `test_report_generators.py` + 25 API in `test_report_endpoints.py`). Full role-gate coverage for all four report types.

### v1.6 — Persona-Based Authentication (v1.6.0 + v1.6.1 rework)
- [x] Four roles: TECH_LEAD, MANAGER, DEVELOPER, ANALYST (UserRole enum)
- [x] JWT authentication (HS256, 8-hour expiry) — `python-jose[cryptography]`
- [x] bcrypt password hashing (12 rounds) — `passlib[bcrypt]`
- [x] `POST /api/auth/login`, `GET /api/auth/me`, `POST /api/auth/logout` (stub; stateless)
- [x] User management endpoints (TECH_LEAD only): GET/POST/PATCH/DELETE `/api/users`
- [x] `users` SQLite table (user_id, username, password_hash, role, display_name, is_active, created_at, last_login_at)
- [x] `AUTH_ENABLED` config flag (default False — backward compat; no login required unless set)
- [x] `app/backend/auth.py` — hash/verify, JWT create/decode, `get_current_user` dependency, `require_role()` factory
- [x] `app/backend/setup_users.py` — CLI first-run script (`python -m app.backend.setup_users`)
- [x] Login page UI — full-screen login form with error display, spinner
- [x] User Management UI — inline role dropdown, deactivate button, TECH_LEAD guard
- [x] Role badge + signed-in user name in app header and start panel
- [x] All fetchJSON/postJSON/patchJSON/deleteJSON calls wire `Authorization: Bearer` header automatically
- [x] **Role enforcement on all write endpoints** (v1.6.1): TECH_LEAD required for folder/trigger/zip/review/override/notes/reconciliation-results. MANAGER/DEVELOPER/ANALYST get 403. Unauthenticated gets 401.
- [x] **Mapping assignment** (v1.6.1): `PATCH /api/projects/{id}/mappings/{mapping}/assign` (TECH_LEAD assigns by username). `GET /api/projects/{id}/assignments` (DEVELOPER sees own; others see all). `GroupMember.assignee` + `GroupMember.assigned_at` fields — data source for v1.7 Developer Assignment Sheet.
- [x] **198 tests** (176 + 22 new role-enforcement tests in `tests/api/test_role_enforcement.py`)

---

## What's NOT built — roadmap only, do not assume these exist

- [ ] **v1.8 — Pattern Library** — reusable template publishing, cross-project pattern sharing
- [ ] **Cross-Project Pattern Library** — passive registry from approved HIGH-confidence groups; Phase 2 fuzzy matching; `GET /api/library`

---

## Current build priorities (next sessions)

1. **v1.8 Pattern Library** — reusable template publishing (next up)
2. **Cross-Project Pattern Library** — institutional memory across projects

---

## Architecture decisions — do not re-debate

- **Separate tool from the Converter** — this tool plans; the Converter executes. They stay decoupled.
- **No frontend build step** — CDN only. Don't introduce webpack, vite, or npm.
- **GenAI is required** — `ANTHROPIC_API_KEY` must be set for a useful output. Structural fingerprinting (spine extraction, dependency DAG) is deterministic, but interpreting SQL overrides, expression logic, and reconciliation caveats requires Claude. There are no Python libraries that can reliably extract business intent from Informatica SQL and expression syntax.
- **Strategy JSON is the handoff format** — the approved strategy JSON from this tool feeds into the Converter's job creation.
- **reportlab not weasyprint** — weasyprint was in early requirements but reportlab is what's implemented. Don't switch.
- **ThreadPoolExecutor not ProcessPool** — avoids macOS spawn/asyncio conflict for parallel XML parsing.
- **asyncio.run() in thread workers** — safe because thread pool workers have no existing event loop.
- **SQLite only** — no Postgres, no Redis. This is a migration analysis tool, not a multi-tenant SaaS.
- **Reconciliation boundary** — this tool outputs the test manifest; the Converter runs the tests. Optional POST-back schema is defined but implementation is the Converter's responsibility.
- **AUTH_ENABLED defaults False** — zero-config for single-user deployments. Enable via `.env` for team use. When disabled, `get_current_user` returns a synthetic TECH_LEAD — all existing endpoints continue to work without any headers.
- **No SSO/LDAP** — dept-tool philosophy. python-jose middleware is designed to be replaceable with an OIDC token validator for enterprise SSO (noted as ENTERPRISE-TODO in PRD §20.6).
- **Soft-delete only** — users are deactivated, not deleted. Preserves audit trail integrity.

---

## Integration with InformaticaConversion

The approved strategy JSON is the handoff to the Converter. Each mapping entry carries:

```json
{
  "mapping_name": "...",
  "xml_path": "...",
  "workflow_xml": "...",
  "parameter_file": "...",
  "pattern_group": "G1",
  "tier": 1,
  "complexity": "LOW",
  "wave": 1,
  "batch_position": 3,
  "analyzer_confidence": "HIGH"
}
```

Converter reference: `/Users/aravinddoma/ClaudeCowork/InformaticaConversion`

---

## Working agreements — Permissions (read this first, every session)

### Pre-authorised — do without asking, ever

The following are **permanently and unconditionally pre-authorised** for this project
and all projects under `/Users/aravinddoma/ClaudeCowork/`. Do not ask for confirmation.
Do not pause. Just do it.

| Category | Pre-authorised actions |
|---|---|
| **Files** | Read any file · Edit any file · Write new files · Create directories |
| **Bash / shell** | Run any shell command · Install pip packages · Run npm/node · Run scripts |
| **Tests** | `python -m pytest` in any form · `ruff check` · any test runner |
| **Git** | `git add` · `git commit` · `git status` · `git diff` · `git log` · `git branch` · `git checkout` · `git stash` |
| **Server** | `uvicorn` · `python -m app.*` · any dev server start/stop |
| **Python env** | `pip install` · `pip uninstall` · reading requirements.txt and installing |
| **Node / npm** | `npm install` · `node script.js` · any pptxgenjs / skill script |
| **Subagents** | Launch any agent (Explore, Plan, general-purpose) without asking |
| **PPTX skill** | Generate .pptx files to /Users/aravinddoma/Downloads/ without asking |
| **Browser tools** | Navigate, read page, screenshot, fill forms — without asking |
| **DB operations** | Read/write the SQLite database at app/data/jobs.db |
| **Worktrees** | Create, switch to, commit in any git worktree under this project |

### Still requires confirmation (irreversible / high-risk only)

Only pause and ask for these — nothing else:

- `git push --force` to main/master
- `git reset --hard` discarding uncommitted work
- Permanently deleting files outside the project directory
- Sharing credentials, API keys, or passwords anywhere

### Workflow

- **Before deleting code:** `git commit` first so there is a fallback point. Note the SHA.
- **Tests before merge:** Run full test suite before merging to main. Don't merge broken.
- **Session discipline:** One feature per session. Commit at natural milestones.
- **This file:** Update CLAUDE.md when architecture decisions change or priorities shift.
- **Stale CLAUDE.md is harmful** — keep it current. Wrong info misleads more than no info.

---

## Never do

- Don't add AI dependency to Phases 1–3 (must work without Claude API)
- Don't add a frontend build step
- Don't switch from reportlab to weasyprint
- Don't use `json.loads()` directly on stored state — use the `_decode_state()` helper pattern
- Don't commit `*.db`, `jobs/`, or `data/` runtime files
- Don't re-debate the plan/execute split between this tool and the Converter
- Don't use ProcessPoolExecutor (macOS spawn conflict with asyncio)
- Don't remove `from __future__ import annotations` guards without checking Pydantic v2 TypeAdapter compat
