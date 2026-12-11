"""File tools.

save_report     a generated report (Check findings, Ask answer…) as .md or .json in outputs/reports/
read_document   a user document (PDF / DOCX / TXT) inside the allowed folders, via the existing reader
                agentic/check/documents.py (no second reader). The text is user material, never a legal source.
"""
from __future__ import annotations

import json

from ...check.documents import read_document as _read_document
from ..executor import output_path, readable_path
from ..registry import register
from ..schemas import ReadDocumentArgs, SaveReportArgs, ToolContext, ToolSpec

MAX_RETURNED_CHARS = 200_000


def save_report(args: SaveReportArgs, ctx: ToolContext) -> dict:
    if args.format == "json":
        json.loads(args.content)                        # refuse to save invalid JSON as .json
    path = output_path(ctx, "reports", args.filename, args.format)
    path.write_text(args.content, encoding="utf-8")
    return {"path": str(path), "filename": path.name, "format": args.format, "bytes": path.stat().st_size}


def read_document(args: ReadDocumentArgs, ctx: ToolContext) -> dict:
    p = readable_path(ctx, args.path)
    text = _read_document(p)
    return {"filename": p.name, "chars": len(text), "truncated": len(text) > MAX_RETURNED_CHARS,
            "text": text[:MAX_RETURNED_CHARS]}


register(ToolSpec(
    name="save_report",
    description="Save a generated report as a markdown (.md) or JSON (.json) file for download.",
    args=SaveReportArgs, func=save_report, writes_files=True, tags=("ask", "check", "draft"),
))

register(ToolSpec(
    name="read_document",
    description="Read the text of a user document (PDF, DOCX, TXT) from an allowed folder.",
    args=ReadDocumentArgs, func=read_document, writes_files=False, tags=("check",),
))
