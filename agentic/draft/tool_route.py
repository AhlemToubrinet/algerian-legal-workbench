"""Draft tool route: brief -> document plan (one model call) -> tools (code) -> rendered draft -> verify -> files.

    guard -> classify doc type -> [prose fallback: agent.run, unchanged]
          -> make_plan + research (templates' grounding queries first)            shared agents
          -> "draft.plan" (write_structured -> PlanOut)                              the only drafting model call
          -> execute the plan with plan_tools (no model) -> validate_plan
          -> render (code) -> verify (shared) -> [À VÉRIFIER] on unsupported clauses (code, no LLM repair)
          -> critic (stub; skipped while not implemented) -> finalize (shared) -> make_docx (agent.py)

Same contract as agent.run: run(state, rt, *, use_llm=True) -> dict; graph._feature points "draft" here. Every
decision is a trace step: draft_route {route: tool | prose_fallback | sources_only | refused, reason}; a fallback
after the decision adds a second one (sources_only when too little time is left to restart the prose route).

Follow-up: revise(state, rt, instruction) takes the state of a finished draft, asks the model ("draft.revise",
REVISE_PLAN) for the whole updated plan, re-runs the same tools on the same pool and re-renders; on any failure the
current draft is kept (trace: draft_revise status=applied | kept).

This module composes the shared agents; it does not retrieve, verify or check consistency by itself.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Iterable

from rag.retriever import detect_lang

from ..budget import Budget
from ..runtime import Runtime
from ..shared import finalize, guard, make_plan, refuse, research, verify, write_structured
from ..shared.writer import Written
from ..state import WorkflowState
from . import agent
from . import tool_config as C
from .plan_tools import (DraftPlanError, add_clause, add_obligation, add_section, create_document, finalize as
                         finalize_plan, grounded_tags, load_library, templates_for)
from .prompts_tool import DRAFT_PLAN, REVISE_PLAN, draft_plan_prompt, revise_plan_prompt
from .render import clause_texts, render
from .schemas_tool import ClauseParameter, DocumentPlan, PlanClause, PlanOut, PlanParam, PlanSection

_TAG = re.compile(r"\[S\d+(?:-R)?\]")
_MARKS = re.compile(r"[ً-ْٰـ]")          # Arabic diacritics and tatweel


# ---------------------------------------------------------------- budgets
class LLMCounter:
    """MAX_LLM_CALLS_PER_DRAFT, counted before each model call of this route. A required call over the limit
    ends the tool route (prose fallback); an optional one is skipped with a warning in the trace."""

    def __init__(self, trace, limit: int = C.MAX_LLM_CALLS_PER_DRAFT):
        self.trace, self.limit, self.calls = trace, limit, 0

    def take(self, step: str, *, optional: bool = False) -> bool:
        if self.calls >= self.limit:
            if optional:
                self.trace.skip(step, reason=f"MAX_LLM_CALLS_PER_DRAFT={self.limit} reached", warning=True)
                return False
            raise LLMLimit(f"MAX_LLM_CALLS_PER_DRAFT={self.limit} reached before {step}")
        self.calls += 1
        return True


class LLMLimit(DraftPlanError):
    pass


# ---------------------------------------------------------------- routing
def _clean(text: str) -> str:
    """Lower case, no accents (French), no diacritics or tatweel (Arabic), single spaces. NFKD would split
    Arabic hamza letters, so Arabic is only stripped of its marks."""
    out = []
    for ch in _MARKS.sub("", (text or "").lower()):
        if "؀" <= ch <= "ۿ":
            out.append(ch)
        else:
            out.extend(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", "".join(out))


def _has(text: str, words: Iterable[str]) -> bool:
    """A keyword keeps its own spaces: « cdi» matches a word that starts with cdi, «طلب» matches anywhere."""
    return any(_clean(w) in text for w in words)


def classify_doc_type(instruction: str, brief: str = "") -> str:
    """Document type from keywords (no model): memo / avis / contrat_travail / demande_foncier / unknown.
    The instruction decides an analytical document; contract and land types look at instruction + brief."""
    ins, both = " " + _clean(instruction) + " ", " " + _clean(instruction) + " " + _clean(brief) + " "
    for doc_type, words in C.ANALYTICAL_KEYWORDS.items():
        if _has(ins, words):
            return doc_type
    for doc_type, words in C.CONTRACT_KEYWORDS.items():
        if _has(both, words):
            return doc_type
    if _has(both, C.LAND_KEYWORDS) and _has(both, C.REQUEST_KEYWORDS):
        return "demande_foncier"
    return "unknown"


def route_reason(doc_type: str) -> str | None:
    """None when the tool route builds this type; otherwise the reason for the prose route."""
    if doc_type in C.TOOL_DOC_TYPES:
        return None
    if doc_type in C.UNGROUNDED_DOC_TYPES:
        return f"doc_type={doc_type}, no in-scope templates"
    if doc_type in C.ANALYTICAL_DOC_TYPES:
        return f"doc_type={doc_type}, analytical document"
    return f"doc_type={doc_type}, no templates"


def _route(trace, route: str, reason: str) -> None:
    with trace.step("draft_route", route=route, reason=reason):
        pass


async def _fallback(state: WorkflowState, rt: Runtime, reason: str, use_llm: bool, *, late: bool = False) -> dict:
    """The prose route (agent.run, unchanged), with the reason in the trace. agent.run runs its own guard, plan and
    research (it takes no pool). A late fallback (after research) with less than PROSE_FALLBACK_MIN_S left does not
    restart it: the answer is the closest sources already found, quoted (route sources_only)."""
    if late and state.sources and not state.budget.can_afford(C.PROSE_FALLBACK_MIN_S):
        why = (f"{reason}; {state.budget.remaining():.0f}s left < {C.PROSE_FALLBACK_MIN_S:.0f}s "
               "for the prose route")
        _route(state.trace, "sources_only", why)
        state.artifacts["draft_route"] = {"route": "sources_only", "reason": why}
        return await finalize(state, rt, Written())
    _route(state.trace, "prose_fallback", reason)
    state.artifacts["draft_route"] = {"route": "prose_fallback", "reason": reason}
    return await agent.run(state, rt, use_llm=use_llm)


# ---------------------------------------------------------------- plan execution (tools, no model)
def research_queries(templates: Iterable[dict], plan_queries: Iterable[str],
                     limit: int = C.MAX_RESEARCH_QUERIES) -> list[str]:
    """The templates' grounding queries first (deduplicated), then the planner's, at most `limit`."""
    out: list[str] = []
    for q in [q for e in templates for q in e.get("grounding_queries", [])] + list(plan_queries or []):
        q = (q or "").strip()
        if q and q not in out:
            out.append(q)
    return out[:limit]


def _cite_as(tags: list[str], pool) -> list[str]:
    """Each tag replaced by the tag of the wording in force (a repealed article -> its «Sx-R» replacement)."""
    out = []
    for t in tags:
        a = pool.applicable(t) if pool is not None else None
        tag = a.tag if a is not None else t
        if tag not in out:
            out.append(tag)
    return out


def _params(clause, entry: dict, lang: str) -> list[ClauseParameter]:
    """PlanParam -> ClauseParameter, enforcing the invariant (no value -> missing with a reason). Parameters the
    template does not have are dropped; the template's own missing ones are added by add_clause."""
    allowed, out = set(entry.get("parameters", [])), []
    for p in clause.parameters:
        if p.name not in allowed or any(o.name == p.name for o in out):
            continue
        value = None if p.value is None else str(p.value).strip()
        if p.missing or not value:
            out.append(ClauseParameter(p.name, None, True, p.missing_reason.strip() or C.MISSING_REASON[lang]))
        else:
            out.append(ClauseParameter(p.name, value))
    return out


