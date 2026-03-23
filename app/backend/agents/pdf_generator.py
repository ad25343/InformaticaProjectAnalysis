"""
PDF strategy report generator.

Produces a three-section PDF from an AnalysisJob:
  Section 1 — Executive Summary (leadership audience)
  Section 2 — Tech Lead Detail (per-group, complexity, execution order, risk flags)
  Section 3 — Reconciliation Checks (per-mapping test plan, when manifest present)

Usage:
    from app.backend.agents.pdf_generator import generate_strategy_pdf
    buf = generate_strategy_pdf(job)  # BytesIO at position 0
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
    HRFlowable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

if TYPE_CHECKING:
    from app.backend.models.schemas import AnalysisJob

# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

_STYLES = getSampleStyleSheet()

_H1 = ParagraphStyle("IPA_H1", parent=_STYLES["Heading1"], fontSize=20, spaceAfter=12)
_H2 = ParagraphStyle("IPA_H2", parent=_STYLES["Heading2"], fontSize=14, spaceAfter=8)
_H3 = ParagraphStyle("IPA_H3", parent=_STYLES["Heading3"], fontSize=11, spaceAfter=6)
_BODY = ParagraphStyle("IPA_Body", parent=_STYLES["Normal"], fontSize=10, spaceAfter=4)
_CAPTION = ParagraphStyle("IPA_Caption", parent=_STYLES["Normal"], fontSize=8,
                           textColor=colors.HexColor("#666666"), spaceAfter=2)

_HEADER_BG = colors.HexColor("#1e40af")   # blue-800
_ALT_ROW_BG = colors.HexColor("#eff6ff")  # blue-50
_WHITE = colors.white
_LIGHT_GRAY = colors.HexColor("#f3f4f6")
_GREEN_LIGHT = colors.HexColor("#e2efda")  # AI-annotated rows (matches xlsx)
_AMBER = colors.HexColor("#fef3c7")        # HIGH complexity rows


def _table_style(header_cols: int) -> TableStyle:
    return TableStyle([
        ("BACKGROUND", (0, 0), (header_cols - 1, 0), _HEADER_BG),
        ("TEXTCOLOR", (0, 0), (header_cols - 1, 0), _WHITE),
        ("FONTNAME", (0, 0), (header_cols - 1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [_WHITE, _ALT_ROW_BG]),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d1d5db")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ])


# ---------------------------------------------------------------------------
# Builder
# ---------------------------------------------------------------------------

def generate_strategy_pdf(job: "AnalysisJob") -> BytesIO:
    """Generate a two-section strategy PDF and return a BytesIO at position 0."""
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=LETTER,
        leftMargin=inch,
        rightMargin=inch,
        topMargin=inch,
        bottomMargin=inch,
        title=f"{job.project_name} — Migration Strategy",
        author="InformaticaProjectAnalyzer",
    )

    story = []
    _add_section_1(story, job)
    story.append(PageBreak())
    _add_section_2(story, job)
    if job.reconciliation_manifest and job.reconciliation_manifest.mappings:
        story.append(PageBreak())
        _add_section_3(story, job)
    reviewer_brief = getattr(job, "reviewer_brief", None)
    if reviewer_brief:
        story.append(PageBreak())
        _add_reviewer_notes(story, job)

    doc.build(story)
    buf.seek(0)
    return buf


def _add_section_1(story: list, job: "AnalysisJob") -> None:
    """Executive summary section."""
    story.append(Paragraph(f"{job.project_name}", _H1))
    story.append(Paragraph("Migration Strategy — Executive Summary", _H2))
    story.append(Paragraph(
        f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        _CAPTION,
    ))
    story.append(Spacer(1, 0.2 * inch))
    story.append(HRFlowable(width="100%", color=_HEADER_BG, thickness=2))
    story.append(Spacer(1, 0.15 * inch))

    s = job.strategy.summary if job.strategy else None
    kpi_data = [
        ["Metric", "Value"],
        ["Total Mappings Analysed", str(s.total_mappings if s else "—")],
        ["Pattern Groups Identified", str(s.pattern_groups if s else "—")],
        ["Template Candidates", str(s.template_candidates if s else "—")],
        ["Unique Mappings", str(s.unique_mappings if s else "—")],
        ["Scope Reduction", f"{s.scope_reduction_pct if s else 0}%"],
        ["Execution Stages", str(len(job.strategy.execution_order) if job.strategy else "—")],
    ]
    # v1.2: effort & complexity
    if s and s.total_estimated_hours:
        kpi_data.append(["Estimated Conversion Effort", f"{s.total_estimated_hours:.0f} hours"])
    if s and s.complexity_breakdown:
        cb = s.complexity_breakdown
        kpi_data.append(["Complexity (H/M/L)", (
            f"{cb.get('HIGH', 0)} HIGH / {cb.get('MEDIUM', 0)} MEDIUM / {cb.get('LOW', 0)} LOW"
        )])
    if s and s.platform_breakdown:
        pb = s.platform_breakdown
        parts = [f"{v} {k}" for k, v in sorted(pb.items())]
        kpi_data.append(["Target Platform Mix", ", ".join(parts)])

    t = Table(kpi_data, colWidths=[3 * inch, 2.5 * inch])
    t.setStyle(_table_style(2))
    story.append(Paragraph("Key Metrics", _H3))
    story.append(t)
    story.append(Spacer(1, 0.2 * inch))

    story.append(Paragraph("What This Means", _H3))
    if s:
        effort_note = (
            f" The estimated conversion effort is <b>{s.total_estimated_hours:.0f} hours</b>."
            if s.total_estimated_hours else ""
        )
        story.append(Paragraph(
            f"Analysis of <b>{s.total_mappings}</b> Informatica PowerCenter mappings "
            f"identified <b>{s.pattern_groups}</b> reusable pattern groups covering "
            f"<b>{s.template_candidates}</b> mappings. Converting these groups via parameterised "
            f"templates reduces the effective conversion scope by <b>{s.scope_reduction_pct}%</b>, "
            f"from {s.total_mappings} individual conversions to "
            f"{s.pattern_groups + s.unique_mappings} deliverables.{effort_note}",
            _BODY,
        ))
    else:
        story.append(Paragraph("Strategy analysis not yet completed.", _BODY))

    # v1.8: Strategic Overview (AI-generated narrative)
    narrative = getattr(job, "strategy_narrative", None)
    if narrative:
        story.append(Spacer(1, 0.15 * inch))
        story.append(Paragraph("Strategic Overview", _H3))
        story.append(Paragraph(narrative, _BODY))

    story.append(Spacer(1, 0.2 * inch))
    story.append(Paragraph("Status", _H3))
    status_val = job.status.value if hasattr(job.status, "value") else str(job.status)
    story.append(Paragraph(f"Review Status: <b>{status_val}</b>", _BODY))
    if job.review:
        story.append(Paragraph(
            f"Reviewed by: {job.review.reviewer_name} ({job.review.reviewer_role or 'N/A'})",
            _BODY,
        ))
        story.append(Paragraph(f"Decision: <b>{job.review.decision.value}</b>", _BODY))
        if job.review.notes:
            story.append(Paragraph(f"Notes: {job.review.notes}", _BODY))


def _add_section_2(story: list, job: "AnalysisJob") -> None:
    """Tech lead detail section."""
    story.append(Paragraph("Tech Lead Detail", _H1))
    story.append(HRFlowable(width="100%", color=_HEADER_BG, thickness=2))
    story.append(Spacer(1, 0.15 * inch))

    # Pattern Groups table
    story.append(Paragraph("Pattern Groups", _H2))
    if job.pattern_groups:
        pg_data = [["Group Name", "Spine", "Members", "High/Med/Low", "Template Hints"]]
        for g in job.pattern_groups:
            conf_counts = {"HIGH": 0, "MEDIUM": 0, "LOW": 0, "UNCLASSIFIED": 0}
            for m in g.members:
                conf_counts[m.confidence.value] += 1
            conf_str = f"{conf_counts['HIGH']}/{conf_counts['MEDIUM']}/{conf_counts['LOW']}"
            hints = ", ".join(g.template_hints[:2]) if g.template_hints else "—"
            pg_data.append([
                Paragraph(g.group_name, _BODY),
                Paragraph(g.spine_signature or "—", _CAPTION),
                str(g.member_count),
                conf_str,
                Paragraph(hints, _CAPTION),
            ])
        t = Table(pg_data, colWidths=[1.8 * inch, 2.0 * inch, 0.7 * inch, 0.9 * inch, 1.1 * inch])
        t.setStyle(_table_style(5))
        story.append(t)
    else:
        story.append(Paragraph("No pattern groups found.", _BODY))

    story.append(Spacer(1, 0.25 * inch))

    # v1.2: Complexity & Platform per Mapping
    all_members = [(g.group_name, m) for g in job.pattern_groups for m in g.members]
    if all_members:
        story.append(Paragraph("Mapping Complexity & Target Platform", _H2))
        cp_data = [["Mapping", "Group", "Complexity", "Platform", "Est. Hours"]]
        hi_rows = []
        for i, (gname, m) in enumerate(all_members, start=1):
            band = m.complexity_band.value if hasattr(m, "complexity_band") else "—"
            platform = m.recommended_platform.value if hasattr(m, "recommended_platform") else "—"
            hours = f"{m.estimated_effort_hours:.0f}h" if hasattr(m, "estimated_effort_hours") else "—"
            cp_data.append([
                Paragraph(m.mapping_name, _CAPTION),
                Paragraph(gname, _CAPTION),
                band,
                platform,
                hours,
            ])
            if band == "HIGH":
                hi_rows.append(i)
        t = Table(cp_data, colWidths=[2.2 * inch, 1.5 * inch, 0.8 * inch, 0.8 * inch, 0.7 * inch])
        style = _table_style(5)
        for row_idx in hi_rows:
            style.add("BACKGROUND", (0, row_idx), (-1, row_idx), _AMBER)
        t.setStyle(style)
        story.append(t)
        story.append(Spacer(1, 0.25 * inch))

    # Unique mappings
    story.append(Paragraph("Unique Mappings", _H2))
    if job.unique_mappings:
        um_data = [["Mapping Name", "Reason", "Risk Flags"]]
        for u in job.unique_mappings:
            um_data.append([
                Paragraph(u.mapping_name, _BODY),
                Paragraph(u.reason, _BODY),
                Paragraph(", ".join(u.risk_flags) if u.risk_flags else "—", _BODY),
            ])
        t = Table(um_data, colWidths=[2.0 * inch, 3.0 * inch, 1.5 * inch])
        t.setStyle(_table_style(3))
        story.append(t)
    else:
        story.append(Paragraph("No unique mappings.", _BODY))

    story.append(Spacer(1, 0.25 * inch))

    # Execution order
    if job.strategy and job.strategy.execution_order:
        story.append(Paragraph("Execution Order", _H2))
        eo_data = [["Stage", "Mappings"]]
        for i, stage in enumerate(job.strategy.execution_order):
            eo_data.append([f"Stage {i}", Paragraph(", ".join(stage[:10]) + ("…" if len(stage) > 10 else ""), _BODY)])
        t = Table(eo_data, colWidths=[0.8 * inch, 5.7 * inch])
        t.setStyle(_table_style(2))
        story.append(t)
        story.append(Spacer(1, 0.25 * inch))

    # Shared assets
    if job.project_graph and job.project_graph.shared_assets:
        story.append(Paragraph("Shared Assets", _H2))
        sa_data = [["Table Name", "Referenced By (count)"]]
        for sa in sorted(job.project_graph.shared_assets, key=lambda x: -len(x.referenced_by)):
            sa_data.append([sa.table_name, str(len(sa.referenced_by))])
        t = Table(sa_data, colWidths=[4.0 * inch, 2.5 * inch])
        t.setStyle(_table_style(2))
        story.append(t)

    # v1.8: Anomaly Report
    anomaly_report = getattr(job, "anomaly_report", None)
    if anomaly_report:
        story.append(Spacer(1, 0.25 * inch))
        story.append(Paragraph("Anomaly Report", _H2))
        top_anomalies = anomaly_report[:10]
        an_data = [["Type", "Severity", "Target", "Description", "Recommendation"]]
        for a in top_anomalies:
            an_type = a.get("type", "—") if isinstance(a, dict) else getattr(a, "type", "—")
            an_severity = a.get("severity", "—") if isinstance(a, dict) else getattr(a, "severity", "—")
            an_target = a.get("target", "—") if isinstance(a, dict) else getattr(a, "target", "—")
            an_desc = a.get("description", "—") if isinstance(a, dict) else getattr(a, "description", "—")
            an_rec = a.get("recommendation", "—") if isinstance(a, dict) else getattr(a, "recommendation", "—")
            an_data.append([
                Paragraph(str(an_type), _CAPTION),
                Paragraph(str(an_severity), _CAPTION),
                Paragraph(str(an_target), _CAPTION),
                Paragraph(str(an_desc), _CAPTION),
                Paragraph(str(an_rec), _CAPTION),
            ])
        t = Table(an_data, colWidths=[0.9 * inch, 0.7 * inch, 1.2 * inch, 2.0 * inch, 1.7 * inch])
        t.setStyle(_table_style(5))
        story.append(t)
        if len(anomaly_report) > 10:
            story.append(Paragraph(
                f"… {len(anomaly_report) - 10} further anomalies not shown.",
                _CAPTION,
            ))


def _add_section_3(story: list, job: "AnalysisJob") -> None:
    """Reconciliation checks section (v1.1 manifest)."""
    manifest = job.reconciliation_manifest
    if not manifest:
        return

    story.append(Paragraph("Reconciliation Test Manifest", _H1))
    story.append(Paragraph(
        f"Generated for {manifest.mapping_count} mappings. "
        "Use this plan to validate source→target data fidelity post-conversion.",
        _BODY,
    ))
    story.append(HRFlowable(width="100%", color=_HEADER_BG, thickness=2))
    story.append(Spacer(1, 0.15 * inch))

    # Summary metrics
    ai_count = sum(1 for m in manifest.mappings if m.ai_annotated)
    rec_data = [
        ["Metric", "Value"],
        ["Total Mappings", str(manifest.mapping_count)],
        ["AI-Annotated Checks", str(ai_count)],
        ["Group Templates", str(len(manifest.group_templates))],
    ]
    t = Table(rec_data, colWidths=[3 * inch, 2.5 * inch])
    t.setStyle(_table_style(2))
    story.append(t)
    story.append(Spacer(1, 0.2 * inch))

    # Per-mapping check table (cap at 50 rows to keep PDF manageable)
    story.append(Paragraph("Per-Mapping Checks", _H2))
    row_limit = 50
    mappings_to_show = manifest.mappings[:row_limit]
    rec_rows = [["Mapping", "Target Table", "Join Keys", "Row Chk", "Null Checks", "Notes"]]
    ai_rows: list[int] = []
    for i, m in enumerate(mappings_to_show, start=1):
        join_keys = ", ".join(m.join_key) if m.join_key else "—"
        null_chks = ", ".join(m.null_checks[:3]) if m.null_checks else "—"
        notes = (m.notes[:58] + "…") if len(m.notes) > 60 else (m.notes or "—")
        rec_rows.append([
            Paragraph(m.mapping_name, _CAPTION),
            Paragraph(m.target_table or "—", _CAPTION),
            Paragraph(join_keys, _CAPTION),
            "✓" if m.row_count_check else "—",
            Paragraph(null_chks, _CAPTION),
            Paragraph(notes, _CAPTION),
        ])
        if m.ai_annotated:
            ai_rows.append(i)

    t = Table(
        rec_rows,
        colWidths=[1.5 * inch, 1.4 * inch, 1.2 * inch, 0.6 * inch, 1.2 * inch, 0.6 * inch],
    )
    style = _table_style(6)
    for row_idx in ai_rows:
        style.add("BACKGROUND", (0, row_idx), (-1, row_idx), _GREEN_LIGHT)
    t.setStyle(style)
    story.append(t)

    if len(manifest.mappings) > row_limit:
        story.append(Paragraph(
            f"… {len(manifest.mappings) - row_limit} further mappings — "
            "see reconciliation.xlsx for the full list.",
            _CAPTION,
        ))

    story.append(Spacer(1, 0.2 * inch))

    # Group templates
    if manifest.group_templates:
        story.append(Paragraph("Group Reconciliation Templates", _H2))
        gt_data = [["Group", "Parameterised By", "Members"]]
        for gt in manifest.group_templates:
            params = ", ".join(gt.parameterised_by) if gt.parameterised_by else "—"
            member_names = ", ".join(gm.mapping_name for gm in gt.members[:5])
            if len(gt.members) > 5:
                member_names += f" +{len(gt.members) - 5} more"
            gt_data.append([
                Paragraph(gt.group_name, _BODY),
                Paragraph(params, _CAPTION),
                Paragraph(member_names, _CAPTION),
            ])
        t = Table(gt_data, colWidths=[2.0 * inch, 2.0 * inch, 2.5 * inch])
        t.setStyle(_table_style(3))
        story.append(t)


def _add_reviewer_notes(story: list, job: "AnalysisJob") -> None:
    """Reviewer Notes section (v1.8 AI-generated reviewer brief)."""
    reviewer_brief = getattr(job, "reviewer_brief", None)
    if not reviewer_brief:
        return

    story.append(Paragraph("Reviewer Notes", _H1))
    story.append(HRFlowable(width="100%", color=_HEADER_BG, thickness=2))
    story.append(Spacer(1, 0.15 * inch))
    story.append(Paragraph(
        "The following notes were generated by AI to assist the Tech Lead during pre-approval review.",
        _CAPTION,
    ))
    story.append(Spacer(1, 0.1 * inch))

    # Render each non-empty line of the markdown brief as a paragraph.
    # Heading lines (starting with #) get _H3 style; others get _BODY.
    for line in reviewer_brief.splitlines():
        stripped = line.strip()
        if not stripped:
            story.append(Spacer(1, 0.05 * inch))
            continue
        if stripped.startswith("### "):
            story.append(Paragraph(stripped[4:], _H3))
        elif stripped.startswith("## "):
            story.append(Paragraph(stripped[3:], _H2))
        elif stripped.startswith("# "):
            story.append(Paragraph(stripped[2:], _H2))
        elif stripped.startswith("- ") or stripped.startswith("* "):
            story.append(Paragraph(f"\u2022 {stripped[2:]}", _BODY))
        else:
            story.append(Paragraph(stripped, _BODY))

    story.append(Spacer(1, 0.2 * inch))
    story.append(HRFlowable(width="100%", color=_HEADER_BG, thickness=1))
