"""
Executive Summary PDF report generator.

Audience:    MANAGER and TECH_LEAD roles
Route:       GET /api/reports/executive?job_id={id}
Purpose:     One-page (ish) leadership overview — project health signal,
             scope reduction, complexity heatmap, effort estimate, and
             a risk/status call at the top.

Usage:
    from app.backend.agents.executive_pdf import generate_executive_pdf
    buf = generate_executive_pdf(job)   # BytesIO at position 0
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
# Palette
# ---------------------------------------------------------------------------

_BLUE_800 = colors.HexColor("#1e40af")
_BLUE_50  = colors.HexColor("#eff6ff")
_BLUE_100 = colors.HexColor("#dbeafe")
_GREEN    = colors.HexColor("#16a34a")
_AMBER    = colors.HexColor("#d97706")
_RED      = colors.HexColor("#dc2626")
_GRAY_100 = colors.HexColor("#f3f4f6")
_GRAY_600 = colors.HexColor("#4b5563")
_WHITE    = colors.white

# ---------------------------------------------------------------------------
# Status signal logic
#
# Thresholds (applied in order — first match wins):
#   ON TRACK:  reduction >= 60%  AND  high_complexity <= 20%
#   AT RISK:   reduction >= 40%  AND  high_complexity <= 35%
#   BLOCKED:   everything else (low reduction OR severe high-complexity)
# ---------------------------------------------------------------------------

def _compute_signal(job: "AnalysisJob") -> tuple[str, colors.Color, str]:
    """Return (label, colour, one-line rationale)."""
    strategy = job.strategy
    if strategy is None:
        return ("NO DATA", _GRAY_600,
                "Analysis has not completed yet — no strategy available.")

    s = strategy.summary
    reduction = s.scope_reduction_pct
    total = s.total_mappings or 1
    high = s.complexity_breakdown.get("HIGH", 0)
    high_pct = 100 * high / total

    if reduction >= 60 and high_pct <= 20:
        return ("ON TRACK", _GREEN,
                f"{reduction:.0f}% scope reduction with only {high_pct:.0f}% high-complexity mappings.")
    if reduction >= 40 and high_pct <= 35:
        return ("AT RISK", _AMBER,
                f"{reduction:.0f}% scope reduction but {high_pct:.0f}% of mappings are high-complexity.")
    return ("BLOCKED", _RED,
            f"Low scope reduction ({reduction:.0f}%) and high complexity ({high_pct:.0f}%). "
            "Manual intervention required.")


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

_BASE = getSampleStyleSheet()

_H1 = ParagraphStyle("Exec_H1", parent=_BASE["Heading1"],
                      fontSize=22, spaceAfter=6, textColor=_BLUE_800)
_H2 = ParagraphStyle("Exec_H2", parent=_BASE["Heading2"],
                      fontSize=13, spaceAfter=6, textColor=_BLUE_800)
_BODY = ParagraphStyle("Exec_Body", parent=_BASE["Normal"],
                       fontSize=10, spaceAfter=4)
_SMALL = ParagraphStyle("Exec_Small", parent=_BASE["Normal"],
                        fontSize=8, textColor=_GRAY_600, spaceAfter=2)
_SIGNAL_LABEL = ParagraphStyle("Exec_Signal", parent=_BASE["Normal"],
                               fontSize=28, fontName="Helvetica-Bold",
                               spaceAfter=4)


def _kv_table(rows: list[tuple[str, str]], col_widths=None) -> Table:
    """Two-column key/value table for summary metrics."""
    col_widths = col_widths or [2.8 * inch, 3.2 * inch]
    t = Table(rows, colWidths=col_widths)
    t.setStyle(TableStyle([
        ("FONTNAME",  (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME",  (1, 0), (1, -1), "Helvetica"),
        ("FONTSIZE",  (0, 0), (-1, -1), 10),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [_WHITE, _BLUE_50]),
        ("GRID",      (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
        ("LEFTPADDING",  (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING",   (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING",(0, 0), (-1, -1), 5),
        ("VALIGN",    (0, 0), (-1, -1), "MIDDLE"),
    ]))
    return t


def _bar_table(breakdown: dict[str, int], total: int) -> Table:
    """Horizontal complexity heatmap using ASCII-style filled cells."""
    if total == 0:
        return Table([["No data"]])

    rows = [["Complexity", "Count", "Share", "Visual"]]
    order = [("LOW", _GREEN), ("MEDIUM", _AMBER), ("HIGH", _RED)]
    max_bar = 20  # max bar characters

    for label, clr in order:
        count = breakdown.get(label, 0)
        pct = 100 * count / total
        bars = int(pct / 100 * max_bar)
        bar_str = "█" * bars + "░" * (max_bar - bars)
        rows.append([label, str(count), f"{pct:.0f}%", bar_str])

    t = Table(rows, colWidths=[1.2 * inch, 0.7 * inch, 0.6 * inch, 3.5 * inch])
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
    ])
    # Colour the visual bar column per complexity row
    for i, (label, clr) in enumerate(order, start=1):
        style.add("TEXTCOLOR", (3, i), (3, i), clr)
        style.add("FONTNAME",  (3, i), (3, i), "Courier-Bold")

    t.setStyle(style)
    return t


def _platform_table(breakdown: dict[str, int]) -> Table:
    if not breakdown:
        return Table([["No platform data"]])

    rows = [["Target Platform", "Mapping Count"]]
    for platform, count in sorted(breakdown.items(), key=lambda x: -x[1]):
        rows.append([platform or "unspecified", str(count)])

    t = Table(rows, colWidths=[3.0 * inch, 3.0 * inch])
    t.setStyle(TableStyle([
        ("BACKGROUND",  (0, 0), (-1, 0), _BLUE_800),
        ("TEXTCOLOR",   (0, 0), (-1, 0), _WHITE),
        ("FONTNAME",    (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE",    (0, 0), (-1, -1), 9),
        ("GRID",        (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [_WHITE, _BLUE_50]),
        ("LEFTPADDING",  (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING",   (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING",(0, 0), (-1, -1), 4),
        ("ALIGN",        (1, 0), (1, -1), "CENTER"),
        ("VALIGN",       (0, 0), (-1, -1), "MIDDLE"),
    ]))
    return t


# ---------------------------------------------------------------------------
# Main builder
# ---------------------------------------------------------------------------

def generate_executive_pdf(job: "AnalysisJob") -> BytesIO:
    """
    Generate an Executive Summary PDF for the given AnalysisJob.

    Returns a BytesIO object positioned at byte 0, ready for streaming.
    """
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=LETTER,
        leftMargin=1.0 * inch,
        rightMargin=1.0 * inch,
        topMargin=1.0 * inch,
        bottomMargin=1.0 * inch,
        title=f"Executive Summary — {job.project_name}",
        author="Informatica Project Analyzer",
    )

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    strategy = job.strategy
    summary = strategy.summary if strategy else None

    signal_label, signal_colour, signal_rationale = _compute_signal(job)

    elements = []

    # ── Title block ────────────────────────────────────────────────────────
    elements.append(Paragraph("Executive Summary", _H1))
    elements.append(Paragraph(
        f"Project: <b>{job.project_name}</b> &nbsp;|&nbsp; Generated: {now}",
        _SMALL,
    ))
    elements.append(HRFlowable(width="100%", thickness=1,
                               color=_BLUE_800, spaceAfter=10))

    # ── Status signal banner ───────────────────────────────────────────────
    elements.append(Paragraph("Migration Status Signal", _H2))

    signal_table = Table(
        [[
            Paragraph(f'<font color="#{signal_colour.hexval()[2:]}">'
                      f'<b>{signal_label}</b></font>', _SIGNAL_LABEL),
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

    # ── Key metrics ────────────────────────────────────────────────────────
    elements.append(Paragraph("Key Metrics", _H2))

    if summary:
        total_h = summary.total_estimated_hours
        metrics_rows = [
            ("Total Mappings", str(summary.total_mappings)),
            ("Pattern Groups (templates)", str(summary.pattern_groups)),
            ("Unique Mappings (individual work)", str(summary.unique_mappings)),
            ("Scope Reduction", f"{summary.scope_reduction_pct:.1f}%"),
            ("Estimated Effort", f"{total_h:.0f} hours"
             + (f"  (~{total_h/8:.0f} dev-days)" if total_h else "")),
            ("Analysis Status", job.status.value.replace("_", " ").title()),
        ]
    else:
        metrics_rows = [
            ("Analysis Status", job.status.value.replace("_", " ").title()),
            ("Note", "Strategy not yet generated — run analysis first."),
        ]

    elements.append(_kv_table(metrics_rows))
    elements.append(Spacer(1, 14))

    # ── Complexity heatmap ─────────────────────────────────────────────────
    if summary and summary.complexity_breakdown:
        elements.append(Paragraph("Complexity Distribution", _H2))
        elements.append(_bar_table(
            summary.complexity_breakdown,
            summary.total_mappings or 1,
        ))
        elements.append(Spacer(1, 14))

    # ── Platform breakdown ─────────────────────────────────────────────────
    if summary and summary.platform_breakdown:
        elements.append(Paragraph("Target Platform Breakdown", _H2))
        elements.append(_platform_table(summary.platform_breakdown))
        elements.append(Spacer(1, 14))

    # ── Review status ──────────────────────────────────────────────────────
    elements.append(Paragraph("Review Status", _H2))

    if job.review:
        r = job.review
        review_rows = [
            ("Decision",     r.decision.value),
            ("Reviewer",     r.reviewer_name),
            ("Reviewed At",  r.reviewed_at),
            ("Notes",        r.notes or "—"),
        ]
    else:
        review_rows = [("Status", "Awaiting tech-lead review")]

    elements.append(_kv_table(review_rows))
    elements.append(Spacer(1, 14))

    # ── Footer note ────────────────────────────────────────────────────────
    elements.append(HRFlowable(width="100%", thickness=0.5,
                               color=_GRAY_600, spaceAfter=6))
    elements.append(Paragraph(
        "Produced by Informatica Project Analyzer — for full technical detail "
        "see the Tech Lead strategy report (strategy.pdf).",
        _SMALL,
    ))

    doc.build(elements)
    buf.seek(0)
    return buf
