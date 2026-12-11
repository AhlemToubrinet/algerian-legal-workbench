"""Ask workflow: question -> grounded answer. Owner: Ahlem (shared layer + Ask).

    guard -> research (RAG via runtime, into the SourcePool) -> write ("answer", strong model)
          -> verify (deterministic + claim support) -> repair (once, if needed and affordable) -> finalize

Composition choices (change them here, not in agentic/shared):
- the guard stops only «out_of_scope» and «unlawful» requests; «unclear» goes on (retrieval and the
  writer's refusal rule decide), so a vague but legal question is not refused by a classifier;
- n sources = settings.n_sources (4), the same as Pipeline.ask before;
- the semantic check and the repair run only when the budget can afford them;
- without the model (use_llm=False: the batch is out of time), the answer is the closest sources, quoted.
"""
from __future__ import annotations

from rag.retriever import detect_lang

from ..runtime import Runtime
from ..shared import finalize, guard, refuse, repair, research, verify, write
from ..shared.writer import Written
from ..state import WorkflowState
from .prompts import SYSTEM_ASK, ask_prompt

VERIFY_MIN_S = 8.0          # a semantic check needs about this much time left


async def run(state: WorkflowState, rt: Runtime, *, use_llm: bool = True, n: int | None = None) -> dict:
    b, t = state.budget, state.trace
    question = state.request

    if use_llm:
        d = await guard(question, budget=b, trace=t)
        state.lang = state.lang or d.language
        if not d.allowed and d.category in ("out_of_scope", "unlawful"):
            return await refuse(state, rt, d)
    state.lang = state.lang if state.lang in ("ar", "fr") else detect_lang(question)

    n = n or rt.cfg.n_sources
    state.pool = rt.new_pool(state.lang)
    found = await research([question], state.pool, rt, per_query=n, max_new=n, budget=b, trace=t)
    state.artifacts["retrieval"] = {"confident": found.confident, "best_prob": found.best_prob}
    if not use_llm or not state.sources:
        return await finalize(state, rt, Written())          # fallback answer / refusal when nothing found

    prompt = ask_prompt(question, state.sources, {"confident": found.confident, "lang": state.lang})
    state.artifacts["prompt"] = prompt                        # kept in the saved result, never in the trace
    w = await write("answer", SYSTEM_ASK, prompt, budget=b, trace=t)
    if w.answer and not w.refused:
        state.verification = await verify(w.answer, state.pool, semantic=b.can_afford(VERIFY_MIN_S),
                                          budget=b, trace=t)
        fixed = await repair(SYSTEM_ASK, prompt, w, state.verification, state.pool, budget=b, trace=t)
        w, state.verification = fixed.written, fixed.report
    result = await finalize(state, rt, w)
    result.update(confident=found.confident, best_prob=found.best_prob)
    return result
