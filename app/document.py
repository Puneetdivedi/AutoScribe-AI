"""Word document builder using python-docx.

Turns the agent's plan + section content into a polished .docx: a cover block,
a metadata table, an auto-generated task/agenda list, then each section with a
heading and formatted body (bullets are detected from '- ' lines).
"""
from __future__ import annotations

import os
from datetime import date
from typing import Dict

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from .schemas import Plan

OUTPUT_DIR = os.path.join(os.getcwd(), "outputs")
_ACCENT = RGBColor(0x1F, 0x3A, 0x5F)  # deep navy


def _slugify(text: str) -> str:
    keep = [c.lower() if c.isalnum() else "-" for c in text]
    slug = "".join(keep)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")[:60] or "document"


def build_document(plan: Plan, sections: Dict[str, str], run_id: str) -> str:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    doc = Document()

    # Base font.
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)

    # --- Cover block ---
    title_p = doc.add_paragraph()
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title_p.add_run(plan.title)
    run.bold = True
    run.font.size = Pt(24)
    run.font.color.rgb = _ACCENT

    subtitle = doc.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub_run = subtitle.add_run(plan.document_type.title())
    sub_run.italic = True
    sub_run.font.size = Pt(13)

    # --- Metadata table ---
    meta = doc.add_table(rows=0, cols=2)
    meta.style = "Light Grid Accent 1"
    for label, value in [
        ("Document Type", plan.document_type.title()),
        ("Audience", plan.audience),
        ("Date", date.today().isoformat()),
        ("Prepared by", "AutoScribe AI Agent"),
    ]:
        row = meta.add_row().cells
        row[0].paragraphs[0].add_run(label).bold = True
        row[1].text = value

    # --- Assumptions ---
    if plan.assumptions:
        doc.add_heading("Assumptions", level=1)
        for a in plan.assumptions:
            doc.add_paragraph(a, style="List Bullet")

    # --- Agent task list (agenda / contents) ---
    doc.add_heading("Document Plan", level=1)
    doc.add_paragraph("This document was planned autonomously by the agent as follows:")
    plan_table = doc.add_table(rows=1, cols=2)
    plan_table.style = "Light List Accent 1"
    hdr = plan_table.rows[0].cells
    hdr[0].paragraphs[0].add_run("#").bold = True
    hdr[1].paragraphs[0].add_run("Section").bold = True
    for task in plan.tasks:
        cells = plan_table.add_row().cells
        cells[0].text = str(task.id)
        cells[1].text = task.section_heading

    doc.add_page_break()

    # --- Body sections ---
    for task in plan.tasks:
        heading = task.section_heading
        doc.add_heading(heading, level=1)
        body = sections.get(heading, "")
        _write_body(doc, body)

    filename = f"{_slugify(plan.title)}-{run_id}.docx"
    path = os.path.join(OUTPUT_DIR, filename)
    doc.save(path)
    return filename


def _write_body(doc: "Document", body: str) -> None:
    """Render body text, turning '- ' lines into bullet points."""
    for block in body.split("\n"):
        line = block.strip()
        if not line:
            continue
        if line.startswith("- ") or line.startswith("* "):
            doc.add_paragraph(line[2:].strip(), style="List Bullet")
        else:
            doc.add_paragraph(line)
