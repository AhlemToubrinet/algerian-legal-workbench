"""Tool-side types: a tool's specification, its execution context, and the argument models of each tool.

The request/result pair exchanged with workflows and the model is shared and lives in agentic/schemas.py
(ToolCall, ToolResult); it is re-exported here for convenience, not redefined.

Argument models forbid unknown fields (extra="forbid"): a model inventing an argument is rejected, not ignored.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..schemas import ToolCall, ToolResult

__all__ = ["ToolCall", "ToolResult", "ToolSpec", "ToolContext", "ToolArgs", "CreateDocxArgs", "SaveReportArgs",
           "ReadDocumentArgs", "safe_filename"]

MAX_TEXT_CHARS = 2_000_000
NAME_RX = re.compile(r"[^\w\u0600-\u06FF.\- ]+")


def safe_filename(name: str, default: str = "document") -> str:
    """A bare file name: no folder, no «..», no control or shell characters; Arabic letters kept."""
    base = Path(str(name or "")).name                    # drops any folder part, «../», «C:\…»
    base = NAME_RX.sub("_", base).strip(" ._")
    base = re.sub(r"\.{2,}", ".", base)
    return (base or default)[:120]


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateDocxArgs(ToolArgs):
    """Write a Word document from markdown (headings «#», bullets «- », paragraphs)."""
    title: str = Field("", max_length=300)
    markdown: str = Field(..., min_length=1, max_length=MAX_TEXT_CHARS)
    lang: Literal["ar", "fr"] = "fr"
    filename: str = Field("document", max_length=200)

    @field_validator("filename")
    @classmethod
    def _name(cls, v):
        return safe_filename(v, "document")


class SaveReportArgs(ToolArgs):
    """Save a generated report (markdown or JSON) for download."""
    content: str = Field(..., min_length=1, max_length=MAX_TEXT_CHARS)
    format: Literal["md", "json"] = "md"
    filename: str = Field("report", max_length=200)

    @field_validator("filename")
    @classmethod
    def _name(cls, v):
        return safe_filename(v, "report")


class ReadDocumentArgs(ToolArgs):
    """Read a user document (PDF, DOCX, TXT) that is inside an allowed folder."""
    path: str = Field(..., min_length=1, max_length=1000)


@dataclass(frozen=True)
class ToolContext:
    """Where tools may write and read. Set by the workflow, never by the model.

    out_dir     generated files go to out_dir/<tool folder>/ (default: outputs/)
    read_roots  folders a document may be read from (e.g. the task file's folder, the upload folder)
    """
    out_dir: Path
    read_roots: tuple[Path, ...] = ()

    @classmethod
    def default(cls, read_roots: tuple[Path, ...] | list[Path] = ()) -> "ToolContext":
        from rag.settings import Settings
        return cls(out_dir=Settings.from_env().out_dir, read_roots=tuple(Path(p) for p in read_roots))


@dataclass(frozen=True)
class ToolSpec:
    """An approved tool. `func(args, ctx) -> dict` is plain deterministic Python, run in a worker thread."""
    name: str
    description: str
    args: type[ToolArgs]
    func: Callable[[Any, ToolContext], dict]
    writes_files: bool = False
    tags: tuple[str, ...] = field(default=())
