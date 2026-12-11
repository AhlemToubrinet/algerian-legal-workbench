"""Finalize: generated text -> linked markdown, source table, answers.json entry (TaskOutput), result dict.

Moved here from Pipeline (answer_entry, short_cite, the end of _finish) so every feature uses the same code;
Pipeline.answer_entry / short_cite now call these functions (same output as before).

    result = await finalize(state, rt, written)      # sets state.output (TaskOutput) and returns the result dict

Rules (unchanged from Pipeline._finish):
- no answer (model failed / out of time) -> citations.fallback_answer: the closest sources, quoted, with status;
- refused when the writer refused or there are no sources; a refused answer has no citations or table;
- tags become page links; the source table is built from the database, never by the model;
- the entry's citations are the sources the text cites (all sources if it cites none).
"""
from __future__ import annotations

from typing import Any

from rag.labels import T
from rag.retriever import LABELS

from ..runtime import Runtime
from ..state import TaskOutput, WorkflowState
from ..verify import citations
from .writer import Written


def short_cite(context, text_id: str) -> str:
    """The text by its type and number («مرسوم تنفيذي رقم 24-111»); the date when it has no number."""
    t = context.text_row(text_id)
    if t is None:
        return text_id
    lang = t["lang"]
    label = t["type_label"] or LABELS[lang].get(t["type_code"] or "", t["type_code"] or "")
    if t["number"]:
        return f"{label} {'رقم' if lang == 'ar' else 'n°'} {t['number']}"
    return f"{label} {'مؤرخ في' if lang == 'ar' else 'du'} {t['signed_date']}"


def answer_entry(context, final_markdown: str, refused: bool, sources: list[dict], chk: dict) -> dict:
    """{"answer", "refused", "citations": [{"text", "article"}], "passages": [ids]} (the challenge format).
    Citations = the sources the answer cites (all sources if it cites none)."""
    used = [(tag, ev) for tag, ev, _ in citations.rows(sources) if tag in chk["cited"]] or \
           [(tag, ev) for tag, ev, _ in citations.rows(sources)]
    cites, passages = [], []
    for _, ev in ([] if refused else used):
        part = context.db.execute("SELECT label, kind FROM parts WHERE part_id=?",
                                  ((ev.get("part_id") or "").split(",")[0],)).fetchone()
        c = {"text": short_cite(context, ev["text_id"]),
             "article": part["label"] if part and part["kind"] == "article" else ""}
        if c not in cites:
            cites.append(c)
        passages += [p for p in (ev.get("part_id") or ev["chunk_id"]).split(",") if p and p not in passages]
    return {"answer": final_markdown, "refused": refused, "citations": cites, "passages": passages}


def render(answer: str, refused: bool, sources: list[dict], lang: str) -> tuple[str, dict]:
    """(final markdown with page links and the source table, citation check)."""
    chk = citations.check(answer, sources)
    final = citations.link(answer, chk["links"])
    if sources and not refused:
        final += f"\n\n{T[lang]['sources_title']}\n\n" + citations.table(sources, chk, lang)
    return final, chk


def _finalize_sync(rt: Runtime, state: WorkflowState, written: Written) -> dict[str, Any]:
    lang = state.lang if state.lang in ("ar", "fr") else (state.pool.lang if state.pool else "fr")
    sources = state.sources
    answer, info = written.answer, dict(written.info)
    if not answer:
        if sources:
            answer = citations.fallback_answer(sources, lang)
        else:
            from ..prompts import REFUSAL_TEXT
            answer = REFUSAL_TEXT["no_sources"][lang]
        info["fallback"] = True
    refused = written.refused or state.refused or not sources
    final, chk = render(answer, refused, sources, lang)
    # the database is only needed when there are sources (a refusal before retrieval never loads the retriever)
    entry = answer_entry(rt.context if sources else None, final, refused, sources, chk)
    state.answer, state.refused = answer, refused
    state.output = TaskOutput(id=state.task_id, **entry)
    return {
        "kind": state.kind, "feature": state.feature, "request": state.request, "lang": lang,
        "answer": answer, "final_markdown": final, "refused": refused, "entry": entry,
        "citations": citations.citation_list(sources, chk),
        "check": {k: v for k, v in chk.items() if k != "links"},
        "verification": state.verification.model_dump() if state.verification is not None else None,
        "steps": state.steps, "errors": state.errors, "llm": info, "error": written.error,
        "reasoning": written.reasoning, "artifacts": state.artifacts,
    }


async def refuse(state: WorkflowState, rt: Runtime, decision) -> dict[str, Any]:
    """Finish a task the guard stopped (decision: GuardDecision): a short localised refusal, no sources."""
    from ..prompts import REFUSAL_TEXT
    lang = state.lang if state.lang in ("ar", "fr") else (decision.language or "fr")
    state.lang = lang
    text = REFUSAL_TEXT.get(decision.category, REFUSAL_TEXT["out_of_scope"])[lang]
    state.refused = True
    return await finalize(state, rt, Written(answer=text, refused=True, info={"guard": decision.category}))


async def _build(state: WorkflowState, rt: Runtime, written: Written) -> dict[str, Any]:
    if not state.sources:                      # no database read needed: never wait for the rag lock
        return _finalize_sync(rt, state, written)
    return await rt.blocking(_finalize_sync, rt, state, written)


async def finalize(state: WorkflowState, rt: Runtime, written: Written) -> dict[str, Any]:
    """Build the result and state.output. With sources it reads SQLite (citations of the entry), so it runs in the
    runtime's thread; it is never skipped for lack of time (the budget keeps a reserve for it)."""
    if state.trace is not None:
        with state.trace.step("finalize") as s:
            result = await _build(state, rt, written)
            s.update({"refused": result["refused"], "cited": result["check"]["cited"],
                      "unknown_citations": result["check"]["unknown"], "fallback": bool(result["llm"].get("fallback"))})
            return result
    return await _build(state, rt, written)
