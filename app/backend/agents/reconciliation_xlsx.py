"""
Reconciliation Excel workbook generator — v1.1

Produces a 3-sheet workbook from a ReconciliationManifest:
  Sheet 1 — Mapping Checks   : one row per mapping with all test plan details
  Sheet 2 — Group Templates  : parameterised group-level test plans
  Sheet 3 — Suggested SQL    : full SQL snippets for copy-paste into test harness
"""

from __future__ import annotations

from io import BytesIO
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.backend.models.schemas import ReconciliationManifest

try:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    _HAS_OPENPYXL = True
except ImportError:
    _HAS_OPENPYXL = False


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

_HEADER_FILL = "1F4E79"   # dark blue
_SUBHEADER_FILL = "2E75B6"  # medium blue
_ALT_FILL = "DEEAF1"       # light blue for alternating rows
_AI_FILL = "E2EFDA"        # light green for AI-annotated rows

_HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
_BODY_FONT = Font(size=10)
_LABEL_FONT = Font(bold=True, size=10)


def _style_header_row(ws, row: int, col_count: int, fill_hex: str = _HEADER_FILL) -> None:
    fill = PatternFill(fill_type="solid", fgColor=fill_hex)
    for col in range(1, col_count + 1):
        cell = ws.cell(row=row, column=col)
        cell.font = _HEADER_FONT
        cell.fill = fill
        cell.alignment = Alignment(wrap_text=True, vertical="center")


def _set_col_widths(ws, widths: list[int]) -> None:
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


# ---------------------------------------------------------------------------
# Sheet 1 — Mapping Checks
# ---------------------------------------------------------------------------

def _write_mapping_checks(ws, manifest: "ReconciliationManifest") -> None:
    ws.title = "Mapping Checks"

    headers = [
        "Mapping Name",
        "Source Table(s)",
        "Target Table",
        "Join Keys",
        "Column Checks",
        "Null Checks",
        "Row Count?",
        "Pattern",
        "AI Annotated",
        "Notes / Caveats",
    ]
    ws.append(headers)
    _style_header_row(ws, 1, len(headers))
    ws.freeze_panes = "A2"

    alt_fill = PatternFill(fill_type="solid", fgColor=_ALT_FILL)
    ai_fill = PatternFill(fill_type="solid", fgColor=_AI_FILL)
    scd2_fill = PatternFill(fill_type="solid", fgColor="FFF2CC")  # amber for SCD2

    for i, m in enumerate(manifest.mappings, start=2):
        pattern = getattr(m, "reconciliation_pattern", "STANDARD")
        row = [
            m.mapping_name,
            ", ".join(m.source_tables) if m.source_tables else "—",
            m.target_table or "—",
            ", ".join(m.join_key) if m.join_key else "—",
            ", ".join(m.column_checks[:8]) if m.column_checks else "—",
            ", ".join(m.null_checks) if m.null_checks else "—",
            "Yes" if m.row_count_check else "No (SCD2)" if pattern == "SCD2" else "No",
            pattern,
            "Yes" if m.ai_annotated else "No",
            m.notes or "",
        ]
        ws.append(row)
        # Fill priority: AI > SCD2 > alternating
        if m.ai_annotated:
            fill = ai_fill
        elif pattern == "SCD2":
            fill = scd2_fill
        elif i % 2 == 0:
            fill = alt_fill
        else:
            fill = None
        if fill:
            for col in range(1, len(headers) + 1):
                ws.cell(row=i, column=col).fill = fill
        # Wrap notes column
        ws.cell(row=i, column=len(headers)).alignment = Alignment(wrap_text=True)

    _set_col_widths(ws, [35, 25, 25, 25, 45, 30, 12, 10, 12, 55])
    ws.row_dimensions[1].height = 20


# ---------------------------------------------------------------------------
# Sheet 2 — Group Templates
# ---------------------------------------------------------------------------

