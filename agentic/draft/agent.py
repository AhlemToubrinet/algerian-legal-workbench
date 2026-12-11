"""Draft workflow: brief + instruction -> grounded document + a .docx file. Owner: Member 2.

    guard -> plan legal questions -> outline ("outline", fast; when affordable) -> research
      -> write ("draft", strong) -> verify -> repair (once, if needed and affordable) -> finalize
      -> create_docx (backend tool: the file is written by code, not by the model)

Baseline composition, to be improved by the Draft owner (e.g. writing sections in parallel from the outline,
a consistency check across sections). Rules kept here:
- unknown facts stay as [PLACEHOLDERS] (SYSTEM_DRAFT); every legal reference is a source tag;
- the .docx is produced only when there is a non-refused draft; its failure never loses the answer;
- without the model (use_llm=False), the answer is the closest sources, quoted (as before), and no file.
"""
from __future__ import annotations

from rag.retriever import detect_lang

from ..prompts import task_prompt
from ..runtime import Runtime
from ..shared import finalize, guard, make_plan, refuse, repair, research, verify, write, write_structured
from ..shared.writer import Written
from ..state import WorkflowState
from ..tools import ToolCall, ToolContext, execute
from .prompts import OUTLINE_PROMPT, SYSTEM_DRAFT, outline_block, outline_prompt
from .schemas import DraftOutline

OUTLINE_MIN_S = 30.0        # the outline is skipped when less time is left (the writer still follows SYSTEM_DRAFT)
VERIFY_MIN_S = 8.0


async def make_docx(state: WorkflowState, rt: Runtime, markdown: str) -> None:
    title = (state.artifacts.get("outline") or {}).get("title") or ""
    res = await execute(ToolCall(tool="create_docx", arguments={
        "title": title, "markdown": markdown, "lang": state.lang, "filename": f"draft-{state.task_id or 'brief'}"}),
        ToolContext(out_dir=rt.cfg.out_dir), allowed=["create_docx"], budget=None, trace=state.trace)
    if res.ok:
        state.artifacts.setdefault("files", []).append(res.output)
    else:
        state.add_error("create_docx", res.error or "failed")


async def run(state: WorkflowState, rt: Runtime, *, use_llm: bool = True) -> dict:
    b, t, cfg = state.budget, state.trace, rt.cfg
    brief, instruction = state.material, state.request

    if use_llm:
        d = await guard(instruction, material=brief, budget=b, trace=t)
        state.lang = state.lang or d.language
        if not d.allowed and d.category in ("out_of_scope", "unlawful"):
            return await refuse(state, rt, d)
    state.lang = state.lang if state.lang in ("ar", "fr") else detect_lang(instruction or brief[:2000])

    state.plan = await make_plan("brief", instruction, brief, state.lang, max_queries=cfg.max_queries,
                                 budget=b, trace=t, use_llm=use_llm)
    outline = None
    if use_llm and b.can_afford(OUTLINE_MIN_S):
        outline = await write_structured("outline", OUTLINE_PROMPT, outline_prompt(instruction, brief), DraftOutline,
                                         budget=b, trace=t)
        if outline is not None:
            state.artifacts["outline"] = outline.model_dump()
    elif use_llm:
        t.skip("outline", reason="not enough time")

    state.pool = rt.new_pool(state.lang)
    await research(state.plan.queries, state.pool, rt, per_query=cfg.per_query, max_new=cfg.task_sources,
                   budget=b, trace=t)
    if not use_llm or not state.sources:
        return await finalize(state, rt, Written())

    prompt = task_prompt("brief", instruction, brief, state.sources, state.lang) + outline_block(outline)
    state.artifacts["prompt"] = prompt
    w = await write("draft", SYSTEM_DRAFT, prompt, budget=b, trace=t)
    if w.answer and not w.refused:
        state.verification = await verify(w.answer, state.pool, material=brief,
                                          semantic=b.can_afford(VERIFY_MIN_S), budget=b, trace=t)
        fixed = await repair(SYSTEM_DRAFT, prompt, w, state.verification, state.pool, material=brief,
                             budget=b, trace=t)
        w, state.verification = fixed.written, fixed.report
    result = await finalize(state, rt, w)
    if w.answer and not result["refused"]:
        await make_docx(state, rt, result["final_markdown"])
        result["artifacts"] = state.artifacts
    return result
