"""Check-only schemas. The per-clause assessment itself is the shared `Finding` (agentic/schemas.py)."""
from __future__ import annotations

from pydantic import BaseModel, Field

from ..schemas import Finding


class Clause(BaseModel):
    """One clause of the user's document, as split by code (check/clauses.py). Never a legal source."""
    id: str = ""
    text: str = ""


class CheckReport(BaseModel):
    """The model's structured output for a document check ("analyze" step). Defaults: empty (mock mode)."""
    summary: str = ""
    findings: list[Finding] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)


class RevisedDocument(BaseModel):
    """The corrected document ("revise" step, strong model). Defaults: empty (mock mode -> code-combined version)."""
    title: str = ""
    markdown: str = ""                                               # the full corrected document
    changes: list[str] = Field(default_factory=list)                 # one short line per clause changed or added
