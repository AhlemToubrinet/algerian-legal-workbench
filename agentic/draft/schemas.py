"""Draft-only schemas. A section of the document is the shared `DraftSection` (agentic/schemas.py)."""
from __future__ import annotations

from pydantic import BaseModel, Field

from ..schemas import DraftSection


class DraftOutline(BaseModel):
    """The planned structure of the document ("outline" step, fast model). Defaults: empty (mock mode)."""
    title: str = ""
    sections: list[DraftSection] = Field(default_factory=list)      # id + title (+ what it must contain)
