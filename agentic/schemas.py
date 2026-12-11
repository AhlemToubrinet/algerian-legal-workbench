"""Shared structured outputs: what the model returns (through gateway.acall) and what the shared
components exchange. Used by Ask, Draft and Check alike; feature-only schemas live in <feature>/schemas.py.

Every field has a default, so each schema validates from {} and works with MODEL=mock (the gateway's
mock mode returns `Schema.model_validate({})`).

Source tags are written "S1", "S2", "S1-R" (the replacement of a repealed S1). The validators accept
"[S1]" or " s1 " and normalise them; whether a tag really exists is checked later, against the
SourcePool (agentic/sources.py), not here.
"""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from gateway import Plan, TextAnswer          # reused, not redefined

__all__ = [
    "Plan", "TextAnswer", "Claim", "ClaimVerdict", "Issue", "VerifyReport", "Finding", "Requirement",
    "DraftSection", "GuardDecision", "ToolCall", "ToolResult", "normalize_tag", "TAG_PATTERN",
]

TAG_PATTERN = re.compile(r"^S\d+(?:-R)?$")


def normalize_tag(tag: str) -> str:
    """«[s3]» -> «S3», « S1-r » -> «S1-R». Anything else is returned stripped (the verifier flags it)."""
    return str(tag).strip().strip("[]").strip().upper()


def _tags(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        v = re.split(r"[,\s]+", v)
    if not isinstance(v, (list, tuple)):
        # ValueError (not TypeError) so pydantic reports a ValidationError and the gateway re-asks the model
        raise ValueError(f"tags must be a list of strings, not {type(v).__name__}")
    out: list[str] = []
    for t in v:
        if not isinstance(t, str):
            raise ValueError(f"a tag must be a string, not {type(t).__name__}")
        t = normalize_tag(t)
        if t and t not in out:
            out.append(t)
    return out


class _Tagged(BaseModel):
    tags: list[str] = Field(default_factory=list, description="source tags, e.g. ['S1', 'S2-R']")

    @field_validator("tags", mode="before")
    @classmethod
    def _norm_tags(cls, v):
        return _tags(v)


# ---------------------------------------------------------------- answer claims and verification
class Claim(_Tagged):
    """One legal statement of a generated text, with the sources it cites."""
    text: str = ""
    quote: str | None = None            # wording quoted from a source between «», if any


Verdict = Literal["supported", "partial", "unsupported", "not_checked"]


class ClaimVerdict(_Tagged):
    """The verifier's judgement on one claim."""
    claim: str = ""
    verdict: Verdict = "not_checked"
    reason: str = ""


IssueKind = Literal[
    "unknown_tag",          # a tag that is not in the source pool
    "no_citation",          # a legal statement with no tag
    "quote_mismatch",       # a «quote» that is not verbatim in the cited source
    "repealed_as_current",  # a repealed article presented as the law in force
    "unsupported_claim",    # the cited source does not say this
    "other",
]


class Issue(BaseModel):
    kind: IssueKind = "other"
    tag: str | None = None
    detail: str = ""


class VerifyReport(BaseModel):
    """Everything the verifier found. `ok` is False when a repair is worth trying."""
    cited: list[str] = Field(default_factory=list)
    verdicts: list[ClaimVerdict] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues and all(v.verdict in ("supported", "not_checked") for v in self.verdicts)


# ---------------------------------------------------------------- check / draft building blocks
FindingLabel = Literal["compliant", "non_compliant", "missing", "to_verify"]


class Finding(_Tagged):
    """One assessment of one clause (or one missing clause) of a user document against the law."""
    clause_id: str = ""                 # e.g. "art-3" / "clause 5"; empty for a missing clause
    clause_text: str = ""               # verbatim from the document (user material, never a legal source)
    requirement: str = ""               # what the law requires, as stated in the cited sources
    label: FindingLabel = "to_verify"
    explanation: str = ""
    suggestion: str = ""                # a proposed correction; the document itself is never modified


class Requirement(_Tagged):
    """A legal point to look up or satisfy (from a document, a brief or a question)."""
    id: str = ""
    text: str = ""                      # the requirement in plain words
    query: str = ""                     # the search query used to find its sources


class DraftSection(_Tagged):
    """One section of a generated document."""
    id: str = ""
    title: str = ""
    content: str = ""


# ---------------------------------------------------------------- guard
GuardCategory = Literal["in_scope", "out_of_scope", "unlawful", "unclear"]


class GuardDecision(BaseModel):
    """Is the request something the workbench should handle? Defaults let mock runs through."""
    allowed: bool = True
    category: GuardCategory = "in_scope"
    language: Literal["ar", "fr"] | None = None
    reason: str = ""


# ---------------------------------------------------------------- backend tools
class ToolCall(BaseModel):
    """A request to run one approved backend tool (validated by agentic/tools before it runs)."""
    tool: str = ""
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    """The structured result of a tool run. `ok` False means `error` says why; nothing was raised."""
    tool: str = ""
    ok: bool = False
    output: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
