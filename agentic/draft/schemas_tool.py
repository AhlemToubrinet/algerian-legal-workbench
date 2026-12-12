"""Draft tool route schemas.

DocumentPlan (dataclasses)  the plan the tools build and the renderer reads. Built only by plan_tools.py.
PlanOut (pydantic)          what the plan builder (one LLM call, "draft.plan" step) returns. Every field has a
                            default, so the gateway's mock mode yields an empty plan (-> prose fallback), never a crash.

source_passage_ids are pool tags («S3», «S2-R»), not database ids: shared.finalize turns the tags into gazette page
links, citations and passage ids. A tag is the only way a clause can point to the law.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from pydantic import BaseModel, Field


# ---------------------------------------------------------------- the plan (built by the tools)
@dataclass
class ClauseParameter:
    """A template parameter. Invariant: either a value (missing False) or no value, missing True and a reason."""
    name: str
    value: str | None = None
    missing: bool = False
    missing_reason: str = ""

    def __post_init__(self):
        has_value = self.value is not None and str(self.value).strip() != ""
        if self.missing:
            if has_value:
                raise ValueError(f"parameter {self.name!r}: missing=True but a value is given")
            if not self.missing_reason.strip():
                raise ValueError(f"parameter {self.name!r}: missing=True needs a reason")
        elif not has_value:
            raise ValueError(f"parameter {self.name!r}: no value; set missing=True with a reason")


@dataclass
class ClausePlan:
    template_id: str
    parameters: list[ClauseParameter] = field(default_factory=list)
    source_passage_ids: list[str] = field(default_factory=list)     # pool tags
    cross_references: list[str] = field(default_factory=list)       # clause ids
    id: str = ""                                                    # "c1", "c2"… set by the tools

    def param(self, name: str) -> ClauseParameter | None:
        return next((p for p in self.parameters if p.name == name), None)


@dataclass
class SectionPlan:
    title: str
    position: int
    clauses: list[ClausePlan] = field(default_factory=list)
    id: str = ""                                                    # "sec1"… set by the tools


@dataclass
class MissingField:
    field: str
    reason: str
    section: str | None = None
    template_id: str | None = None


@dataclass
class DocumentPlan:
    doc_type: str
    title: str
    language: str                                                   # "ar" | "fr"
    sections: list[SectionPlan] = field(default_factory=list)
    missing_fields: list[MissingField] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    preamble: str = ""
    preamble_sources: list[str] = field(default_factory=list)
    definitions: dict[str, str] = field(default_factory=dict)
    rendered: str = ""
    route: str = "tool"
    tool_calls: int = 0                                             # every tool call counts (PlanTooLarge)
    free_text_obligations: int = 0
    grounding_gaps: list[dict] = field(default_factory=list)        # {"template_id", "grounding", "reason"}
    finalized: bool = False

    def clauses(self) -> list[ClausePlan]:
        return [c for s in self.sections for c in s.clauses]

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- the plan builder's output (validated by acall)
class PlanParam(BaseModel):
    name: str = ""
    value: str | None = None
    missing: bool = False
    missing_reason: str = ""


class PlanClause(BaseModel):
    template_id: str = ""
    parameters: list[PlanParam] = Field(default_factory=list)
    source_tags: list[str] = Field(default_factory=list)
    text: str = ""                                  # only for template_id "obligation"


class PlanSection(BaseModel):
    title: str = ""
    clauses: list[PlanClause] = Field(default_factory=list)


class PlanOut(BaseModel):
    title: str = ""
    sections: list[PlanSection] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
