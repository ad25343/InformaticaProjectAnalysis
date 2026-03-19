"""
Generate Excel workbook from analysis strategy.

Produces a 5-sheet workbook:
  1. Pattern Groups
  2. Dependency Graph
  3. Shared Assets
  4. Per-Mapping Assignments
  5. Risk Flags
"""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.backend.models.schemas import AnalysisJob

# ---------------------------------------------------------------------------
# Styling constants
# ---------------------------------------------------------------------------

_HEADER_FILL = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
_HEADER_FONT = Font(bold=True, size=11, color="FFFFFF")
_HEADER_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)
_THIN_BORDER = Border(
    left=Side(style="thin"),
    right=Side(style="thin"),
    top=Side(style="thin"),
    bottom=Side(style="thin"),
)
_WRAP_ALIGN = Alignment(vertical="top", wrap_text=True)


def _write_header(ws, headers: list[str]) -> None:
    """Write a formatted header row and set auto-filter."""
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _HEADER_ALIGN
        cell.border = _THIN_BORDER
    last_col = get_column_letter(len(headers))
    ws.auto_filter.ref = f"A1:{last_col}1"


def _auto_width(ws, headers: list[str], min_width: int = 12, max_width: int = 50) -> None:
    """Set column widths based on header length (rough heuristic)."""
    for col, header in enumerate(headers, 1):
        width = max(min_width, min(len(header) + 4, max_width))
        ws.column_dimensions[get_column_letter(col)].width = width


# ---------------------------------------------------------------------------
# Sheet builders
# ---------------------------------------------------------------------------

def _write_pattern_groups(wb: Workbook, job: AnalysisJob) -> None:
    """Sheet 1: Pattern Groups — one row per group."""
    ws = wb.create_sheet("Pattern Groups")
    headers = [
        "Group ID", "Group Name", "Spine Signature", "Member Count",
        "Member Names", "Confidence Summary", "Template Hints",
    ]
    _write_header(ws, headers)

    for row_idx, g in enumerate(job.pattern_groups, 2):
        members = ", ".join(m.mapping_name for m in g.members)
        conf_counts: dict[str, int] = {}
        for m in g.members:
            c = m.confidence.value if hasattr(m.confidence, "value") else str(m.confidence)
            conf_counts[c] = conf_counts.get(c, 0) + 1
        conf_summary = ", ".join(f"{k}: {v}" for k, v in sorted(conf_counts.items()))

        values = [
            g.group_id, g.group_name, g.spine_signature,
            g.member_count, members, conf_summary, g.template_hints,
        ]
        for col, val in enumerate(values, 1):
            cell = ws.cell(row=row_idx, column=col, value=val)
            cell.border = _THIN_BORDER
            cell.alignment = _WRAP_ALIGN

    _auto_width(ws, headers)


def _write_dependency_graph(wb: Workbook, job: AnalysisJob) -> None:
    """Sheet 2: Dependency Graph — one row per edge."""
    ws = wb.create_sheet("Dependency Graph")
    headers = ["Source Mapping", "Target Mapping", "Edge Type", "Shared Table"]
    _write_header(ws, headers)

    strategy = job.strategy
    if not strategy:
        return

    for row_idx, edge in enumerate(strategy.dependency_dag, 2):
        values = [
            edge.from_mapping, edge.to_mapping, "dependency", edge.via_table,
        ]
        for col, val in enumerate(values, 1):
            cell = ws.cell(row=row_idx, column=col, value=val)
            cell.border = _THIN_BORDER

    _auto_width(ws, headers)


