"""Draft tool route: the tools that build a DocumentPlan. Plain Python; NONE of them calls a model.

    plan = create_document("demande_foncier", "Demande d'octroi", "fr")
    sec = add_section(plan, "Objet", 1)
    add_clause(plan, sec, "fe_mode_octroi", {}, ["S1"], valid_tags={"S1", "S2"})
    flag_missing(plan, "superficie", "non précisée dans le brief")
    finalize(plan)

Rules enforced here (not in the prompt):
- every call counts towards MAX_TOTAL_TOOL_CALLS_PER_DRAFT; sections, clauses, free text and missing fields have
  their own caps (tool_config.py); going over raises PlanTooLarge;
- a template that states a legal rule (requires_source) needs at least one valid pool tag, else GroundingError;
  a free-text obligation always needs one;
- a parameter has a value, or is missing with a reason (ClauseParameter); unknown parameters are flagged, never
  guessed: a template parameter the caller does not give is added as missing and recorded with flag_missing.

`library` is {(template_id, lang): entry} from clauses.json (load_library()); `valid_tags` is the pool's tags
(SourcePool.valid_tags()). Both are keyword-only so tests can pass small fakes.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Mapping

from . import tool_config as C
from .schemas_tool import ClauseParameter, ClausePlan, DocumentPlan, MissingField, SectionPlan

TAG_RX = re.compile(r"^\[?(S\d+(?:-R)?)\]?$")
PARAM_RX = re.compile(r"\{(\w+)\}")
NOT_GIVEN = C.MISSING_REASON           # one wording for the stored reason and the rendered one


class DraftPlanError(Exception):
    """Base class: any of these makes the tool route fall back to the prose route (with the reason)."""


class TemplateNotFound(DraftPlanError, KeyError):
    pass


class GroundingError(DraftPlanError, ValueError):
    pass


class PlanTooLarge(DraftPlanError, RuntimeError):
    pass


class IncompletePlan(DraftPlanError, ValueError):
    pass


# ---------------------------------------------------------------- library
@lru_cache(maxsize=4)
def _load(path: str) -> dict:
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    return {(e["template_id"], e["lang"]): e for e in entries}


def load_library(path: Path | str = C.CLAUSES_PATH) -> dict:
    """{(template_id, lang): entry} from clauses.json (cached)."""
    return _load(str(path))


def templates_for(doc_type: str, lang: str, library: Mapping | None = None) -> list[dict]:
    """The library entries usable for a document type, in the library's order."""
    lib = library if library is not None else load_library()
    return [e for (tid, lg), e in lib.items() if lg == lang and doc_type in e.get("doc_types", [])]


def resolve_template(plan: DocumentPlan, template_id: str, library: Mapping | None = None) -> dict:
    """The entry for template_id in the plan's language and document type, or TemplateNotFound."""
    if not template_id or len(template_id) > C.MAX_TEMPLATE_ID_LENGTH:
        raise TemplateNotFound(f"invalid template id {template_id[:80]!r}")
    lib = library if library is not None else load_library()
    entry = lib.get((template_id, plan.language))
    if entry is None:
        raise TemplateNotFound(f"no template {template_id!r} in {plan.language!r}")
    if plan.doc_type not in entry.get("doc_types", []):
        raise TemplateNotFound(f"template {template_id!r} is not for {plan.doc_type!r}")
    return entry


def grounded_tags(source_passage_ids: Iterable[str] | None, valid_tags: Iterable[str] | None) -> list[str]:
    """Normalised tags («[S1]» -> «S1»), de-duplicated, kept only when valid (all kept if valid_tags is None)."""
    valid = set(valid_tags) if valid_tags is not None else None
    out = []
    for raw in source_passage_ids or []:
        m = TAG_RX.match(str(raw).strip())
        if m and m.group(1) not in out and (valid is None or m.group(1) in valid):
            out.append(m.group(1))
    return out


# ---------------------------------------------------------------- helpers
def _count(plan: DocumentPlan) -> None:
    if plan.finalized:
        raise IncompletePlan("the plan is finalized")
    plan.tool_calls += 1
    if plan.tool_calls > C.MAX_TOTAL_TOOL_CALLS_PER_DRAFT:
        raise PlanTooLarge(f"{plan.tool_calls} tool calls > {C.MAX_TOTAL_TOOL_CALLS_PER_DRAFT}")


