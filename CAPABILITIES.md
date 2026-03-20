# InformaticaProjectAnalysis — Capability Reference

What the tool does, input by input and output by output.

---

## What It Analyzes

Informatica PowerCenter mapping XML exports. Each `*.xml` file contains one
mapping: sources, targets, transformations (Source Qualifier, Expression,
Lookup, Aggregator, Joiner, Update Strategy, Router, etc.), connector wires,
and parameter definitions.

The tool reads these files as-is — no Informatica installation, no repository
connection, no database required.

---

## How You Feed It Data

### 1. Local folder
Point to a `*.project.yaml` that describes which folder to scan and which globs
to include/exclude. The API receives the config path:

```
POST /api/projects/folder  { "config_path": "/path/to/project.yaml" }
```

### 2. Git repository
Set `source.type: repo` and `source.location: <url>` in the YAML. The tool
shallow-clones (`depth=1`) the repo into a temp directory, runs the same
include/exclude globs, then cleans up. Branch is configurable.

### 3. ZIP upload
Upload a ZIP of mapping XMLs directly — no YAML needed:

```
POST /api/projects/zip   multipart/form-data  field: file
```

Path traversal is checked; extracted files are size-limited.

### 4. CI/CD trigger (inline, no YAML file)
Pass all config inline as JSON. API-key gated:

```
POST /api/projects/trigger
{
  "project_name": "MyProject",
  "source_type": "folder",
  "source_location": "/ci/workspace/mappings",
  "include_globs": ["**/*.xml"],
  "previous_job_id": "job-abc"   // optional: re-apply prior overrides
}
```

### 5. Folder watcher (daemon mode)
Drop a `*.project.yaml` into the watch directory. The watcher picks it up,
submits a job, and moves the file to `processed/` (success) or `failed/`
(error, with a `.error` sidecar).

---

## What the Pipeline Does

Analysis runs in three phases. Progress is streamed via SSE.

### Phase 1 — Parse

**File resolution**
Scans the source location with include/exclude globs. Returns a sorted list of
absolute paths.

**Parse caching**
Each file is SHA-256 hashed before parsing. If the hash exists in the
`parse_cache` table, the cached `MappingParseResult` is used — the XML is not
re-read. New or changed files are parsed and the result cached.

**XML parsing** (defusedxml, XXE-hardened)
Extracts from each mapping:
- Mapping name, file hash
- Source definitions (table name, fields, database type)
- Target definitions (table name, fields)
- Transformations: name, type, all ports with expressions, all table attributes
- Connector wires: `from_instance → to_instance`, port-level
- Parameter definitions and default values

**Parallel parsing**
For 8+ files, parsing is distributed across a `ThreadPoolExecutor`. Each worker
returns a `MappingParseResult`; results are collected in order.

**SQL interpretation** (optional, requires `ANTHROPIC_API_KEY`)
Source Qualifier transformations that contain non-empty SQL are sent to Claude.
Claude returns structured metadata per qualifier:
- `source_tables`: tables referenced
- `join_conditions`: join predicates
- `filter_logic`: WHERE clause intent
- `business_intent`: plain-language description

**Diff report**
If a prior job exists for the same project name, Phase 1 compares parse results
(mapping count, file hashes changed/added/removed) and stores a diff summary.

### Phase 2 — Group

**Spine extraction**
For each mapping, the connector graph is traversed from source to target. The
ordered sequence of transformation types (not instance names) is collapsed into
a canonical signature:

```
SQ → EXP → LKP → AGG → TGT
```

Consecutive same-type steps are collapsed. The signature is the grouping key.

**Pattern grouping**
Mappings with identical spine signatures are candidates for one group. Groups
with fewer members than `min_group_size` (default: 2) become unique mappings.

**Variation classification**
Within a group, each member is compared to the reference (first member) by:
- Port count and names across transformations
- Expression text on output ports
- Table attribute values (SQL overrides, connection strings, etc.)

This yields a variation tier per member:
- **Tier 1** — parameter-only differences (table names, schema, env)
- **Tier 2** — minor structural differences (extra filter port, extra lookup)
- **Tier 3** — fundamental divergence → does not group, becomes unique

**Confidence scoring**
Each member and group gets a confidence level (HIGH / MEDIUM / LOW) based on:
- Variation tier
- Expression complexity (literal vs. function-heavy)
- Presence of hard-coded values or SQL overrides

**Expression classification** (optional, requires API key)
Port-level expressions are sent to Claude in batches of 50. Claude classifies
each as one of:
`SIMPLE_CALC | LOOKUP_CHAIN | CUSTOM_FUNCTION | SQL_OVERRIDE | REGEX_TRANSFORM | UNKNOWN`