def execute_plan(out: PlanOut, doc_type: str, lang: str, pool, library: dict | None = None) -> DocumentPlan:
    """Run the tools for every section and clause of the model's plan. Raises a DraftPlanError
    (TemplateNotFound, GroundingError, PlanTooLarge, IncompletePlan) on the first problem."""
    lib = library if library is not None else load_library()
    valid = set(pool.valid_tags()) if pool is not None else None
    plan = create_document(doc_type, out.title, lang)
    plan.assumptions = [a.strip() for a in out.assumptions if a and a.strip()]
    for i, sec in enumerate(out.sections, 1):
        sid = add_section(plan, sec.title, i)
        for c in sec.clauses:
            tags = _cite_as(grounded_tags(c.source_tags, valid), pool)
            if c.template_id == C.OBLIGATION:
                add_obligation(plan, sid, c.text, tags, valid_tags=valid)
                continue
            entry = lib.get((c.template_id, lang)) or {}
            add_clause(plan, sid, c.template_id, _params(c, entry, lang), tags, library=lib, valid_tags=valid)
            if entry.get("todo"):
                plan.grounding_gaps.append({"template_id": c.template_id, "grounding": "none_in_scope",
                                            "reason": entry["todo"]})
    return finalize_plan(plan, library=lib)


def validate_plan(plan: DocumentPlan, pool, library: dict | None = None) -> list[str]:
    """Problems that send the draft to the prose route (empty list: the plan is usable)."""
    lib = library if library is not None else load_library()
    valid = set(pool.valid_tags()) if pool is not None else set()
    problems = []
    if not plan.sections:
        problems.append("no section")
    problems += [f"empty section {s.id}" for s in plan.sections if not s.clauses]
    legal = [c for c in plan.clauses()
             if c.template_id == C.OBLIGATION or (lib.get((c.template_id, plan.language)) or {}).get("requires_source")]
    if not any(c.source_passage_ids for c in legal):
        problems.append("no grounded legal clause")
    unknown = sorted({t for c in plan.clauses() for t in c.source_passage_ids if t not in valid})
    if unknown:
        problems.append(f"tags not in the pool: {', '.join(unknown)}")
    if len(plan.missing_fields) > C.MAX_MISSING_FIELDS:
        problems.append(f"{len(plan.missing_fields)} missing fields > {C.MAX_MISSING_FIELDS}")
    return problems


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", _TAG.sub("", text or "")).strip(" .،").lower()