def _section(plan: DocumentPlan, section_id: str) -> SectionPlan:
    for s in plan.sections:
        if s.id == section_id:
            return s
    raise ValueError(f"unknown section {section_id!r}")


def _check_clause_room(plan: DocumentPlan, section: SectionPlan) -> None:
    if len(section.clauses) >= C.MAX_CLAUSES_PER_SECTION:
        raise PlanTooLarge(f"section {section.id}: more than {C.MAX_CLAUSES_PER_SECTION} clauses")
    if len(plan.clauses()) >= C.MAX_CLAUSES_PER_DOC:
        raise PlanTooLarge(f"more than {C.MAX_CLAUSES_PER_DOC} clauses")


def _next_clause_id(plan: DocumentPlan) -> str:
    return f"c{len(plan.clauses()) + 1}"


def _parameters(plan: DocumentPlan, entry: dict, given) -> list[ClauseParameter]:
    """The template's parameters, in its order: given values kept, everything else missing with a reason."""
    if isinstance(given, Mapping):
        given = [ClauseParameter(k, v) if v not in (None, "") else
                 ClauseParameter(k, None, True, NOT_GIVEN[plan.language]) for k, v in given.items()]
    by_name = {p.name: p for p in (given or [])}
    return [by_name.get(n) or ClauseParameter(n, None, True, NOT_GIVEN[plan.language])
            for n in entry.get("parameters", [])]


# ---------------------------------------------------------------- the tools
def create_document(doc_type: str, title: str, language: str) -> DocumentPlan:
    """A new, empty plan. Raises ValueError for a language other than ar / fr."""
    if language not in ("ar", "fr"):
        raise ValueError(f"language must be 'ar' or 'fr', not {language!r}")
    return DocumentPlan(doc_type=doc_type, title=(title or "").strip(), language=language)


def add_section(plan: DocumentPlan, title: str, position: int | None = None) -> str:
    """Append a section; returns its id. PlanTooLarge past MAX_SECTIONS_PER_DOC."""
    _count(plan)
    if len(plan.sections) >= C.MAX_SECTIONS_PER_DOC:
        raise PlanTooLarge(f"more than {C.MAX_SECTIONS_PER_DOC} sections")
    sid = f"sec{len(plan.sections) + 1}"
    plan.sections.append(SectionPlan(title=(title or "").strip(), position=position or len(plan.sections) + 1, id=sid))
    return sid


def add_clause(plan: DocumentPlan, section_id: str, template_id: str, parameters=None,
               source_passage_ids: list[str] | None = None, cross_references: list[str] | None = None, *,
               library: Mapping | None = None, valid_tags: Iterable[str] | None = None) -> str:
    """A library clause in a section; returns its id.
    TemplateNotFound (unknown / wrong language / wrong document type), GroundingError (requires_source and no valid
    tag), PlanTooLarge (caps). Missing parameters are recorded with flag_missing."""
    _count(plan)
    section = _section(plan, section_id)
    entry = resolve_template(plan, template_id, library)
    tags = grounded_tags(source_passage_ids, valid_tags)
    if entry.get("requires_source") and not tags:
        raise GroundingError(f"template {template_id!r} states a legal rule and cites no valid source")
    _check_clause_room(plan, section)
    params = _parameters(plan, entry, parameters)
    clause = ClausePlan(template_id=template_id, parameters=params, source_passage_ids=tags,
                        cross_references=list(cross_references or []), id=_next_clause_id(plan))
    section.clauses.append(clause)
    for p in params:
        if p.missing:
            flag_missing(plan, p.name, p.missing_reason, section=section_id, template_id=template_id)
    return clause.id