**Confidence refinement** (optional, requires API key, adds latency)
Claude re-scores MEDIUM and LOW group members by reading the actual expression
text and variation notes, overriding the heuristic confidence score.

**Override preservation**
If the job was triggered with a `previous_job_id`, any CONFIRM or INDIVIDUALIZE
decisions from that prior job are re-applied after grouping, so reviewer
decisions survive re-runs on updated source data.

### Phase 3 — Strategy

**Dependency DAG**
Shared lookup and reference tables are detected across all mappings. A directed
graph is built: mapping A → mapping B when B's source table equals A's target
table. The graph is topologically sorted to produce execution stages — sets of
mappings that can run in parallel.

**Shared asset detection**
Tables referenced by more than one mapping are flagged as shared assets with a
list of referencing mappings.

**Strategy document assembly**
The final `StrategyJSON` contains:
- Summary: total mappings, pattern groups, template candidates, unique mappings,
  scope reduction %, shared asset count
- Pattern groups with members, variation tiers, externalized params, confidence
- Unique mappings with uniqueness reason and risk flags
- Shared assets
- Dependency edges
- Execution order (list of parallel stages)
- Review status

**Scope reduction**
The headline metric: instead of converting N mappings individually, you convert
G group templates + U unique mappings. Reduction = `(N - G - U) / N * 100`.
On the FirstBank 50-mapping sample: 3 templates + 12 unique → 94% reduction.

---

## What You Get Out

### Strategy JSON
Full machine-readable output. Returned directly if ≤1 MB; streamed as chunked
JSON if larger.

```
GET /api/projects/{id}/strategy.json
```

### Excel Workbook (6 sheets)
```
GET /api/projects/{id}/strategy.xlsx
```
- **Pattern Groups** — group name, spine, member count, confidence, template hint
- **Per-Mapping Assignments** — every mapping → group or unique, tier, confidence, override status
- **Dependency Graph** — from/to mapping pairs with via-table
- **Shared Assets** — table name, referenced-by list
- **Risk Flags** — per-mapping flags (hard-coded values, SQL overrides, complex expressions)
- **Execution Order** — stage number, mappings in that stage

### PDF Report (2 sections)
```
GET /api/projects/{id}/strategy.pdf
```
- **Executive Summary** — KPI table (total / groups / unique / reduction %), scope
  reduction narrative, review status
- **Tech Lead Detail** — pattern groups table, unique mappings list, execution order,
  shared assets list

### Dependency Graph JSON
```
GET /api/projects/{id}/graph
```
Nodes (mappings), edges (dependencies with via-table), shared assets with
referenced-by lists.

### SSE Progress Stream
```
GET /api/projects/{id}/progress
```
Server-sent events with `{ phase, step, message, pct }`. The UI subscribes and
drives the progress bar. Closes when the pipeline finishes or fails.

### Diff Report
```
GET /api/projects/{id}/diff
```
Compared to the most recent prior job for the same project:
mappings added, removed, changed (hash changed), unchanged.

### Artifacts List
```
GET /api/projects/{id}/artifacts
```
Lists which output files exist on disk for a completed job.

---

## Review and Override

### Approve / Reject
```
POST /api/projects/{id}/review
{ "decision": "APPROVED" | "REJECTED", "reviewer_name": "...", "notes": "..." }
```
- APPROVED: job is marked approved; strategy is locked.
- REJECTED: job is marked rejected; notes are stored for the next run.

### Per-Mapping Overrides
```
POST /api/projects/{id}/override
{
  "overrides": [
    { "mapping_name": "m_dim_x", "action": "confirm",       "from_group": "g1" },
    { "mapping_name": "m_dim_y", "action": "individualize",  "from_group": "g1" },
    { "mapping_name": "m_dim_z", "action": "move",           "from_group": "g1", "to_group": "g2" }
  ],
  "reviewer_name": "Alice"
}
```
Returns the updated pattern groups. CONFIRM and INDIVIDUALIZE decisions are
stored in `preserved_overrides` and re-applied on future re-runs.

### Group Notes
```
POST /api/projects/{id}/groups/{group_id}/notes
{ "note": "Watch for fiscal-year split logic", "reviewer_name": "Bob" }
```
Notes are stored with reviewer attribution and timestamp on the PatternGroup.

---

## Job History and Pagination