def _write_group_templates(ws, manifest: "ReconciliationManifest") -> None:
    ws.title = "Group Templates"

    headers = [
        "Group ID",
        "Group Name",
        "Parameterised By",
        "Description",
        "Member Count",
        "Members (Mapping → Source → Target → Key)",
    ]
    ws.append(headers)
    _style_header_row(ws, 1, len(headers))
    ws.freeze_panes = "A2"

    alt_fill = PatternFill(fill_type="solid", fgColor=_ALT_FILL)

    for i, tmpl in enumerate(manifest.group_templates, start=2):
        member_summary = "\n".join(
            f"{m.mapping_name}: {m.source_table} → {m.target_table} [{m.join_key}]"
            for m in tmpl.members
        )
        row = [
            tmpl.group_id,
            tmpl.group_name,
            ", ".join(tmpl.parameterised_by),
            tmpl.description,
            len(tmpl.members),
            member_summary,
        ]
        ws.append(row)
        if i % 2 == 0:
            for col in range(1, len(headers) + 1):
                ws.cell(row=i, column=col).fill = alt_fill
        ws.cell(row=i, column=6).alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[i].height = max(30, len(tmpl.members) * 15)

    _set_col_widths(ws, [20, 30, 25, 55, 10, 70])
    ws.row_dimensions[1].height = 20


# ---------------------------------------------------------------------------
# Sheet 3 — Suggested SQL
# ---------------------------------------------------------------------------

def _write_suggested_sql(ws, manifest: "ReconciliationManifest") -> None:
    ws.title = "Suggested SQL"

    headers = [
        "Mapping Name",
        "Source Count SQL",
        "Target Count SQL",
        "Mismatch Check SQL",
    ]
    ws.append(headers)
    _style_header_row(ws, 1, len(headers), fill_hex=_SUBHEADER_FILL)
    ws.freeze_panes = "A2"

    code_font = Font(name="Courier New", size=9)
    alt_fill = PatternFill(fill_type="solid", fgColor=_ALT_FILL)

    for i, m in enumerate(manifest.mappings, start=2):
        sql = m.suggested_sql
        row = [
            m.mapping_name,
            sql.source_count or "—",
            sql.target_count or "—",
            sql.mismatch_check or "—",
        ]
        ws.append(row)
        if i % 2 == 0:
            for col in range(1, len(headers) + 1):
                ws.cell(row=i, column=col).fill = alt_fill
        # Monospace + wrap for SQL columns
        for col in range(2, 5):
            cell = ws.cell(row=i, column=col)
            cell.font = code_font
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[i].height = 40

    _set_col_widths(ws, [35, 60, 60, 80])
    ws.row_dimensions[1].height = 20


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def generate_reconciliation_xlsx(manifest: "ReconciliationManifest") -> BytesIO:
    """
    Generate the reconciliation Excel workbook from a ReconciliationManifest.
    Returns an in-memory BytesIO ready for streaming.
    """
    if not _HAS_OPENPYXL:
        raise RuntimeError("openpyxl is required to generate Excel output")

    wb = Workbook()

    # openpyxl creates a default "Sheet" — rename and fill it as Sheet 1
    ws1 = wb.active
    ws1.title = "Mapping Checks"
    _write_mapping_checks(ws1, manifest)

    ws2 = wb.create_sheet()
    _write_group_templates(ws2, manifest)

    ws3 = wb.create_sheet()
    _write_suggested_sql(ws3, manifest)

    # v1.4: SCD2 Checks sheet (only if any SCD2 mappings exist)
    scd2_mappings = [m for m in manifest.mappings if getattr(m, "reconciliation_pattern", "") == "SCD2"]
    if scd2_mappings:
        ws4 = wb.create_sheet()
        _write_scd2_checks(ws4, scd2_mappings)

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _write_scd2_checks(ws, scd2_mappings: list) -> None:
    """Sheet 4 — SCD2-specific validation checks."""
    ws.title = "SCD2 Checks"

    headers = ["Mapping Name", "Target Table", "SCD2 Validation Check"]
    ws.append(headers)
    _style_header_row(ws, 1, len(headers), fill_hex="7B2D8B")  # purple for SCD2 sheet
    ws.freeze_panes = "A2"

    alt_fill = PatternFill(fill_type="solid", fgColor="F3E5F5")  # light purple alt rows

    row_num = 2
    for m in scd2_mappings:
        scd2_checks = getattr(m, "scd2_checks", [])
        if not scd2_checks:
            scd2_checks = ["No specific SCD2 checks generated — review manually."]
        for check in scd2_checks:
            ws.append([
                m.mapping_name if scd2_checks.index(check) == 0 else "",
                m.target_table or "—" if scd2_checks.index(check) == 0 else "",
                check,
            ])
            if row_num % 2 == 0:
                for col in range(1, len(headers) + 1):
                    ws.cell(row=row_num, column=col).fill = alt_fill
            ws.cell(row=row_num, column=3).alignment = Alignment(wrap_text=True, vertical="top")
            ws.row_dimensions[row_num].height = 30
            row_num += 1

    _set_col_widths(ws, [35, 25, 120])
    ws.row_dimensions[1].height = 20