def _write_shared_assets(wb: Workbook, job: AnalysisJob) -> None:
    """Sheet 3: Shared Assets — one row per shared table."""
    ws = wb.create_sheet("Shared Assets")
    headers = ["Table Name", "Reference Type", "Referenced By", "Recommendation"]
    _write_header(ws, headers)

    strategy = job.strategy
    if not strategy:
        return

    for row_idx, asset in enumerate(strategy.shared_assets, 2):
        ref_by = ", ".join(asset.referenced_by)
        ref_count = len(asset.referenced_by)
        recommendation = (
            f"Shared reference — referenced by {ref_count} mappings"
            if ref_count >= 3
            else f"Referenced by {ref_count} mappings"
        )
        values = [
            asset.table_name, asset.reference_type, ref_by, recommendation,
        ]
        for col, val in enumerate(values, 1):
            cell = ws.cell(row=row_idx, column=col, value=val)
            cell.border = _THIN_BORDER
            cell.alignment = _WRAP_ALIGN

    _auto_width(ws, headers)


def _write_per_mapping(wb: Workbook, job: AnalysisJob) -> None:
    """Sheet 4: Per-Mapping Assignments — one row per mapping."""
    ws = wb.create_sheet("Per-Mapping Assignments")
    headers = [
        "Mapping Name", "Group", "Confidence", "Variation Tier",
        "Override", "Notes",
    ]
    _write_header(ws, headers)

    row_idx = 2

    # Grouped mappings
    for g in job.pattern_groups:
        for m in g.members:
            conf = m.confidence.value if hasattr(m.confidence, "value") else str(m.confidence)
            tier = m.variation_tier.value if hasattr(m.variation_tier, "value") else str(m.variation_tier)
            values = [
                m.mapping_name, g.group_name, conf,
                f"Tier {tier}", m.override or "", m.variation_notes or "",
            ]
            for col, val in enumerate(values, 1):
                cell = ws.cell(row=row_idx, column=col, value=val)
                cell.border = _THIN_BORDER
            row_idx += 1

    # Unique mappings
    if job.strategy:
        for u in job.strategy.unique_mappings:
            values = [
                u.mapping_name, "(unique)", "", "",
                "", u.reason,
            ]
            for col, val in enumerate(values, 1):
                cell = ws.cell(row=row_idx, column=col, value=val)
                cell.border = _THIN_BORDER
            row_idx += 1

    _auto_width(ws, headers)


def _write_risk_flags(wb: Workbook, job: AnalysisJob) -> None:
    """Sheet 5: Risk Flags — mappings with risk indicators."""
    ws = wb.create_sheet("Risk Flags")
    headers = [
        "Mapping Name", "Flag Type", "Severity", "Description", "Recommendation",
    ]
    _write_header(ws, headers)

    row_idx = 2

    # Risk flags from unique mappings
    if job.strategy:
        for u in job.strategy.unique_mappings:
            for flag in u.risk_flags:
                values = [
                    u.mapping_name, flag, "HIGH",
                    f"Risk flag: {flag}", "Requires manual review",
                ]
                for col, val in enumerate(values, 1):
                    cell = ws.cell(row=row_idx, column=col, value=val)
                    cell.border = _THIN_BORDER
                row_idx += 1

    # LOW confidence members
    for g in job.pattern_groups:
        for m in g.members:
            conf = m.confidence.value if hasattr(m.confidence, "value") else str(m.confidence)
            if conf in ("LOW", "UNCLASSIFIED"):
                values = [
                    m.mapping_name, f"LOW_CONFIDENCE ({conf})", "MEDIUM",
                    f"Low confidence assignment to group '{g.group_name}'",
                    "Tech lead should verify group assignment",
                ]
                for col, val in enumerate(values, 1):
                    cell = ws.cell(row=row_idx, column=col, value=val)
                    cell.border = _THIN_BORDER
                row_idx += 1

    _auto_width(ws, headers)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_strategy_workbook(job: AnalysisJob) -> BytesIO:
    """Build a 5-sheet Excel workbook and return as BytesIO."""
    wb = Workbook()

    _write_pattern_groups(wb, job)
    _write_dependency_graph(wb, job)
    _write_shared_assets(wb, job)
    _write_per_mapping(wb, job)
    _write_risk_flags(wb, job)

    # Remove the default empty sheet
    if "Sheet" in wb.sheetnames:
        del wb["Sheet"]

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
