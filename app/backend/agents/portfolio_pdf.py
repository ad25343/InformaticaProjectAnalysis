"""
Portfolio PDF report generator.

Audience:    ANALYST and TECH_LEAD roles
Route:       GET /api/reports/portfolio   (no job_id — programme-wide)
Purpose:     Cross-project summary — status of every job in the estate,
             combined effort estimates, and portfolio-level risk signal.

Usage:
    from app.backend.agents.portfolio_pdf import generate_portfolio_pdf
    buf = generate_portfolio_pdf(jobs)   # BytesIO at position 0
"""
from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from typing import TYPE_CHECKING

from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

if TYPE_CHECKING:
    from app.backend.models.schemas import AnalysisJob

# ---------------------------------------------------------------------------
# Palette (shared with executive_pdf)
# ---------------------------------------------------------------------------

_BLUE_800 = colors.HexColor("#1e40af")
_BLUE_50  = colors.HexColor("#eff6ff")
_GREEN    = colors.HexColor("#16a34a")
_AMBER    = colors.HexColor("#d97706")
_RED      = colors.HexColor("#dc2626")
_GRAY_100 = colors.HexColor("#f3f4f6")
_GRAY_600 = colors.HexColor("#4b5563")
_WHITE    = colors.white

# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

_BASE = getSampleStyleSheet()

_H1   = ParagraphStyle("Port_H1",   parent=_BASE["Heading1"],
                        fontSize=22, spaceAfter=6, textColor=_BLUE_800)
_H2   = ParagraphStyle("Port_H2",   parent=_BASE["Heading2"],
                        fontSize=13, spaceAfter=6, textColor=_BLUE_800)
_BODY = ParagraphStyle("Port_Body", parent=_BASE["Normal"],
                        fontSize=10, spaceAfter=4)
_SMALL = ParagraphStyle("Port_Small", parent=_BASE["Normal"],
                         fontSize=8, textColor=_GRAY_600, spaceAfter=2)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _status_colour(status_val: str) -> colors.Color:
    s = status_val.upper()
    if "APPROVED" in s:
        return _GREEN
    if "REVIEW" in s or "AWAITING" in s:
        return _AMBER
    if "FAILED" in s or "ERROR" in s:
        return _RED
    return _GRAY_600


def _portfolio_signal(jobs: list["AnalysisJob"]) -> tuple[str, colors.Color, str]:
    """Aggregate status across all jobs."""
    if not jobs:
        return ("NO PROJECTS", _GRAY_600, "No analysis jobs found in the portfolio.")

    total = len(jobs)
    approved = sum(1 for j in jobs if "APPROVED" in j.status.value.upper())
    failed   = sum(1 for j in jobs if "FAILED"   in j.status.value.upper())
    pending  = total - approved - failed

    if failed > 0:
        return ("BLOCKED", _RED,
                f"{failed} of {total} projects have failed analysis. Immediate attention required.")
    if approved == total:
        return ("ON TRACK", _GREEN,
                f"All {total} projects have been reviewed and approved.")
    return ("IN PROGRESS", _AMBER,
            f"{approved} approved, {pending} pending review out of {total} total projects.")


