"""Ask workflow: question -> grounded IRAC answer, every claim tied to a source, or a refusal.
Follows docs «Agent workflow: architecture» section 6 (figure 5) and section 9 (roles):

    guard                        is it a question about Algerian law?            fast model   (stops out_of_scope / unlawful)
 1  plan          LLM            issues, search queries, explicit references     fast model   } run at the same time
 2  search        code           retrieval of the question itself, then of the plan's queries   }
 3  grade         LLM (1 batch)  correct / ambiguous / incorrect + missing aspects   fast model
 4  correct       LLM, once      only if "incorrect": new queries, search, grade again
                                 still "incorrect" -> REFUSAL «pas de source, pas de réponse»
 5  expand+order  code           (amendments, replacements, twins: rag) + best evidence first and last
 6  answer        LLM            IRAC JSON: issue, rules, application, conclusion; each claim with its tags
 7  verify        LLM            supported / partial / unsupported per claim (shared VERIFY_PROMPT)
 8  validate      code           tags exist, quotes verbatim, no repealed article cited as the law in force
 9  repair        LLM, once      rewrite or drop each flagged claim; a rewrite is kept only if it validates;
                                 every claim dropped -> REFUSAL
    finalize      code           markdown (status of the texts from the database), links, table, answers.json

Limits, enforced by code:
- call budget: ASK_MAX_CALLS (default 8) model steps per question, guard included. A step that does not fit is
  skipped and recorded; the answer step always keeps a call. (Schema retries inside the gateway are extra
  provider calls of the same step; the trace records the real count per step.)
- time budget (state.budget, 55 s interactive): optional steps start only if they fit. The time of the first
  search is measured and used to decide whether more searches fit (retrieval is the slow step on a small GPU).
- loops: one correction round, one repair round, never more.

Search language: the queries are in the question's language. The index links each article to its FR/AR twin,
and the source pool holds one language; a search in the other language would add sources the answer cannot
cite in the question's language.

Without the model (use_llm=False) or when the answer step fails: the closest sources, quoted (finalize's
fallback), as before.
"""
from __future__ import annotations

import asyncio
import os
import time

from gateway import GatewayError, acall
from rag.retriever import detect_lang

from ..budget import Budget, BudgetExhausted
from ..prompts import REFUSAL_TEXT, VERIFY_PROMPT, verify_prompt
from ..runtime import Runtime
from ..schemas import Claim, ClaimVerdict, Issue, VerifyReport
from ..shared import finalize, guard, refuse, research
from ..shared._common import traced, within
from ..shared.verifier import _source_texts_for
from ..shared.writer import Written, write_structured
from ..state import WorkflowState
from ..trace import Trace
from . import claims as C
from .prompts import (ASK_PLAN_PROMPT, ASK_REPAIR_PROMPT, CORRECT_PROMPT, GRADE_PROMPT, SYSTEM_ASK, ask_prompt,
                      correct_prompt, grade_prompt, plan_prompt, repair_prompt)
from .schemas import AskAnswer, AskPlan, Grade, RepairPlan

MAX_CALLS = 8               # docs, section 12: Ask budget
EXTRA_QUERIES = 2           # plan / correction queries searched besides the question itself
CAP_FAST = 15.0             # seconds, plan / grade / correct
GRADE_MIN_S = 4.0           # time a step needs to be worth starting
ANSWER_MIN_S = 15.0         # kept free for the answer when deciding on optional steps
ANSWER_START_S = 5.0        # below this, the answer is not started (it could not finish): sources are quoted
VERIFY_MIN_S = 8.0
REPAIR_MIN_S = 8.0          # a claim-level repair is a short JSON (measured: answer 7 s, verify 4 s)
MAX_VERIFY_CLAIMS = 10


class Calls:
    """The call budget of one question: model steps started, against the limit."""

    def __init__(self, limit: int):
        self.limit, self.used, self.steps = limit, 0, []

    def left(self) -> int:
        return self.limit - self.used

    def take(self, step: str, keep: int = 0) -> bool:
        """Start a model step if one call is left after keeping `keep` calls for the steps that must follow."""
        if self.left() - 1 < keep:
            return False
        self.used += 1
        self.steps.append(step)
        return True

    def as_dict(self) -> dict:
        return {"limit": self.limit, "used": self.used, "steps": list(self.steps)}


def max_calls() -> int:
    try:
        return max(1, int(os.environ.get("ASK_MAX_CALLS") or MAX_CALLS))
    except ValueError:
        return MAX_CALLS


