"""Workflow state, and the task output (one entry of the challenge's answers.json).

TaskOutput is the public contract (answers.json) and is unchanged.
WorkflowState is what one Ask / Draft / Check run carries from step to step. Its first fields
(kind, request, lang, steps, output) are the original ones, in the original order.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, TypedDict

if TYPE_CHECKING:                                  # no runtime import: state stays dependency-light
    from .budget import Budget
    from .schemas import Plan, VerifyReport
    from .sources import SourcePool
    from .trace import Trace

KIND_TO_FEATURE = {"question": "ask", "document": "check", "brief": "draft"}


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
    # -- original fields (unchanged)
    kind: str                         # question | document | brief  (the task file's vocabulary)
    request: str                      # the question, or the instruction of a document / brief
    lang: str | None = None
    steps: list[dict] = field(default_factory=list)
    output: TaskOutput | None = None

    # -- added for the shared agentic layer
    task_id: str = ""
    material: str = ""                # the document text (check) or the brief (draft); never a legal source
    material_name: str | None = None  # file name of the document, for display only
    plan: "Plan | None" = None
    pool: "SourcePool | None" = None  # sources and their stable tags
    answer: str = ""                  # the generated text, before finalisation (tags not yet linked)
    refused: bool = False
    verification: "VerifyReport | None" = None
    artifacts: dict[str, Any] = field(default_factory=dict)   # intermediate results: clauses, findings, sections, files
    errors: list[dict] = field(default_factory=list)
    trace: "Trace | None" = None      # writes its records into `steps` (agentic/trace.py)
    budget: "Budget | None" = None    # the deadline shared by every step (agentic/budget.py)

    @property
    def feature(self) -> str:
        """ask | check | draft"""
        return KIND_TO_FEATURE.get(self.kind, self.kind)

    @property
    def sources(self) -> list[dict]:
        """The pool's sources ({tag, ev, cv, info, block}), or [] before any retrieval."""
        return self.pool.sources if self.pool is not None else []

    def add_error(self, step: str, error: BaseException | str) -> None:
        """Record a failure without raising: the workflow decides whether it can go on."""
        msg = f"{type(error).__name__}: {error}" if isinstance(error, BaseException) else str(error)
        self.errors.append({"step": step, "error": msg})