```
GET /api/projects              → list of all jobs (most recent first)
GET /api/projects?limit=20&offset=40   → paginated
GET /api/projects/{id}         → single job summary
GET /api/audit                 → full audit trail across all jobs

GET /api/stats                 → programme-level aggregate metrics:
                                 total_projects, total_mappings,
                                 avg_scope_reduction, awaiting_review,
                                 approved, total_pattern_groups
                                 (powers the landing page metrics bar)

GET /api/projects/{id}/anomalies      → AI-detected anomaly report (list of dicts)
GET /api/projects/{id}/reviewer-brief → AI-generated Tech Lead checklist (markdown str)

POST /api/projects/{id}/chat          → send a message to the project AI assistant
                                        body: { message, sender }
                                        returns: { message_id, content, created_at }
GET  /api/projects/{id}/chat/history  → paginated chat history (oldest-first)
                                        query: limit (1–200, default 50)
DELETE /api/projects/{id}/chat        → clear all chat messages for a job

POST /api/projects/{id}/reopen        → re-open an APPROVED job to AWAITING_REVIEW
                                        body: { reviewer_name, reason }
                                        appends audit event; only APPROVED jobs
```

---

## Webhook Notifications

When `WEBHOOK_URL` is set, the tool POSTs a signed JSON payload on:
- `analysis_complete` — Phase 3 done, strategy ready
- `review_approved` — tech lead approved
- `review_rejected` — tech lead rejected

Each request carries `X-Signature-SHA256: <hmac-sha256>` so the receiver can
verify authenticity using `WEBHOOK_SECRET`.

---

## What the Numbers Mean

| Metric | Meaning |
|---|---|
| **Scope reduction %** | `(total - groups - uniques) / total × 100`. How many fewer conversion outputs you produce vs. one-to-one. |
| **Template candidates** | Mappings that fall inside pattern groups — they get covered by a parameterized template, not individual conversion. |
| **Pattern groups** | Distinct spine signatures with ≥2 members. One template per group. |
| **Unique mappings** | Mappings that don't fit any group. Each needs individual conversion. |
| **Variation Tier 1** | Members differ only in table names / schema / env strings → externalize as config, same template logic. |
| **Variation Tier 2** | Minor structural differences (extra port, extra lookup) → template with optional blocks or slight branching. |
| **Confidence HIGH** | Grouping is reliable; Tier 1 variation; no hard-coded surprises. Safe to proceed with template approach. |
| **Confidence MEDIUM** | Some expression complexity or Tier 2 variation. Recommend tech lead review before templating. |
| **Confidence LOW** | High expression complexity, SQL overrides, or hard-coded values. Treat with caution; may need individualize. |

---

## AI Enhancement Agents (v1.8)

Seven agents run in Phase 3 of the pipeline. All are **non-fatal** — a failed
agent is logged and skipped; the pipeline continues. All require
`ANTHROPIC_API_KEY` to be set and can be individually toggled via settings flags.

| Agent | Setting flag | Output field | What it does |
|---|---|---|---|
| `risk_analyst` | `AI_RISK_ANALYSIS` | `MappingParseResult.ai_risk_flags` | Scans each mapping for risk patterns (HARDCODED_DATE, COMPLEX_SQL, MISSING_ERROR_HANDLER, PARAMETER_OVERRIDE, etc.) |
| `duplicate_detector` | `DETECT_DUPLICATES` | `MappingParseResult.likely_duplicate_of` | Identifies mappings with near-identical logic; sets the name of the likely original |
| `group_namer` | `NAME_GROUPS` | `PatternGroup.ai_name`, `.ai_description` | Assigns a human-readable name and one-line description to each pattern group |
| `effort_calibrator` | `CALIBRATE_EFFORT` | `GroupMember.calibrated_effort_hours` | Refines the base effort estimate based on actual transformation complexity |
| `anomaly_detector` | `DETECT_ANOMALIES` | `AnalysisJob.anomaly_report` | Identifies statistical outliers: unusually large groups, outlier effort, unusual spines |
| `reviewer_brief` | `GENERATE_REVIEWER_BRIEF` | `AnalysisJob.reviewer_brief` | Generates a markdown checklist for the Tech Lead: weak-confidence groups, high-risk unique mappings, top risk types |
| `strategy_narrator` | `GENERATE_STRATEGY_NARRATIVE` | `AnalysisJob.strategy_narrative` | Writes an executive summary paragraph for the PDF report |

### Team Chat

When `CHAT_ENABLED=true` and `ANTHROPIC_API_KEY` is set, each project gets a
persistent multi-turn AI assistant. The full project strategy is injected as the
system prompt on every turn — Claude has complete context of all pattern groups,
members, risk flags, anomalies, and effort estimates.

The last 20 turns of conversation are included as context (configurable via
`CHAT_HISTORY_LIMIT`). Responses are grounded in project data; the model is
instructed to say "I don't have that information" rather than guess.

Chat is not RAG / vector search — the full strategy fits comfortably within
Claude's context window for projects up to ~2,000 mappings. No embedding
pipeline, no vector database, no index required.
