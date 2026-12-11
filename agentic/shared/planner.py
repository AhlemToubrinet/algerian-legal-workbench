"""Planner: the legal questions to look up for a document or a brief (fast model, "plan" step).

Same prompt and fallback as Pipeline._plan (agentic/pipeline.py), but async and budgeted:

    plan = await make_plan("document", instruction, text, lang, budget=b, trace=t)
    plan.queries   # 1..max_queries search queries; never empty

If the model fails, returns no query or is out of time, the instruction (or the start of the material)
is used as the only query, so retrieval can still run.
"""
from __future__ import annotations

import asyncio

from gateway import GatewayError, acall

from ..budget import Budget, BudgetExhausted
from ..prompts import PLAN_PROMPT, plan_prompt
from ..schemas import Plan
from ..trace import Trace
from ._common import traced, within


def fallback_plan(instruction: str, material: str, lang: str | None) -> Plan:
    q = (instruction or "").strip() or (material or "")[:300].strip()
    return Plan(queries=[q] if q else [], language=lang, summary=None)


async def make_plan(kind: str, instruction: str, material: str, lang: str | None, *, max_queries: int = 5,
                    budget: Budget | None = None, trace: Trace | None = None, use_llm: bool = True) -> Plan:
    with traced(trace, "plan", kind=kind) as s:
        plan, planned_by = None, "fallback (instruction used as the query)"
        if use_llm:
            try:
                p = await within(acall("plan", PLAN_PROMPT, plan_prompt(kind, instruction, material), Plan),
                                 "plan", budget)
                queries = list(dict.fromkeys(q.strip() for q in p.queries if str(q).strip()))[:max_queries]
                if queries:
                    plan = Plan(queries=queries, summary=p.summary,
                                language=p.language if p.language in ("ar", "fr") else lang)
                    planned_by = "llm"
            except (GatewayError, BudgetExhausted, asyncio.TimeoutError) as e:
                s["fallback_reason"] = f"{type(e).__name__}: {e}"
        plan = plan or fallback_plan(instruction, material, lang)
        s.update({"planned_by": planned_by, "queries": plan.queries, "summary": plan.summary})
        return plan