def add_obligation(plan: DocumentPlan, section_id: str, text: str, source_passage_ids: list[str], *,
                   valid_tags: Iterable[str] | None = None) -> str:
    """A free-text obligation (no template fits); returns its id. Always needs a valid source (GroundingError);
    PlanTooLarge past MAX_FREE_TEXT_OBLIGATIONS."""
    _count(plan)
    section = _section(plan, section_id)
    if not (text or "").strip():
        raise ValueError("an obligation needs a text")
    tags = grounded_tags(source_passage_ids, valid_tags)
    if not tags:
        raise GroundingError("a free-text obligation must cite a valid source")
    if plan.free_text_obligations >= C.MAX_FREE_TEXT_OBLIGATIONS:
        raise PlanTooLarge(f"more than {C.MAX_FREE_TEXT_OBLIGATIONS} free-text obligations")
    _check_clause_room(plan, section)
    clause = ClausePlan(template_id=C.OBLIGATION, parameters=[ClauseParameter("text", text.strip())],
                        source_passage_ids=tags, id=_next_clause_id(plan))
    section.clauses.append(clause)
    plan.free_text_obligations += 1
    return clause.id


def flag_missing(plan: DocumentPlan, field: str, reason: str, section: str | None = None,
                 template_id: str | None = None) -> None:
    """Record a fact the brief does not give (shown as a placeholder, never guessed). A field is recorded once.
    PlanTooLarge past MAX_MISSING_FIELDS."""
    _count(plan)
    if any(m.field == field for m in plan.missing_fields):
        return
    if len(plan.missing_fields) >= C.MAX_MISSING_FIELDS:
        raise PlanTooLarge(f"more than {C.MAX_MISSING_FIELDS} missing fields: the brief is unusable")
    plan.missing_fields.append(MissingField(field=field, reason=(reason or "").strip() or NOT_GIVEN[plan.language],
                                            section=section, template_id=template_id))


def set_preamble(plan: DocumentPlan, text: str, source_passage_ids: list[str], *,
                 valid_tags: Iterable[str] | None = None) -> None:
    """A preamble (e.g. «Vu la loi…»); it states law, so it needs a valid source (GroundingError)."""
    _count(plan)
    tags = grounded_tags(source_passage_ids, valid_tags)
    if not tags:
        raise GroundingError("a preamble must cite a valid source")
    plan.preamble, plan.preamble_sources = (text or "").strip(), tags


def add_definition(plan: DocumentPlan, term: str, definition: str) -> None:
    """A defined term of the document (contractual vocabulary, not law)."""
    _count(plan)
    if not (term or "").strip():
        raise ValueError("a definition needs a term")
    plan.definitions[term.strip()] = (definition or "").strip()


def cross_reference(plan: DocumentPlan, from_clause_id: str, to_clause_id: str) -> None:
    """Record that one clause refers to another (KeyError if either does not exist)."""
    _count(plan)
    by_id = {c.id: c for c in plan.clauses()}
    if from_clause_id not in by_id or to_clause_id not in by_id:
        raise KeyError(f"unknown clause in cross reference {from_clause_id!r} -> {to_clause_id!r}")
    if to_clause_id not in by_id[from_clause_id].cross_references:
        by_id[from_clause_id].cross_references.append(to_clause_id)


def add_signature_block(plan: DocumentPlan, parties: list[str] | None = None, *,
                        library: Mapping | None = None) -> str:
    """A signature section with the document type's signature template; returns the section id."""
    template_id = C.SIGNATURE_TEMPLATE.get(plan.doc_type)
    if template_id is None:
        raise TemplateNotFound(f"no signature template for {plan.doc_type!r}")
    sid = add_section(plan, C.SIGNATURE_TITLE[plan.language], len(plan.sections) + 1)
    entry = resolve_template(plan, template_id, library)
    given = {}
    if parties:
        name = "parties" if "parties" in entry.get("parameters", []) else "signataire"
        given[name] = ", ".join(parties)
    add_clause(plan, sid, template_id, given, library=library)
    return sid


def finalize(plan: DocumentPlan, *, library: Mapping | None = None) -> DocumentPlan:
    """Check the plan is complete and freeze it. IncompletePlan: no section, an empty section, or no clause that
    cites the law."""
    if not plan.sections:
        raise IncompletePlan("the plan has no section")
    empty = [s.id for s in plan.sections if not s.clauses]
    if empty:
        raise IncompletePlan(f"empty sections: {', '.join(empty)}")
    if not any(c.source_passage_ids for c in plan.clauses()):
        raise IncompletePlan("no clause cites a source")
    plan.finalized = True
    return plan


def template_params(entry: dict) -> set[str]:
    """The {placeholders} of a template text, without {cite} (library consistency check)."""
    return set(PARAM_RX.findall(entry.get("text", ""))) - {"cite"}
