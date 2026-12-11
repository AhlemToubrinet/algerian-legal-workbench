"""Workflow state, and the task output (one entry of the challenge's answers.json)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import TypedDict


class Citation(TypedDict):
    text: str
    article: str


@dataclass
class TaskOutput:
    id: str
    answer: str
    refused: bool
    citations: list[Citation] = field(default_factory=list)
    passages: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class WorkflowState:
    kind: str                         # question | document | brief
    request: str
    lang: str | None = None
    steps: list[dict] = field(default_factory=list)
    output: TaskOutput | None = None