def _skip(trace: Trace | None, step: str, reason: str) -> None:
    if trace is not None:
        trace.skip(step, reason=reason)


async def _fast(step: str, name: str, system: str, prompt: str, schema, budget: Budget | None,
                trace: Trace | None):
    """One fast-model call; None (recorded) when it fails or runs out of time: the workflow goes on."""
    with traced(trace, step) as s:
        try:
            out = await within(acall(name, system, prompt, schema), step, budget, cap=CAP_FAST)
            return out
        except (GatewayError, BudgetExhausted, asyncio.TimeoutError) as e:
            s["failed"] = f"{type(e).__name__}: {e}"
            return None


# ---------------------------------------------------------------- 1 plan, 3 grade, 4 correct
async def _plan(question: str, calls: Calls, b: Budget | None, t: Trace | None) -> AskPlan:
    if not calls.take("plan", keep=2):
        _skip(t, "plan", "call budget")
        return AskPlan()
    return await _fast("plan", "plan", ASK_PLAN_PROMPT, plan_prompt(question), AskPlan, b, t) or AskPlan()


async def _grade(state: WorkflowState, question: str, calls: Calls, b: Budget | None, t: Trace | None,
                 step: str = "grade") -> Grade | None:
    """None = not graded (no model, no call or no time left): the workflow goes on, as for «ambiguous»."""
    if not state.sources:                                   # nothing found: no need to ask a model
        with traced(t, step) as s:
            s.update(verdict="incorrect", reason="no source found")
        return Grade(verdict="incorrect", reason="no source found")
    if b is not None and not b.can_afford(GRADE_MIN_S + ANSWER_MIN_S):
        _skip(t, step, "not enough time left")
        return None
    if not calls.take(step, keep=1):
        _skip(t, step, "call budget")
        return None
    g = await _fast(step, "grade", GRADE_PROMPT, grade_prompt(question, C.grade_texts(state.pool)), Grade, b, t)
    if g is not None:
        valid = state.pool.valid_tags()
        g = g.model_copy(update={"relevant": [x for x in g.relevant if x in valid]})
        if t is not None:
            t.event(f"{step}_verdict", verdict=g.verdict, relevant=g.relevant, missing=g.missing[:5])
    return g


# ---------------------------------------------------------------- 7 verify, 8 validate, 9 repair
async def _verify(claims: list[Claim], pool, calls: Calls, b: Budget | None, t: Trace | None) -> list[ClaimVerdict]:
    verdicts = [ClaimVerdict(claim=c.text, tags=c.tags) for c in claims]          # not_checked by default
    if not claims:
        return verdicts
    if b is not None and not b.can_afford(VERIFY_MIN_S):
        _skip(t, "verify", "not enough time left")
        return verdicts
    if not calls.take("verify"):
        _skip(t, "verify", "call budget")
        return verdicts
    numbered = [(C._line(c) if c.quote else c.text, [x for x in c.tags if x in pool])
                for c in claims[:MAX_VERIFY_CLAIMS]]
    texts = _source_texts_for(sorted({x for _, ts in numbered for x in ts}), pool)
    rep = await _fast("verify", "verify", VERIFY_PROMPT, verify_prompt(numbered, texts), VerifyReport, b, t)
    if rep is not None:
        for v in rep.verdicts:                     # the model refers to claims by number
            n = str(v.claim).strip().strip(".")
            i = int(n) - 1 if n.isdigit() else None
            if i is not None and 0 <= i < len(numbered):
                verdicts[i] = verdicts[i].model_copy(update={"verdict": v.verdict, "reason": v.reason})
    return verdicts


def _validate(claims: list[Claim], verdicts: list[ClaimVerdict], pool, t: Trace | None):
    """-> (must_fix numbers, may_fix numbers, problem text per number)."""
    with traced(t, "validate", claims=len(claims)) as s:
        must, may, why = set(), set(), {}
        for n, (c, v) in enumerate(zip(claims, verdicts), 1):
            problems = C.validate(c, pool)
            if v.verdict == "unsupported":
                problems.append(f"the cited sources do not support it ({v.reason})" if v.reason else
                                "the cited sources do not support it")
            if problems:
                must.add(n)
                why[n] = "; ".join(problems)
            elif v.verdict == "partial":
                may.add(n)
                why[n] = f"only partly supported by its sources ({v.reason})" if v.reason else "only partly supported"
        s.update(must_fix=sorted(must), may_fix=sorted(may))
        return must, may, why