def unsupported_clauses(report, texts: dict[str, str]) -> list[str]:
    """Clause ids whose text contains a sentence that verify judged unsupported. verify works per sentence, not per
    fact (see docs/DRAFT_ROUTE.md, Known limitations): the match is on the sentence text."""
    bad = []
    for v in getattr(report, "verdicts", None) or []:
        if v.verdict != "unsupported":
            continue
        claim = _plain(v.claim)
        if len(claim) < 12:
            continue
        for cid, text in texts.items():
            body = _plain(text)
            if cid not in bad and body and (claim in body or (len(body) >= 12 and body in claim)):
                bad.append(cid)
    return bad


async def _critic(state: WorkflowState, rt: Runtime) -> None:
    from ..shared import critic
    try:
        await critic.run(state, rt, budget=state.budget, trace=state.trace)
    except NotImplementedError:
        state.trace.skip("critic", reason="not implemented")


# ---------------------------------------------------------------- the route
async def run(state: WorkflowState, rt: Runtime, *, use_llm: bool = True) -> dict:
    """The route (see the module docstring). The result also carries `view`, the draft as the web interface
    reads it (agentic/draft/view.py), whichever route answered."""
    return _with_view(state, await _run(state, rt, use_llm=use_llm))


def _with_view(state: WorkflowState, result: dict) -> dict:
    from . import view
    try:
        result["view"] = view.from_state(state, result)
    except Exception as e:                    # the view is for display: never lose the draft over it
        state.add_error("draft_view", e)
        result["view"] = {"refused": True, "message": result.get("answer", ""), "articles": []}
    return result


def draft_budget(state: WorkflowState) -> Budget:
    """The draft's own budget: at least C.DRAFT_TIME_BUDGET_S from the start of the request (the interactive budget
    is sized for Ask; see tool_config.py). An unlimited or larger budget is kept as it is."""
    b = state.budget
    if b is None or b.unlimited:
        return b
    if C.DRAFT_TIME_BUDGET_S is None:              # the default: no time limit, like Check
        return Budget.no_deadline()
    if b.total >= C.DRAFT_TIME_BUDGET_S:
        return b
    return Budget(max(1.0, C.DRAFT_TIME_BUDGET_S - b.elapsed()))


