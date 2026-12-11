"""Guard: is the request something the workbench should handle (Algerian law, lawful, clear)?

    decision = await guard(request, material=doc_text, budget=b, trace=t)
    if not decision.allowed: ...refuse with decision.reason...

Deterministic first (empty request -> unclear, no model call), then one fast-model call ("guard" step).
If the model is unavailable or out of time, the guard FAILS OPEN (allowed, category in_scope, reason says
so): the grounding rules of the writer still refuse unsupported answers, and a task is never lost because
the screening call failed. The language is always filled (from the model, else detect_lang).
"""
from __future__ import annotations

import asyncio

from gateway import GatewayError, acall
from rag.retriever import detect_lang

from ..budget import Budget, BudgetExhausted
from ..prompts import GUARD_PROMPT, guard_prompt
from ..schemas import GuardDecision
from ..trace import Trace
from ._common import traced, within


async def guard(request: str, material: str | None = None, *, budget: Budget | None = None,
                trace: Trace | None = None, use_llm: bool = True) -> GuardDecision:
    text = (request or "").strip()
    lang = detect_lang(text or (material or "")[:2000]) if (text or material) else None
    with traced(trace, "guard") as s:
        if not text and not (material or "").strip():
            d = GuardDecision(allowed=False, category="unclear", language=lang, reason="empty request")
        elif not use_llm:
            d = GuardDecision(allowed=True, category="in_scope", language=lang, reason="not screened (no model)")
        else:
            try:
                d = await within(acall("guard", GUARD_PROMPT, guard_prompt(text, material), GuardDecision),
                                 "guard", budget)
            except (GatewayError, BudgetExhausted, asyncio.TimeoutError) as e:
                d = GuardDecision(allowed=True, category="in_scope", language=lang,
                                  reason=f"not screened ({type(e).__name__})")
                s["fail_open"] = True
            if d.category != "in_scope":          # keep the two fields consistent whatever the model said
                d = d.model_copy(update={"allowed": False})
            if d.language is None:
                d = d.model_copy(update={"language": lang})
        s.update({"allowed": d.allowed, "category": d.category, "language": d.language})
    return d
