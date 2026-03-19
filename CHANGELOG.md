# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

## [Unreleased]

### Added
- PRD.md — full product requirements document with pipeline architecture, API surface,
  data model, success metrics, security architecture, and version roadmap (v0.1.0–v1.0.0)
- DESIGN.md — complete design document covering all 5 phases, pattern grouping,
  variation tiers, structural classification, strategy document format, human gate,
  project config, and UI design
- SECURITY.md — security policy covering input validation, infrastructure, generated
  output, and API security headers
- USER_GUIDE.md — complete user guide covering setup, project config reference,
  analysis phases, UI views, operating modes, API reference, troubleshooting, glossary
- Sample project config (`firstbank_migration.project.yaml`) for the 50-mapping
  FirstBank test project
- UI wireframes: dashboard (01), pattern groups (02), dependency graph (03)
- Project baseline: LICENSE (CC BY-NC 4.0), .gitignore, CHANGELOG.md, .env.example
