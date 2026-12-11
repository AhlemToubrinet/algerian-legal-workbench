"""Read a user document (PDF, Word, text) for the «document» tasks.

The document is user material, never a legal source: it is only read to know what to check.
"""
from __future__ import annotations

import re
from pathlib import Path


def read_document(path: str | Path) -> str:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"document not found: {p}")
    ext = p.suffix.lower()
    if ext == ".pdf":
        import pymupdf
        with pymupdf.open(p) as doc:
            text = "\n".join(page.get_text("text", sort=True) for page in doc)
        if len(text.strip()) < 50:
            raise ValueError(f"{p.name}: no text layer (scanned PDF?); OCR is not available")
    elif ext == ".docx":
        import docx
        d = docx.Document(str(p))
        parts = [para.text for para in d.paragraphs]
        for table in d.tables:                        # clauses are often in tables
            for row in table.rows:
                parts.append(" | ".join(cell.text.strip() for cell in row.cells))
        text = "\n".join(parts)
    elif ext == ".doc":
        raise ValueError(f"{p.name}: old .doc format; save it as .docx or .pdf")
    else:                                             # .txt, .md, anything readable
        text = p.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