def query_limit(budget: Budget) -> int:
    """How many searches fit and still leave C.PLAN_RESERVE_S for draft.plan and verify (at least
    C.MIN_RESEARCH_QUERIES, at most C.MAX_RESEARCH_QUERIES). Searches cannot be stopped once started."""
    if budget is None or budget.unlimited:
        return C.MAX_RESEARCH_QUERIES
    n = int((budget.usable() - C.PLAN_RESERVE_S) // C.SECONDS_PER_QUERY)
    return max(C.MIN_RESEARCH_QUERIES, min(C.MAX_RESEARCH_QUERIES, n))


def plan_cap(budget: Budget) -> float:
    """The cap of the draft.plan / draft.revise model call: in effect none (one day) when the draft has no time
    limit. Not None: shared within() turns None into CAPS["plan"], 15 s."""
    return NO_CAP_S if budget is None or budget.unlimited else C.DRAFT_PLAN_CAP_S


NO_CAP_S = 24 * 3600.0


async def _run(state: WorkflowState, rt: Runtime, *, use_llm: bool = True) -> dict:
    state.budget = draft_budget(state)
    b, t, cfg = state.budget, state.trace, rt.cfg
    brief, instruction = state.material or "", state.request or ""
    llm = LLMCounter(t)

    if use_llm:
        llm.take("guard")
        d = await guard(instruction, material=brief, budget=b, trace=t)
        state.lang = state.lang or d.language
        if not d.allowed and d.category in ("out_of_scope", "unlawful"):
            _route(t, "refused", f"guard: {d.category}")
            state.artifacts["draft_route"] = {"route": "refused", "reason": f"guard: {d.category}"}
            return await refuse(state, rt, d)
    state.lang = state.lang if state.lang in ("ar", "fr") else detect_lang(instruction or brief[:2000])

    doc_type = classify_doc_type(instruction, brief)
    state.artifacts["doc_type"] = doc_type
    if not use_llm:
        return await _fallback(state, rt, "use_llm=False", use_llm)
    reason = route_reason(doc_type)
    if reason:
        return await _fallback(state, rt, reason, use_llm)
    _route(t, "tool", f"doc_type={doc_type}")
    state.artifacts["draft_route"] = {"route": "tool", "reason": f"doc_type={doc_type}"}

    library = load_library()
    templates = templates_for(doc_type, state.lang, library)
    try:
        llm.take("plan")
        state.plan = await make_plan("brief", instruction, brief, state.lang, max_queries=cfg.max_queries,
                                     budget=b, trace=t, use_llm=True)
        state.pool = rt.new_pool(state.lang)
        limit = query_limit(b)
        t.event("draft_research", queries=limit, seconds_left=round(b.remaining(), 1))
        await research(research_queries(templates, state.plan.queries, limit), state.pool, rt,
                       per_query=cfg.per_query, max_new=C.MAX_POOL_SOURCES, budget=b, trace=t)
        if not state.sources:
            return await finalize(state, rt, Written())

        llm.take("draft.plan")
        out = await write_structured("draft.plan", DRAFT_PLAN,
                                     draft_plan_prompt(instruction, brief, templates, state.pool.prompt_block(),
                                                       state.lang), PlanOut, budget=b, trace=t,
                                     cap=plan_cap(b))
        if out is None or not out.sections:
            return await _fallback(state, rt, "plan builder returned no plan", use_llm, late=True)
        plan = execute_plan(out, doc_type, state.lang, state.pool, library)
    except DraftPlanError as e:
        return await _fallback(state, rt, f"{type(e).__name__}: {e}", use_llm, late=True)
    except Exception as e:                    # never lose the draft: any other failure goes to the prose route
        return await _fallback(state, rt, f"error in tool route: {type(e).__name__}: {e}", use_llm, late=True)

    t.event("draft_tools", tool_calls=plan.tool_calls, sections=len(plan.sections), clauses=len(plan.clauses()),
            missing=len(plan.missing_fields), llm_calls=llm.calls)
    for g in plan.grounding_gaps:
        t.event("grounding", template_id=g["template_id"], grounding=g["grounding"], reason=g["reason"])
    problems = validate_plan(plan, state.pool, library)
    if problems:
        return await _fallback(state, rt, "invalid plan: " + "; ".join(problems), use_llm, late=True)
    return await _finish(state, rt, plan, library, llm)


async def _finish(state: WorkflowState, rt: Runtime, plan: DocumentPlan, library: dict, llm: LLMCounter) -> dict:
    """A usable plan -> render -> verify -> [À VÉRIFIER] marks -> critic -> finalize -> .docx (shared by run and
    revise)."""
    b, t, brief = state.budget, state.trace, state.material or ""
    state.artifacts["outline"] = {"title": plan.title, "sections": [            # make_docx (agent.py) reads the title
        {"id": s.id, "title": s.title, "content": ""} for s in plan.sections]}
    rendered = render(plan, state.pool, state.lang, library=library)
    semantic = b.can_afford(C.VERIFY_MIN_S) and llm.take("verify", optional=True)
    state.verification = await verify(rendered, state.pool, material=brief, semantic=semantic, budget=b, trace=t)
    bad = unsupported_clauses(state.verification, clause_texts(plan, library))
    if bad:                                                   # no LLM repair: code marks the clause, never rewrites
        rendered = render(plan, state.pool, state.lang, library=library, unverified=bad)
        t.event("mark_unverified", clauses=bad)
    state.artifacts["rendered"] = rendered
    state.artifacts["document_plan"] = plan.to_dict()

    await _critic(state, rt)
    result = await finalize(state, rt, Written(answer=rendered))
    if not result["refused"]:
        await agent.make_docx(state, rt, result["final_markdown"])
        result["artifacts"] = state.artifacts
    return result


# ---------------------------------------------------------------- follow-up: revise a finished draft
def plan_to_out(plan: dict) -> PlanOut:
    """A DocumentPlan (as to_dict) back in the plan builder's schema, so the model revises what it wrote."""
    sections = []
    for s in plan.get("sections", []):
        clauses = []
        for c in s.get("clauses", []):
            params, tags = c.get("parameters", []), list(c.get("source_passage_ids", []))
            if c.get("template_id") == C.OBLIGATION:
                text = next((p.get("value") or "" for p in params if p.get("name") == "text"), "")
                clauses.append(PlanClause(template_id=C.OBLIGATION, source_tags=tags, text=text))
            else:
                clauses.append(PlanClause(template_id=c.get("template_id", ""), source_tags=tags, parameters=[
                    PlanParam(name=p["name"], value=p.get("value"), missing=bool(p.get("missing")),
                              missing_reason=p.get("missing_reason", "")) for p in params]))
        sections.append(PlanSection(title=s.get("title", ""), clauses=clauses))
    return PlanOut(title=plan.get("title", ""), sections=sections, assumptions=list(plan.get("assumptions", [])))


def _clause_key(c: PlanClause) -> tuple:
    """What makes a clause "the same clause": template, given values and free text (not its tags)."""
    given = tuple(sorted((p.name, str(p.value).strip()) for p in c.parameters
                         if p.value is not None and str(p.value).strip()))
    return c.template_id, given, (c.text or "").strip()


def enforce_revision(old: PlanOut, new: PlanOut) -> tuple[PlanOut, dict]:
    """Code-side checks on the model's revision (the prompt asks; code makes sure):
    rule 6, a parameter with a value is not missing; rule 7, a clause left unchanged keeps every source tag it had
    (tags the model dropped from it are put back). Returns the plan and what changed, by template id."""
    for s in new.sections:
        for c in s.clauses:
            for p in c.parameters:
                if p.value is not None and str(p.value).strip():
                    p.missing, p.missing_reason = False, ""
    before: dict[tuple, list[PlanClause]] = {}
    for s in old.sections:
        for c in s.clauses:
            before.setdefault(_clause_key(c), []).append(c)
    added, restored, kept = [], 0, 0
    for s in new.sections:
        for c in s.clauses:
            same = before.get(_clause_key(c))
            if not same:
                added.append(c.template_id)
                continue
            o, kept = same.pop(0), kept + 1
            lost = [t for t in o.source_tags                      # «S2» and «S2-R» are the same source here:
                    if t not in c.source_tags and t.removesuffix("-R") not in c.source_tags]   # _cite_as maps one to the other
            if lost:
                c.source_tags = list(o.source_tags) + [t for t in c.source_tags if t not in o.source_tags]
                restored += len(lost)
    removed = [c.template_id for cs in before.values() for c in cs]
    changed = sorted({t for t in added if t in removed})
    diff = {"kept": kept, "changed": changed,
            "added": [t for t in added if t not in changed], "removed": [t for t in removed if t not in changed],
            "tags_restored": restored,
            "sections_before": [s.title for s in old.sections], "sections_after": [s.title for s in new.sections],
            "new_assumptions": [a for a in new.assumptions if a not in old.assumptions]}
    return new, diff


async def _keep(state: WorkflowState, rt: Runtime, reason: str, **extra) -> dict:
    """A revision that failed or changed nothing: the current draft is kept as it is (never a prose restart, which
    would throw the user's draft away)."""
    state.trace.event("draft_revise", status="kept", reason=reason, **extra)
    state.artifacts.setdefault("revisions", []).append({"status": "kept", "reason": reason, **extra})
    return await finalize(state, rt, Written(answer=state.artifacts["rendered"]))


async def revise(state: WorkflowState, rt: Runtime, instruction: str, *, use_llm: bool = True) -> dict:
    """See _revise; the result carries `view` as in run()."""
    return _with_view(state, await _revise(state, rt, instruction, use_llm=use_llm))


async def _revise(state: WorkflowState, rt: Runtime, instruction: str, *, use_llm: bool = True) -> dict:
    """Follow-up instruction on a draft this route produced ("add a confidentiality clause", "the area is 8 000 m²").

    One model call ("draft.revise", REVISE_PLAN) returns the WHOLE updated plan; code checks it (enforce_revision),
    runs the same tools on the same pool (no new research) and the same validation, then render -> verify -> finalize
    -> .docx as in run(). If anything fails the current draft is kept and the reason is in the trace
    (draft_revise status=kept). `state` is the WorkflowState of the finished run (document_plan, pool, rendered)."""
    prev = state.artifacts.get("document_plan")
    if not prev or state.pool is None or not state.artifacts.get("rendered"):
        raise ValueError("revise() needs the state of a finished tool-route draft (document_plan, pool, rendered)")
    state.budget = draft_budget(state)                # no time limit by default, as in run()
    b, t = state.budget, state.trace
    lang = prev.get("language") or state.lang
    doc_type = prev.get("doc_type") or state.artifacts.get("doc_type", "unknown")
    library = load_library()
    templates = templates_for(doc_type, lang, library)
    old = plan_to_out(prev)
    if not use_llm:
        return await _keep(state, rt, "use_llm=False")
    llm = LLMCounter(t)
    try:
        llm.take("draft.revise")
        current = json.dumps(old.model_dump(), ensure_ascii=False, indent=1)
        new = await write_structured("draft.revise", REVISE_PLAN,
                                     revise_plan_prompt(current, instruction, templates, state.pool.prompt_block(),
                                                        lang), PlanOut, budget=b, trace=t, cap=plan_cap(b))
        if new is None or not new.sections:
            return await _keep(state, rt, "revision returned no plan")
        new, diff = enforce_revision(old, new)
        if not (diff["changed"] or diff["added"] or diff["removed"]) and new.title == old.title \
                and diff["sections_before"] == diff["sections_after"]:
            return await _keep(state, rt, "no change", new_assumptions=diff["new_assumptions"])
        plan = execute_plan(new, doc_type, lang, state.pool, library)
    except DraftPlanError as e:
        return await _keep(state, rt, f"{type(e).__name__}: {e}")
    except Exception as e:                    # never lose the current draft
        return await _keep(state, rt, f"error in revision: {type(e).__name__}: {e}")
    problems = validate_plan(plan, state.pool, library)
    if problems:
        return await _keep(state, rt, "invalid plan: " + "; ".join(problems))
    t.event("draft_revise", status="applied", **diff)
    state.artifacts.setdefault("revisions", []).append({"status": "applied", "instruction": instruction[:500], **diff})
    return await _finish(state, rt, plan, library, llm)
