"""Split a user document into clauses, by code (no model): the unit Check evaluates one by one.

A clause starts at a line that opens with an article / clause marker («المادة 3», «البند الخامس», «Article 4»,
«Art. 2», «Clause 1», «1.», «3)», «- »…). Text before the first marker is the preamble. Without markers, the
paragraphs are the clauses. Very long documents are capped (MAX_CLAUSES) and the rest is noted as truncated.
"""
from __future__ import annotations

import re

from .schemas import Clause

MAX_CLAUSES = 15
MAX_CLAUSE_CHARS = 1500
MARKER_RX = re.compile(
    r"^\s*(?:(?:المادّ?ة|البند|الفقرة|الشرط)\s+\S+|(?:article|art\.?|clause|alinéa)\s*\S+|\d{1,3}\s*[.)\-–]|[-•*]\s)",
    re.I)


def split_clauses(text: str, max_clauses: int = MAX_CLAUSES) -> tuple[list[Clause], bool]:
    """(clauses, truncated). Each clause keeps its own wording (stripped, cut at MAX_CLAUSE_CHARS)."""
    lines = [l.rstrip() for l in (text or "").splitlines()]
    blocks: list[list[str]] = []
    current: list[str] = []
    found_marker = False
    for line in lines:
        if MARKER_RX.match(line):
            found_marker = True
            if current:
                blocks.append(current)
            current = [line]
        elif line.strip():
            current.append(line)
        elif not found_marker and current:          # paragraph break before any marker
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    if not found_marker:                             # no markers: paragraphs are the clauses
        blocks = [b for b in blocks if b]
    texts = [re.sub(r"[ \t]+", " ", "\n".join(b)).strip() for b in blocks]
    texts = [t for t in texts if t]
    clauses = [Clause(id=f"c{i}", text=t[:MAX_CLAUSE_CHARS]) for i, t in enumerate(texts, 1)]
    return clauses[:max_clauses], len(clauses) > max_clauses
