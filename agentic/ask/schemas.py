"""Ask-only schemas (the shared Claim / ClaimVerdict / VerifyReport live in agentic/schemas.py).

One model per LLM role of the Ask workflow (docs: agent-workflow-architecture, section 6 and 9):

    AskPlan     planner     issues, search queries, explicit references
    Grade       grader      correct / ambiguous / incorrect, with the missing aspects
    AskAnswer   writer      an IRAC answer whose every statement is a Claim with its source tags
    RepairPlan  repairer    for each flagged claim: a rewrite or "drop"

The correction step (reformulated queries) reuses AskPlan.

Every field has a default, so each schema validates from {} (MODEL=mock). The defaults are chosen so a
mock run goes through without inventing anything: no extra query, grade "ambiguous" (proceed, not
"correct"), an empty answer (finalize then quotes the sources), no fix (flagged claims are dropped).
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ..schemas import Claim, _tags

__all__ = ["AskPlan", "Grade", "AskAnswer", "ClaimFix", "RepairPlan", "GradeVerdict"]


def _strings(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, (list, tuple)):
        raise ValueError(f"expected a list of strings, not {type(v).__name__}")
    return [str(x).strip() for x in v if str(x).strip()]


class AskPlan(BaseModel):
    """Planner (and corrector) output: what to look up for the question."""
    issues: list[str] = Field(default_factory=list, description="the legal issues the question raises")
    queries: list[str] = Field(default_factory=list, description="short search queries, question's language")
    refs: list[str] = Field(default_factory=list, description="texts / articles the question names explicitly")

    @field_validator("issues", "queries", "refs", mode="before")
    @classmethod
    def _norm(cls, v):
        return _strings(v)


GradeVerdict = Literal["correct", "ambiguous", "incorrect"]


class Grade(BaseModel):
    """Grader output: is the evidence good enough to answer?"""
    verdict: GradeVerdict = "ambiguous"
    relevant: list[str] = Field(default_factory=list, description="tags of the sources that help, best first")
    missing: list[str] = Field(default_factory=list, description="aspects of the question no source covers")
    reason: str = ""

    @field_validator("relevant", mode="before")
    @classmethod
    def _norm_relevant(cls, v):
        return _tags(v)

    @field_validator("missing", mode="before")
    @classmethod
    def _norm_missing(cls, v):
        return _strings(v)

    @field_validator("verdict", mode="before")
    @classmethod
    def _norm_verdict(cls, v):
        return str(v).strip().lower() if v is not None else "ambiguous"


class AskAnswer(BaseModel):
    """Writer output, IRAC: Issue, Rules, Application, Conclusion. Every statement is a Claim with its tags;
    the markdown shown to the user is rendered from this by code (agentic/ask/render.py)."""
    refused: bool = False
    refusal_reason: str = ""
    issue: str = ""                                    # the legal question, reformulated (not a legal claim)
    rules: list[Claim] = Field(default_factory=list)   # what the sources say: one rule per claim
    application: list[Claim] = Field(default_factory=list)   # the rules applied to the question
    conclusion: Claim | None = None                    # the direct answer

    def claims(self) -> list[Claim]:
        """All claims, in a fixed order (conclusion first): claim numbers in verify / repair refer to it."""
        return ([self.conclusion] if self.conclusion and self.conclusion.text.strip() else []) + \
            [c for c in self.rules + self.application if c.text.strip()]

    @property
    def empty(self) -> bool:
        return not self.refused and not self.claims()


class ClaimFix(BaseModel):
    """Repairer output for one claim: a corrected claim, or "drop"."""
    claim: str = ""                                    # the claim number, as given in the repair prompt
    action: Literal["rewrite", "drop"] = "drop"
    text: str = ""
    tags: list[str] = Field(default_factory=list)
    quote: str | None = None

    @field_validator("tags", mode="before")
    @classmethod
    def _norm_tags(cls, v):
        return _tags(v)

    @field_validator("action", mode="before")
    @classmethod
    def _norm_action(cls, v):
        return str(v).strip().lower() if v is not None else "drop"


class RepairPlan(BaseModel):
    fixes: list[ClaimFix] = Field(default_factory=list)
