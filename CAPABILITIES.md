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