async def _repair(question: str, claims: list[Claim], must: set[int], may: set[int], why: dict[int, str], pool,
                  calls: Calls, b: Budget | None, t: Trace | None) -> tuple[list[Claim | None], dict[int, str]]:
    fixes = []
    if not (must or may):
        _skip(t, "repair", "every claim is valid and supported")
    elif not calls.take("repair"):
        _skip(t, "repair", "call budget")
    elif b is not None and not b.can_afford(REPAIR_MIN_S):
        _skip(t, "repair", f"not enough time left ({b.usable():.0f}s)")
    else:
        flagged = [(n, claims[n - 1].text, claims[n - 1].tags, why[n]) for n in sorted(must | may)]
        tags = sorted({x for _, _, ts, _ in flagged for x in ts if x in pool} | set(pool.valid_tags()))
        rp = await write_structured("repair", ASK_REPAIR_PROMPT, repair_prompt(question, flagged,
                                    _source_texts_for(tags, pool)), RepairPlan, budget=b, trace=t)
        fixes = rp.fixes if rp else []
    out, what = C.apply_fixes(claims, fixes, pool, must, may)
    if t is not None and what:
        t.event("repair_result", **{f"claim_{n}": w for n, w in what.items()})
    return out, what


# ---------------------------------------------------------------- the workflow
async def _run(state: WorkflowState, rt: Runtime, *, use_llm: bool, n: int | None) -> dict:
    b, t = state.budget, state.trace
    question = state.request
    calls = Calls(max_calls())
    state.artifacts["calls"] = calls.as_dict()

    # guard
    if use_llm and calls.take("guard", keep=1):
        d = await guard(question, budget=b, trace=t)
        state.lang = state.lang or d.language
        if not d.allowed and d.category in ("out_of_scope", "unlawful"):
            state.artifacts["calls"] = calls.as_dict()
            return await refuse(state, rt, d)
    state.lang = state.lang if state.lang in ("ar", "fr") else detect_lang(question)
    lang = state.lang

    n = n or rt.cfg.n_sources
    state.pool = rt.new_pool(lang)

    # 1 plan + 2 search of the question itself, at the same time
    plan_task = asyncio.ensure_future(_plan(question, calls, b, t)) if use_llm else None
    t0 = time.monotonic()
    try:
        found = await research([question], state.pool, rt, per_query=n, max_new=n, budget=b, trace=t)
    finally:
        plan = (await plan_task) if plan_task is not None else AskPlan()
    search_s = time.monotonic() - t0
    state.artifacts["plan"] = plan.model_dump()
    tried = [question]

    # 2 search: the plan's queries, as many as fit in the time left
    extra = [q for q in dict.fromkeys(plan.queries + plan.refs) if q.strip() and q not in tried][:EXTRA_QUERIES]
    fit = [q for i, q in enumerate(extra) if b is None or b.can_afford((i + 1) * search_s + ANSWER_MIN_S)]
    for q in extra[len(fit):]:
        _skip(t, "retrieve", f"not enough time left for «{q[:60]}» (a search takes ~{search_s:.0f}s)")
    if fit:
        await research(fit, state.pool, rt, per_query=2, max_new=max(1, n // 2), budget=b, trace=t)
        tried += fit
    state.artifacts["retrieval"] = {"confident": found.confident, "best_prob": found.best_prob,
                                    "search_s": round(search_s, 1), "queries": tried}

    if not use_llm:                                       # no model: the closest sources, quoted
        return await finalize(state, rt, Written())

    # 3 grade, 4 correct (once)
    grade = await _grade(state, question, calls, b, t)
    if grade is not None and grade.verdict == "incorrect":
        if b is not None and not b.can_afford(GRADE_MIN_S + search_s + GRADE_MIN_S + ANSWER_MIN_S):
            _skip(t, "correct", "not enough time left")
        elif not calls.take("correct", keep=2):
            _skip(t, "correct", "call budget")
        else:
            new = await _fast("correct", "plan", CORRECT_PROMPT,
                              correct_prompt(question, tried, grade.missing, grade.reason), AskPlan, b, t)
            queries = [q for q in dict.fromkeys(new.queries if new else []) if q.strip() and q not in tried]
            queries = queries[:EXTRA_QUERIES]
            before = len(state.pool)
            if queries:
                await research(queries, state.pool, rt, per_query=n, max_new=n, budget=b, trace=t)
                tried += queries
            if len(state.pool) > before:                  # new evidence: grade again (once)
                grade = await _grade(state, question, calls, b, t, step="grade_again")
            else:                                         # the same evidence would get the same verdict
                _skip(t, "grade_again", "the correction found no new source")
        if grade is not None and grade.verdict == "incorrect":
            state.artifacts.update(calls=calls.as_dict(), grade=grade.model_dump())
            return await finalize(state, rt, Written(answer=REFUSAL_TEXT["no_sources"][lang], refused=True,
                                                     info={"refusal": "no_source", "grade": grade.reason}))
    state.artifacts["grade"] = grade.model_dump() if grade else None
    if not state.sources:
        state.artifacts["calls"] = calls.as_dict()
        return await finalize(state, rt, Written())

    # 5 expand (done by rag when the sources entered the pool) + order
    relevant = grade.relevant if grade else []
    ordered = C.order_evidence(state.sources, relevant)
    prompt = ask_prompt(question, ordered, {"confident": found.confident, "lang": lang}, plan.issues, relevant)
    state.artifacts["prompt"] = prompt                     # kept in the saved result, never in the trace

    # 6 answer
    if b is not None and not b.can_afford(ANSWER_START_S):
        _skip(t, "answer", f"not enough time left ({b.usable():.1f}s): the closest sources are given instead")
        state.artifacts["calls"] = calls.as_dict()
        return await finalize(state, rt, Written(error="out of time before the answer"))
    if not calls.take("answer"):
        _skip(t, "answer", "call budget")
        state.artifacts["calls"] = calls.as_dict()
        return await finalize(state, rt, Written(error="call budget spent before the answer"))
    ans = await write_structured("answer", SYSTEM_ASK, prompt, AskAnswer, budget=b, trace=t)
    if ans is None or ans.empty:
        state.artifacts["calls"] = calls.as_dict()
        return await finalize(state, rt, Written(error="no valid answer from the model" if ans is None
                                                 else "the model returned an empty answer"))
    if ans.refused:
        state.artifacts["calls"] = calls.as_dict()
        return await finalize(state, rt, Written(answer=ans.refusal_reason.strip() or
                                                 REFUSAL_TEXT["no_sources"][lang], refused=True,
                                                 info={"refusal": "model"}))
    ans = C.rebuild(ans, [C.clean_claim(c) for c in ans.claims()])
    claims = ans.claims()

    # 7 verify, 8 validate, 9 repair (once)
    verdicts = await _verify(claims, state.pool, calls, b, t)
    must, may, why = _validate(claims, verdicts, state.pool, t)
    fixed, what = await _repair(question, claims, must, may, why, state.pool, calls, b, t)
    kept = [(c, (verdicts[i] if what.get(i + 1, "").startswith("kept") or (i + 1) not in what else
                 ClaimVerdict(claim=c.text, tags=c.tags, verdict="not_checked", reason="rewritten by the repair")))
            for i, c in enumerate(fixed) if c is not None]
    ans = C.rebuild(ans, fixed)
    state.artifacts.update(calls=calls.as_dict(), claims={
        "count": len(claims), "kept": len(kept), "checks": {str(k): v for k, v in why.items()},
        "repair": {str(k): v for k, v in what.items()}})
    # what is still not fully supported after the repair (dropped and rewritten claims are not listed)
    state.verification = VerifyReport(
        cited=list(dict.fromkeys(x for c, _ in kept for x in c.tags)), verdicts=[v for _, v in kept],
        issues=[Issue(kind="other", detail=f"claim {k}: {why[k]}") for k in sorted(what)
                if what[k].startswith("kept")])

    if not ans.claims():                                   # every claim dropped: no source, no answer
        return await finalize(state, rt, Written(answer=C.HEADINGS[lang]["unverified"], refused=True,
                                                 info={"refusal": "all_claims_dropped"}))
    state.artifacts["answer"] = ans.model_dump()           # the structured answer (web interface, saved result)
    result = await finalize(state, rt, Written(answer=C.render(ans, state.pool, lang)))
    result.update(confident=found.confident, best_prob=found.best_prob)
    return result


async def run(state: WorkflowState, rt: Runtime, *, use_llm: bool = True, n: int | None = None) -> dict:
    """The workflow (_run), plus result["view"]: the answer as the web interface expects it (agentic/ask/view.py)."""
    from . import view
    result = await _run(state, rt, use_llm=use_llm, n=n)
    answer = state.artifacts.get("answer")
    result["view"] = view.build(state.pool, state.lang or "fr", bool(result.get("refused")), answer,
                                fallback=answer is None or bool((result.get("llm") or {}).get("fallback")))
    return result
