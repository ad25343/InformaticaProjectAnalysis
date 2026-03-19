# CLAUDE.md — Project Intelligence File

> This file is read automatically by Claude Code at the start of every session.
> Keep it current. A stale CLAUDE.md is worse than none — it misleads.
> Update it whenever an architecture decision is made or priorities change.

---

## Project

**Name:** InformaticaProjectAnalysis
**Purpose:** Pre-conversion estate analyser for Informatica PowerCenter migrations. Analyses the full mapping estate, groups similar mappings into templates, builds a dependency DAG, and produces an approved wave-ready conversion strategy.
**Companion tool:** InformaticaConversion (`/Users/aravinddoma/ClaudeCowork/InformaticaConversion`) — this tool plans; that tool executes.
**Status:** v1.0.0 complete and production-ready. Roadmap: v1.1–v1.5 planned but not yet built.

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

## What's built (v1.0.0)

- [x] Project config YAML parsing and validation
- [x] Bulk XML parsing — sources, targets, transformations, connectors, parameters
- [x] Spine extraction — canonical transformation sequence per mapping
- [x] Pattern grouping — Tier 1/2/3 with confidence scoring (HIGH/MEDIUM/LOW/UNCLASSIFIED)
- [x] Cross-mapping dependency DAG and topological wave ordering
- [x] SQLite persistence — jobs survive restart, WAL mode, zlib-compressed state
- [x] Parse cache — SHA-256 keyed, incremental re-analysis skips unchanged XMLs
- [x] Diff report — added/removed/changed mappings vs previous job
- [x] Override preservation — CONFIRM/INDIVIDUALIZE decisions survive re-analysis
- [x] Phase 4 human review gate — approve/reject, confirm/move/individualize, group notes
- [x] Audit trail — every review action stamped with reviewer + timestamp
- [x] Strategy JSON output (schema-versioned)
- [x] Excel workbook — 5 sheets via openpyxl
- [x] PDF report — 2 sections via reportlab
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
- [x] Full test suite — 57 tests, GitHub Actions CI, ruff clean

---

## What's NOT built — roadmap only, do not assume these exist

- [ ] **v1.1 — Reconciliation Test Scaffolding** — per-mapping test manifest JSON/XLSX; AI annotation for complex SQL/expressions; `GET /api/projects/{id}/reconciliation.json`
- [ ] **v1.2 — Conversion Progress Tracking** — 6-status lifecycle per mapping (NOT_STARTED→VALIDATED); `PATCH /api/projects/{id}/tracking/{mapping}`; Progress Tracker UI view
- [ ] **v1.3 — Source Change Detection** — cross-reference diff against tracking state; severity matrix; `GET /api/projects/{id}/change-impacts`; webhook `source_change_impact`
- [ ] **v1.4 — Multi-Project Portfolio View** — `programme` grouping, aggregate dashboard, `GET /api/programmes/{name}`
- [ ] **v1.5 — Cross-Project Pattern Library** — passive registry from approved HIGH-confidence groups; Phase 2 fuzzy matching; `GET /api/library`

---

## Current build priorities (next sessions)

1. **v1.1 Reconciliation Test Scaffolding** — highest value for Converter handoff
2. **v1.2 Conversion Progress Tracking** — closes the loop on "what's been done"
3. **v1.3 Source Change Detection** — protects in-flight conversions from upstream changes
4. v1.4 Portfolio View — multi-project visibility
5. v1.5 Pattern Library — institutional memory across projects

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

## Working agreements

- **Permission:** Full access to this project is granted. Work autonomously — read, edit, create, run tests without asking. Flag genuinely irreversible actions (dropping data, force push) but don't gate normal coding operations.
- **Before deleting code:** Always `git commit` or `git tag` first so there is a fallback point. Note the commit/tag SHA.
- **Merging:** Run tests before every merge to main. Don't merge broken tests.
- **Session discipline:** One feature per session. Merge at natural milestones — don't let sessions run until context exhausts.
- **This file:** Update CLAUDE.md when architecture decisions change or priorities shift.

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
