"""Revise: the validated findings -> ONE corrected version of the user's document.

    combine (code)    the original clauses in order, each followed by its proposed correction, then the clauses the
                      law requires that are missing: every correction and proposition in one document
    refine  (model)   one "revise" call (strong): apply the corrections in place, insert the missing clauses where they
                      belong, remove the markers, and fix the structure (title, numbering, order) one last time
    validate (code)   unknown tags removed; the refined text is REJECTED (the combined one is kept) when it altered an
                      article that had no correction; quotes and repealed articles are checked like any answer

    rev = await revise_document(clauses, findings, pool, document, instruction, lang, budget=b, trace=t)
    rev.markdown, rev.title, rev.refined, rev.changes, rev.notes

Rules:
- the original file is never modified: the corrected version is new text (and a new .docx, see check/agent.py);
- only findings that the validation kept as non_compliant / missing WITH a valid source are applied; to_verify ones
  are never applied (they are kept as notes in the code-combined version, and in the report);
- without the model, out of time, or when the model fails or is rejected: the code-combined version is the result.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..budget import Budget
from ..schemas import Finding
from ..shared import write_structured
from ..shared.verifier import deterministic_issues
from ..sources import SourcePool
from ..trace import Trace
from ..verify.citations import TAG_RX, normalize_text
from .clauses import MARKER_RX
from .prompts import MARK_ADD, MARK_FIX, MARK_VERIFY, SYSTEM_REVISE, revise_prompt
from .schemas import Clause, RevisedDocument

REVISE_MIN_S = 20.0          # the refinement is skipped when less time is left (the combined version is still given)
MIN_LINE_CHARS = 12          # shorter lines (a number, «بين:») are not checked for preservation
ACTIONABLE = ("non_compliant", "missing")
TAG_WITH_SPACE_RX = re.compile(r"[ \t]*\[(S\d+(?:-R)?)\]")     # a removed tag takes its leading space with it

TEXT = {
    "ar": {"title": "الوثيقة بعد التصحيح", "fix": "تعديل مقترح", "verify": "يتطلب التحقق",
           "add": "## بنود مقترح إضافتها",
           "combined_note": "(نسخة مجمّعة آليا: التعديلات المقترحة مدرجة بعد البنود المعنية، ولم تُعَد صياغتها.)"},
    "fr": {"title": "Document corrigé", "fix": "Correction proposée", "verify": "À vérifier",
           "add": "## Clauses à ajouter",
           "combined_note": "(Version assemblée automatiquement : les corrections proposées suivent les clauses "
                            "concernées, sans reformulation.)"},
}


@dataclass
class Revision:
    markdown: str                                   # the corrected document (tags [Sx] kept; links added later)
    title: str
    refined: bool                                   # True: written by the model and accepted; False: code-combined
    changes: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # what the validation corrected or why the refinement was rejected
    applied: int = 0                                # corrections and additions included


def actionable(f: Finding) -> bool:
    """A finding the corrected document must apply: a violation or a missing clause, proven by a source."""
    return f.label in ACTIONABLE and bool(f.tags)


def _tags(f: Finding) -> str:
    return " ".join(f"[{t}]" for t in f.tags)


def _fix_text(f: Finding) -> str:
    return (f.suggestion.strip() or f.requirement.strip() or f.explanation.strip())


# ---------------------------------------------------------------- combine (code)
def combine(clauses: list[Clause], findings: list[Finding], lang: str, for_model: bool = False) -> tuple[str, int]:
    """(the document with every correction and proposition inserted, number applied).

    for_model=True: English markers with clause ids, for the "revise" prompt.
    for_model=False: localised labels, readable as is (the fallback corrected version)."""
    h = TEXT[lang if lang in TEXT else "fr"]
    by_clause: dict[str, list[Finding]] = {}
    for f in findings:
        if f.clause_id:
            by_clause.setdefault(f.clause_id, []).append(f)
    missing = [f for f in findings if not f.clause_id and actionable(f) and _fix_text(f)]
    lines, applied = [], 0
    for c in clauses:
        lines.append(c.text)
        for f in by_clause.get(c.id, []):
            if actionable(f) and _fix_text(f):
                applied += 1
                label = f"{MARK_FIX} ({c.id})" if for_model else h["fix"]
                lines.append(f"- **{label}:** {_fix_text(f)} {_tags(f)}".rstrip())
            elif f.label == "to_verify" and (f.explanation.strip() or f.requirement.strip()):
                label = f"{MARK_VERIFY} ({c.id})" if for_model else h["verify"]
                lines.append(f"- **{label}:** {(f.explanation.strip() or f.requirement.strip())}")
        lines.append("")
    if missing:
        lines.append(MARK_ADD if for_model else h["add"])
        for f in missing:
            applied += 1
            lines.append(f"- {_fix_text(f)} {_tags(f)}".rstrip())
    return "\n".join(lines).strip(), applied


# ---------------------------------------------------------------- validate (code)
def _plain(markdown: str) -> str:
    """The text without markdown markers and source tags, normalised for comparison."""
    text = TAG_RX.sub("", markdown or "")
    return normalize_text(re.sub(r"[*_#>`]", " ", text))


def _body_lines(clause: Clause) -> list[str]:
    """The lines of a clause without its leading article marker (renumbering is allowed), normalised."""
    text = MARKER_RX.sub("", clause.text, count=1).lstrip(" :.-–)")
    lines = [normalize_text(l).strip(" .:؛;-–") for l in text.splitlines()]
    return [l for l in lines if len(l) >= MIN_LINE_CHARS]


def preserved(clauses: list[Clause], findings: list[Finding], markdown: str) -> tuple[list[str], list[str]]:
    """(articles altered, other lines altered) among the clauses that had NO correction to apply.
    An article clause (one that starts with a marker) must keep its wording; other lines (title, parties) may be
    re-laid out, so they are only reported."""
    corrected = {f.clause_id for f in findings if actionable(f)}
    plain = _plain(markdown)
    altered_articles, altered_lines = [], []
    for c in clauses:
        if c.id in corrected:
            continue
        lost = [l for l in _body_lines(c) if l not in plain]
        if not lost:
            continue
        if MARKER_RX.match(c.text):
            altered_articles.append(c.id)
        else:
            altered_lines.append(c.id)
    return altered_articles, altered_lines


def drop_unknown_tags(markdown: str, pool: SourcePool) -> tuple[str, list[str]]:
    valid = pool.valid_tags()
    unknown = sorted({t for t in TAG_RX.findall(markdown) if t not in valid})
    if not unknown:
        return markdown, []
    return TAG_WITH_SPACE_RX.sub(lambda m: m.group(0) if m.group(1) in valid else "", markdown), unknown


def validate_revision(markdown: str, clauses: list[Clause], findings: list[Finding], pool: SourcePool,
                      document: str) -> tuple[str | None, list[str]]:
    """(the accepted markdown, or None when it must be rejected; notes)."""
    notes = []
    if not (markdown or "").strip():
        return None, ["the model returned no document"]
    markdown, unknown = drop_unknown_tags(markdown, pool)
    if unknown:
        notes.append(f"dropped unknown tags {unknown}")
    articles, lines = preserved(clauses, findings, markdown)
    if articles:
        return None, notes + [f"articles changed without a correction: {articles}"]
    if lines:
        notes.append(f"lines re-laid out (no correction) in {lines}")
    expected = {t for f in findings if actionable(f) for t in f.tags}
    cited = set(TAG_RX.findall(markdown))
    if expected and not (expected & cited):
        return None, notes + ["no correction is cited: the corrections were not applied"]
    for i in deterministic_issues(markdown, pool, material=document):
        if i.kind != "no_citation":
            notes.append(f"{i.kind}{f' [{i.tag}]' if i.tag else ''}: {i.detail}")
    return markdown, notes


# ---------------------------------------------------------------- the step
def _sources_for(findings: list[Finding], pool: SourcePool) -> str:
    tags = {t.removesuffix("-R") for f in findings if actionable(f) for t in f.tags}
    return pool.prompt_block(sorted(tags)) if tags else ""


async def revise_document(clauses: list[Clause], findings: list[Finding], pool: SourcePool, document: str,
                          instruction: str, lang: str, *, use_llm: bool = True, budget: Budget | None = None,
                          trace: Trace | None = None) -> Revision | None:
    """None when there is nothing to correct (no actionable finding); otherwise always a Revision."""
    if not any(actionable(f) for f in findings):
        if trace is not None:
            trace.skip("revise", reason="nothing to correct (no non-compliant or missing clause with a source)")
        return None
    h = TEXT[lang if lang in TEXT else "fr"]
    combined, applied = combine(clauses, findings, lang)
    fallback = Revision(markdown=f"{h['combined_note']}\n\n{combined}", title=h["title"], refined=False,
                        applied=applied)
    if trace is not None:
        trace.event("combine", corrections=applied)

    if not use_llm:
        fallback.notes.append("no model: code-combined version")
        return fallback
    if budget is not None and not budget.can_afford(REVISE_MIN_S):
        if trace is not None:
            trace.skip("revise", reason=f"not enough time left ({budget.usable():.0f}s): code-combined version")
        fallback.notes.append("not enough time: code-combined version")
        return fallback

    model_view, _ = combine(clauses, findings, lang, for_model=True)
    out = await write_structured("revise", SYSTEM_REVISE,
                                 revise_prompt(instruction, model_view, _sources_for(findings, pool), lang),
                                 RevisedDocument, budget=budget, trace=trace)
    if out is None:
        fallback.notes.append("the refinement failed: code-combined version")
        return fallback
    md, notes = validate_revision(out.markdown, clauses, findings, pool, document)
    if trace is not None:
        trace.event("validate_revision", accepted=md is not None, notes=notes)
    if md is None:
        fallback.notes += notes + ["refinement rejected: code-combined version"]
        return fallback
    return Revision(markdown=md.strip(), title=out.title.strip() or h["title"], refined=True,
                    changes=[c.strip() for c in out.changes if c.strip()], notes=notes, applied=applied)


def embed(revision: Revision, lang: str) -> str:
    """The corrected document as a section of the report: under one «##» heading, its own headings two levels down."""
    head = "## الوثيقة المصححة المقترحة" if lang == "ar" else "## Version corrigée proposée"
    body = re.sub(r"^(#{1,4})(\s)", r"##\1\2", revision.markdown, flags=re.M)
    title = f"### {revision.title}" if revision.refined and revision.title and \
        not body.lstrip().startswith("#") else ""
    return "\n\n".join(p for p in (head, title, body) if p)