def _project_table(jobs: list["AnalysisJob"]) -> Table:
    rows = [["Project", "Status", "Mappings", "Reduction %",
             "Est. Hours", "Reviewed By", "Last Updated"]]

    for job in sorted(jobs, key=lambda j: j.project_name):
        s = job.strategy.summary if job.strategy else None
        reduction = f"{s.scope_reduction_pct:.0f}%" if s else "—"
        total_m   = str(s.total_mappings)           if s else "—"
        hours     = f"{s.total_estimated_hours:.0f}" if s else "—"
        reviewer  = job.review.reviewer_name if job.review else "—"
        updated   = (job.updated_at or "")[:10] or "—"
        status_str = job.status.value.replace("_", " ").title()

        rows.append([
            job.project_name,
            status_str,
            total_m,
            reduction,
            hours,
            reviewer,
            updated,
        ])

    col_w = [2.0 * inch, 1.2 * inch, 0.8 * inch,
              0.9 * inch, 0.9 * inch, 1.1 * inch, 1.1 * inch]
    t = Table(rows, colWidths=col_w, repeatRows=1)

    style = TableStyle([
        ("BACKGROUND",  (0, 0), (-1, 0), _BLUE_800),
        ("TEXTCOLOR",   (0, 0), (-1, 0), _WHITE),
        ("FONTNAME",    (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE",    (0, 0), (-1, -1), 9),
        ("GRID",        (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [_WHITE, _BLUE_50]),
        ("LEFTPADDING",  (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING",   (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING",(0, 0), (-1, -1), 4),
        ("VALIGN",       (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN",        (2, 0), (-1, -1), "CENTER"),
    ])

    # Colour the status column per row
    for row_idx, job in enumerate(
            sorted(jobs, key=lambda j: j.project_name), start=1):
        clr = _status_colour(job.status.value)
        style.add("TEXTCOLOR", (1, row_idx), (1, row_idx), clr)
        style.add("FONTNAME",  (1, row_idx), (1, row_idx), "Helvetica-Bold")

    t.setStyle(style)
    return t


def _aggregate_table(jobs: list["AnalysisJob"]) -> Table:
    """Combined programme-level totals."""
    total_projects = len(jobs)
    with_strategy = [j for j in jobs if j.strategy]

    total_mappings = sum(
        j.strategy.summary.total_mappings for j in with_strategy)
    avg_reduction = (
        sum(j.strategy.summary.scope_reduction_pct for j in with_strategy)
        / len(with_strategy)
        if with_strategy else 0.0
    )
    total_hours = sum(
        j.strategy.summary.total_estimated_hours for j in with_strategy)

    complexity: dict[str, int] = {"LOW": 0, "MEDIUM": 0, "HIGH": 0}
    for j in with_strategy:
        for band, count in j.strategy.summary.complexity_breakdown.items():
            if band in complexity:
                complexity[band] += count

    rows = [
        ("Total Projects",            str(total_projects)),
        ("Projects with Strategy",    str(len(with_strategy))),
        ("Total Mappings",            str(total_mappings)),
        ("Average Scope Reduction",   f"{avg_reduction:.1f}%"),
        ("Total Estimated Effort",    f"{total_hours:.0f} hours"
         + (f" (~{total_hours/8:.0f} dev-days)" if total_hours else "")),
        ("LOW complexity mappings",   str(complexity["LOW"])),
        ("MEDIUM complexity mappings",str(complexity["MEDIUM"])),
        ("HIGH complexity mappings",  str(complexity["HIGH"])),
    ]

    t = Table(rows, colWidths=[3.0 * inch, 3.0 * inch])
    t.setStyle(TableStyle([
        ("FONTNAME",   (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTSIZE",   (0, 0), (-1, -1), 10),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [_WHITE, _BLUE_50]),
        ("GRID",       (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
        ("LEFTPADDING",  (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING",   (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING",(0, 0), (-1, -1), 5),
        ("VALIGN",     (0, 0), (-1, -1), "MIDDLE"),
    ]))
    return t


# ---------------------------------------------------------------------------
# Main builder
# ---------------------------------------------------------------------------

def generate_portfolio_pdf(jobs: list["AnalysisJob"]) -> BytesIO:
    """
    Generate a Portfolio PDF across all provided jobs.

    Parameters
    ----------
    jobs:  All AnalysisJob objects visible to the caller.

    Returns a BytesIO object at position 0, ready for streaming.
    """
    buf = BytesIO()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    doc = SimpleDocTemplate(
        buf,
        pagesize=LETTER,
        leftMargin=1.0 * inch,
        rightMargin=1.0 * inch,
        topMargin=1.0 * inch,
        bottomMargin=1.0 * inch,
        title="Migration Portfolio Overview",
        author="Informatica Project Analyzer",
    )

    signal_label, signal_colour, signal_rationale = _portfolio_signal(jobs)

    elements = []

    # ── Title ──────────────────────────────────────────────────────────────
    elements.append(Paragraph("Migration Portfolio Overview", _H1))
    elements.append(Paragraph(f"Generated: {now}", _SMALL))
    elements.append(HRFlowable(width="100%", thickness=1,
                               color=_BLUE_800, spaceAfter=10))

    # ── Signal banner ──────────────────────────────────────────────────────
    elements.append(Paragraph("Portfolio Status", _H2))

    signal_table = Table(
        [[
            Paragraph(
                f'<font color="#{signal_colour.hexval()[2:]}">'
                f'<b>{signal_label}</b></font>',
                ParagraphStyle("SigLabel", parent=_BASE["Normal"],
                               fontSize=24, fontName="Helvetica-Bold"),
            ),
            Paragraph(signal_rationale, _BODY),
        ]],
        colWidths=[1.8 * inch, 4.2 * inch],
    )
    signal_table.setStyle(TableStyle([
        ("VALIGN",       (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING",  (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING",   (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING",(0, 0), (-1, -1), 10),
        ("BACKGROUND",   (0, 0), (-1, -1), _BLUE_50),
        ("BOX",          (0, 0), (-1, -1), 1.5, _BLUE_800),
    ]))
    elements.append(signal_table)
    elements.append(Spacer(1, 14))

    # ── Aggregate metrics ──────────────────────────────────────────────────
    elements.append(Paragraph("Programme Totals", _H2))
    elements.append(_aggregate_table(jobs))
    elements.append(Spacer(1, 14))

    # ── Per-project table ──────────────────────────────────────────────────
    elements.append(Paragraph("Project Status Register", _H2))
    if jobs:
        elements.append(_project_table(jobs))
    else:
        elements.append(Paragraph("No projects found.", _BODY))
    elements.append(Spacer(1, 14))

    # ── Footer ─────────────────────────────────────────────────────────────
    elements.append(HRFlowable(width="100%", thickness=0.5,
                               color=_GRAY_600, spaceAfter=6))
    elements.append(Paragraph(
        "Informatica Project Analyzer — Portfolio Report. "
        "For per-project detail see the individual Executive Summary or Strategy reports.",
        _SMALL,
    ))

    doc.build(elements)
    buf.seek(0)
    return buf
