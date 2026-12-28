from __future__ import annotations

import io
import os
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape


def _label(dossier: dict, kind: str, key: str) -> str:
    """The pack's wording for a field or step. Dossiers saved before labels were stored fall back to the id."""
    label = dossier.get("labels", {}).get(kind, {}).get(key) or key.replace("_", " ")
    return label[:1].upper() + label[1:]


def _value(field: dict) -> str:
    value = field.get("value")
    if value is None or value == "":
        return "Not recorded"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return f"{value} {field.get('unit') or ''}".strip()


def _when(value: str | None) -> str:
    if not value:
        return ""
    return datetime.fromisoformat(value).astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")


def render_html(dossier: dict, status: str) -> str:
    env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"), autoescape=select_autoescape())
    env.filters.update(value=_value, when=_when)
    env.globals["label"] = lambda kind, key: _label(dossier, kind, key)
    return env.get_template("dossier.html").render(dossier=dossier, status=status)


def render_dossier(dossier: dict, status: str) -> bytes:
    html = render_html(dossier, status)
    try:
        from weasyprint import HTML
        return HTML(string=html).write_pdf()
    except (ImportError, OSError):
        # Windows development machines often lack WeasyPrint's Pango runtime.
        # The deployed Linux image includes it; this keeps local exports usable.
        return _reportlab_fallback(dossier, status)


# Fonts that cover the Indian scripts; ReportLab's built-in fonts print them as black boxes.
INDIC_FONTS = (Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "Nirmala.ttc",
               Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "Nirmala.ttf")


def _use_indic_font(styles) -> str:
    """Switch every style to an Indic-capable font when one is installed. Returns the table font."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    path = next((p for p in INDIC_FONTS if p.exists()), None)
    if path is None:
        return "Helvetica"
    pdfmetrics.registerFont(TTFont("Indic", str(path)))
    pdfmetrics.registerFontFamily("Indic", normal="Indic", bold="Indic", italic="Indic", boldItalic="Indic")
    for style in styles.byName.values():
        style.fontName = "Indic"
        # Vowel signs and conjuncts only join correctly when HarfBuzz shapes the text.
        style.shaping = 1 if find_spec("uharfbuzz") else 0
    return "Indic"


def _reportlab_fallback(dossier: dict, status: str) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    output = io.BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, leftMargin=42, rightMargin=42)
    styles = getSampleStyleSheet()
    font = _use_indic_font(styles)
    cell = styles["Normal"].clone("Cell", fontSize=7, leading=9)
    task = dossier["task"]
    blocks = [Paragraph("KAARYA AI - Task report" if task.get("managerName") else "KAARYA AI - Expert dossier", styles["Title"]),
              Paragraph(f"{escape(status)} | Generated {escape(_when(dossier['generatedAt']))}", styles["Normal"]), Spacer(1, 12),
              Paragraph(escape(task["title"]), styles["Heading2"]),
              Paragraph(f"{escape(task['code'])} | Pack {escape(task['packId'])} v{escape(task['packVersion'])}", styles["Normal"])]
    if task.get("synthetic"):
        blocks.append(Paragraph("SYNTHETIC DEMO DATA", styles["Heading3"]))
    blocks.append(Paragraph("Observations and evidence", styles["Heading2"]))
    rows = [["Field", "Value", "State", "Evidence ID"]]
    for name, field in task["fields"].items():
        rows.append([Paragraph(escape(_label(dossier, "fields", name)), cell), Paragraph(escape(_value(field)), cell),
                     field.get("state", ""), field.get("evidenceId") or "Derived / none"])
    for calculation in task.get("calculations", []):
        value = calculation["value"]
        rows.append([Paragraph(escape(calculation["label"]), cell), "Not available" if value is None else str(value),
                     "calculated", "Derived / none"])
    table = Table(rows, colWidths=[110, 150, 70, 181], repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e9eef6")),
                               ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")),
                               ("FONTNAME", (0, 0), (-1, -1), font), ("FONTSIZE", (0, 0), (-1, -1), 7), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    blocks.append(table)
    blocks.append(Paragraph("Evidence register", styles["Heading2"]))
    for evidence in task["evidence"]:
        blocks.append(Paragraph(escape(
            f"{evidence['id']} | {evidence['type']} | {_label(dossier, 'steps', evidence['stepId'])} | "
            f"quality: {evidence['quality']} | SHA-256: {evidence.get('sha256') or 'text note'}"
        ), styles["Normal"]))
    blocks.append(Paragraph("Validation and open questions", styles["Heading2"]))
    if all(rule["result"] == "pass" for rule in task["validation"]) and not task["escalations"]:
        blocks.append(Paragraph("All checks passed. No open questions.", styles["Normal"]))
    for rule in task["validation"]:
        if rule["result"] != "pass":
            blocks.append(Paragraph(escape(f"{rule['result'].upper()} {rule['ruleId']}: {rule['reason']}"), styles["Normal"]))
    for escalation in task["escalations"]:
        blocks.append(Paragraph(escape(f"Escalation: {escalation['workerRequest']} ({escalation['status']})"), styles["Normal"]))
    manager = task.get("managerName")
    blocks.append(Paragraph("Manager review" if manager else "Expert review", styles["Heading2"]))
    if manager:
        blocks.append(Paragraph("Approval covers the task record only. Professional questions require separate assessment.", styles["Normal"]))
    review = task["reviewer"]
    signature = (review.get("name") or manager or "Awaiting qualified reviewer", review.get("qualification"), _when(review.get("signedAt")))
    blocks.append(Paragraph(escape(" | ".join(part for part in signature if part)), styles["Normal"]))
    if review.get("conclusion"):
        blocks.append(Paragraph(escape(review["conclusion"]), styles["Normal"]))
    if review.get("remarks"):
        blocks.append(Paragraph(escape(review["remarks"]), styles["Normal"]))
    blocks.append(Spacer(1, 12))
    blocks.append(Paragraph(escape(f"Audit head: {dossier.get('auditHead') or 'none'}"), styles["Normal"]))
    doc.build(blocks)
    return output.getvalue()
