"""Document tools: generated documents are written by code, never "created" by the model.

create_docx   markdown (from the Draft writer) -> a .docx in outputs/documents/, right-to-left for Arabic.

Markdown handled: «#»…«######» headings, «- »/«* »/«1. » list items, «|…|» table rows (kept as text lines),
paragraphs; «**bold**» markers are rendered as bold runs; links «[S1](url)» keep their label.
PDF export is not provided: Arabic right-to-left layout with the available libraries is not reliable.
"""
from __future__ import annotations

import re

from ..executor import output_path
from ..registry import register
from ..schemas import CreateDocxArgs, ToolContext, ToolSpec

HEADING_RX = re.compile(r"^(#{1,6})\s+(.*)$")
BULLET_RX = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)$")
LINK_RX = re.compile(r"\[([^\]]+)\]\([^)]+\)")
BOLD_RX = re.compile(r"\*\*(.+?)\*\*")


def _rtl(paragraph) -> None:
    """Mark a paragraph (and its runs) right-to-left for Arabic."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    ppr = paragraph._p.get_or_add_pPr()
    bidi = OxmlElement("w:bidi")
    bidi.set(qn("w:val"), "1")
    ppr.append(bidi)
    for run in paragraph.runs:
        rpr = run._r.get_or_add_rPr()
        rtl = OxmlElement("w:rtl")
        rtl.set(qn("w:val"), "1")
        rpr.append(rtl)


def _add_runs(paragraph, text: str) -> None:
    text = LINK_RX.sub(r"\1", text)
    pos = 0
    for m in BOLD_RX.finditer(text):
        if m.start() > pos:
            paragraph.add_run(text[pos:m.start()])
        paragraph.add_run(m.group(1)).bold = True
        pos = m.end()
    if pos < len(text):
        paragraph.add_run(text[pos:])


def markdown_to_docx(title: str, markdown: str, lang: str):
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    d = docx.Document()
    paras = []
    if title:
        paras.append(d.add_heading(LINK_RX.sub(r"\1", title), level=0))
    for line in markdown.splitlines():
        if not line.strip():
            continue
        if re.fullmatch(r"\s*\|?[\s:|-]+\|?\s*", line) and "-" in line:     # markdown table separator row
            continue
        h = HEADING_RX.match(line)
        b = BULLET_RX.match(line)
        if h:
            p = d.add_heading(level=min(len(h.group(1)), 4))
            _add_runs(p, h.group(2).strip())
        elif b:
            p = d.add_paragraph(style="List Bullet")
            _add_runs(p, b.group(1).strip())
        else:
            p = d.add_paragraph()
            _add_runs(p, line.strip())
        paras.append(p)
    if lang == "ar":
        for p in paras:
            _rtl(p)
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    return d, len(paras)


def create_docx(args: CreateDocxArgs, ctx: ToolContext) -> dict:
    doc, n = markdown_to_docx(args.title, args.markdown, args.lang)
    path = output_path(ctx, "documents", args.filename, "docx")
    doc.save(str(path))
    return {"path": str(path), "filename": path.name, "paragraphs": n, "lang": args.lang,
            "bytes": path.stat().st_size}


register(ToolSpec(
    name="create_docx",
    description="Write the final drafted document as a Word file (.docx) from markdown. Right-to-left for Arabic.",
    args=CreateDocxArgs, func=create_docx, writes_files=True, tags=("draft",),
))
