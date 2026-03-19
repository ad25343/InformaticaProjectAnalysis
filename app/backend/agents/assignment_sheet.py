"""
Developer Assignment Sheet Excel generator.

Audience:    DEVELOPER (filtered to own mappings) and TECH_LEAD (all mappings)
Route:       GET /api/reports/developer?job_id={id}
Purpose:     Per-developer work queue — one row per mapping with group,
             complexity, effort estimate, target platform, and assignment.

Tabs produced:
  • My Assignments  (filtered by caller username when role == DEVELOPER)
  • All Assignments (present for TECH_LEAD only)
  • Unassigned      (mappings with empty assignee — TECH_LEAD only)
  • Summary         (counts per developer — TECH_LEAD only)

Usage:
    from app.backend.agents.assignment_sheet import generate_assignment_sheet
    buf = generate_assignment_sheet(job, viewer_username="alice",
                                    is_tech_lead=True)
    # Returns BytesIO at position 0
"""
from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from typing import TYPE_CHECKING

import openpyxl
from openpyxl.styles import (
    Alignment, Border, Font, PatternFill, Side,
)
from openpyxl.utils import get_column_letter

if TYPE_CHECKING:
    from app.backend.models.schemas import AnalysisJob

# ---------------------------------------------------------------------------
# Style constants
# ---------------------------------------------------------------------------

_HEADER_FILL = PatternFill("solid", fgColor="1E40AF")   # blue-800
_HEADER_FONT = Font(bold=True, color="FFFFFF", size=10)
_TITLE_FONT  = Font(bold=True, size=13, color="1E40AF")
_META_FONT   = Font(italic=True, size=9, color="6B7280")
_THIN_BORDER = Border(
    left=Side(style="thin", color="D1D5DB"),
    right=Side(style="thin", color="D1D5DB"),
    top=Side(style="thin", color="D1D5DB"),
    bottom=Side(style="thin", color="D1D5DB"),
)
_ALT_FILL = PatternFill("solid", fgColor="EFF6FF")      # blue-50

# Complexity colours
_COMPLEX_FILLS = {
    "LOW":    PatternFill("solid", fgColor="DCFCE7"),   # green-100
    "MEDIUM": PatternFill("solid", fgColor="FEF9C3"),   # yellow-100
    "HIGH":   PatternFill("solid", fgColor="FEE2E2"),   # red-100
}

# Headers
_COLS = [
    "Mapping Name",
    "Group / Type",
    "Complexity",
    "Est. Hours",
    "Platform",
    "Assignee",
    "Assigned At",
    "Confidence",
    "Override",
    "Notes",
]

_COL_WIDTHS = [32, 22, 12, 10, 14, 18, 20, 12, 12, 40]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _all_rows(job: "AnalysisJob") -> list[dict]:
    """Flatten all group members + unique mappings into a normalised row list."""
    rows: list[dict] = []

    for pg in job.pattern_groups:
        for m in pg.members:
            rows.append({
                "mapping_name":   m.mapping_name,
                "group":          pg.group_name,
                "group_type":     "Pattern Group",
                "complexity":     m.complexity_band.value if hasattr(m.complexity_band, "value") else str(m.complexity_band),
                "est_hours":      m.estimated_effort_hours,
                "platform":       m.recommended_platform.value if hasattr(m.recommended_platform, "value") else str(m.recommended_platform),
                "assignee":       m.assignee or "",
                "assigned_at":    m.assigned_at or "",
                "confidence":     m.confidence.value if hasattr(m.confidence, "value") else str(m.confidence),
                "override":       m.override or "",
                "notes":          "",
            })

    for um in job.unique_mappings:
        rows.append({
            "mapping_name":   um.mapping_name,
            "group":          "Unique — " + (um.reason[:30] if um.reason else ""),
            "group_type":     "Unique Mapping",
            "complexity":     "HIGH",      # unique always treated as high-touch
            "est_hours":      0.0,
            "platform":       "",
            "assignee":       "",
            "assigned_at":    "",
            "confidence":     "UNIQUE",
            "override":       "",
            "notes":          "; ".join(um.risk_flags),
        })

    return rows


def _write_header(ws, title: str, meta: str) -> None:
    ws["A1"] = title
    ws["A1"].font = _TITLE_FONT
    ws["A2"] = meta
    ws["A2"].font = _META_FONT
    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 16


def _write_col_headers(ws, start_row: int) -> None:
    for col_idx, col_name in enumerate(_COLS, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=col_name)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _THIN_BORDER

    ws.row_dimensions[start_row].height = 22
    ws.freeze_panes = ws.cell(row=start_row + 1, column=1)


def _write_rows(ws, rows: list[dict], start_row: int) -> None:
    for r_idx, row in enumerate(rows):
        sheet_row = start_row + r_idx
        fill = _ALT_FILL if r_idx % 2 == 1 else None

        values = [
            row["mapping_name"],
            row["group"],
            row["complexity"],
            row["est_hours"] if row["est_hours"] else "",
            row["platform"],
            row["assignee"] or "— unassigned —",
            row["assigned_at"],
            row["confidence"],
            row["override"],
            row["notes"],
        ]

        for c_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=sheet_row, column=c_idx, value=val)
            cell.border = _THIN_BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=(c_idx == len(values)))
            if fill:
                cell.fill = fill

        # Overlay complexity colour on that column
        complexity = row["complexity"]
        if complexity in _COMPLEX_FILLS:
            ws.cell(row=sheet_row, column=3).fill = _COMPLEX_FILLS[complexity]

        # Highlight unassigned rows in the assignee column
        if not row["assignee"]:
            ws.cell(row=sheet_row, column=6).font = Font(italic=True, color="9CA3AF")


def _set_col_widths(ws) -> None:
    for col_idx, width in enumerate(_COL_WIDTHS, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def _add_assignment_sheet(wb, title: str, rows: list[dict],
                          meta_suffix: str = "") -> None:
    ws = wb.create_sheet(title=title)
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    _write_header(ws, title, f"Generated {now_str}{meta_suffix}")
    _write_col_headers(ws, start_row=4)
    _write_rows(ws, rows, start_row=5)
    _set_col_widths(ws)
    ws.sheet_view.showGridLines = False


def _add_summary_sheet(wb, all_rows: list[dict]) -> None:
    """Counts-by-developer summary tab (TECH_LEAD only)."""
    ws = wb.create_sheet(title="Summary")
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    _write_header(ws, "Assignment Summary", f"Generated {now_str}")

    # Build per-assignee totals
    counts: dict[str, dict] = {}
    for row in all_rows:
        name = row["assignee"] or "_unassigned_"
        if name not in counts:
            counts[name] = {"total": 0, "hours": 0.0,
                            "LOW": 0, "MEDIUM": 0, "HIGH": 0}
        counts[name]["total"] += 1
        counts[name]["hours"] += row["est_hours"] or 0.0
        band = row["complexity"]
        if band in ("LOW", "MEDIUM", "HIGH"):
            counts[name][band] += 1

    summary_headers = ["Assignee", "Total Mappings",
                        "Est. Hours", "LOW", "MEDIUM", "HIGH"]
    for c_idx, h in enumerate(summary_headers, start=1):
        cell = ws.cell(row=4, column=c_idx, value=h)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center")
        cell.border = _THIN_BORDER

    ws.freeze_panes = ws.cell(row=5, column=1)

    for r_idx, (name, data) in enumerate(
            sorted(counts.items(), key=lambda x: -x[1]["total"])):
        row_num = 5 + r_idx
        fill = _ALT_FILL if r_idx % 2 == 1 else None
        display_name = name if name != "_unassigned_" else "— unassigned —"
        vals = [display_name, data["total"], round(data["hours"], 1),
                data["LOW"], data["MEDIUM"], data["HIGH"]]
        for c_idx, val in enumerate(vals, start=1):
            cell = ws.cell(row=row_num, column=c_idx, value=val)
            cell.border = _THIN_BORDER
            if fill:
                cell.fill = fill
            if c_idx > 1:
                cell.alignment = Alignment(horizontal="center")

    ws.column_dimensions["A"].width = 22
    for col in "BCDEF":
        ws.column_dimensions[col].width = 14
    ws.sheet_view.showGridLines = False


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_assignment_sheet(
    job: "AnalysisJob",
    viewer_username: str = "",
    is_tech_lead: bool = False,
) -> BytesIO:
    """
    Generate a Developer Assignment Sheet for the given job.

    Parameters
    ----------
    job:             The AnalysisJob to report on.
    viewer_username: Username of the caller (used to filter DEVELOPER view).
    is_tech_lead:    When True, include full tabs (All, Unassigned, Summary).

    Returns a BytesIO at position 0, ready for streaming as an .xlsx file.
    """
    wb = openpyxl.Workbook()
    # Remove default sheet
    wb.remove(wb.active)

    all_rows = _all_rows(job)

    if is_tech_lead:
        # ── TECH_LEAD: full view ───────────────────────────────────────────
        assigned_rows = [r for r in all_rows if r["assignee"]]
        unassigned_rows = [r for r in all_rows if not r["assignee"]]

        _add_assignment_sheet(
            wb, "All Assignments", all_rows,
            f" | Project: {job.project_name}",
        )
        _add_assignment_sheet(wb, "Assigned", assigned_rows)
        _add_assignment_sheet(wb, "Unassigned", unassigned_rows)
        _add_summary_sheet(wb, all_rows)

    else:
        # ── DEVELOPER: filtered to own username ────────────────────────────
        my_rows = [r for r in all_rows if r["assignee"] == viewer_username]
        _add_assignment_sheet(
            wb,
            "My Assignments",
            my_rows,
            f" | {viewer_username} | Project: {job.project_name}",
        )

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
