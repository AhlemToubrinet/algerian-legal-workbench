"""Coordinator: one task -> its feature workflow, with the shared state, trace and budget set up once.

    result = await run_workflow(task, base_dir, rt=rt, use_llm=True)     # full result dict (see finalize)
    output = await run_task(task, base_dir)                              # TaskOutput only (original API)

Routing (unchanged): «question» -> ask, «document» -> check, «brief» -> draft.
Follow-up on a draft: a tool-route draft's result carries a `draft_id`; its state is kept in memory (the last
DRAFT_MEMORY drafts) so that

    result = await revise_workflow(draft_id, "La superficie est de 8 000 m².")
    result = await run_workflow({"follow_up_of": draft_id, "instruction": "..."})   # same thing, task form

re-plans only what the instruction asks (agentic/draft/tool_route.revise) and returns a full result with the same
draft_id. An unknown or expired draft_id gives an error entry, like a failed task.
Each feature composes the shared components its own way (agentic/<feature>/agent.py); nothing here forces a
common sequence. This module only:
  - builds the WorkflowState (task id, request, material, lang) with a Trace writing into state.steps and a
    Budget (Budget.interactive(): AGENT_TIME_BUDGET, default 55 s, unless one is passed);
  - calls the feature's `run(state, rt, use_llm=...)`;
  - guarantees an answer: if the feature raises, the task gets an error entry (refused, no citations),
    as Pipeline.solve did before.
"""
from __future__ import annotations

import uuid
from collections import OrderedDict
from pathlib import Path

from .budget import Budget
from .runtime import Runtime, get_runtime
from .state import KIND_TO_FEATURE, TaskOutput, WorkflowState
from .trace import Trace

KINDS = ("question", "document", "brief")
DRAFT_MEMORY = 32                 # finished tool-route drafts kept for follow-ups (oldest dropped first)
_drafts: "OrderedDict[str, WorkflowState]" = OrderedDict()


def task_kind(task: dict) -> str:
    for k in KINDS:
        if task.get(k):
            return k
    raise ValueError("task has no question, document or brief")


def new_state(task: dict, base_dir: str | Path = ".", budget: Budget | None = None) -> WorkflowState:
    kind = task_kind(task)
    if kind == "question":
        st = WorkflowState(kind, task["question"])
    elif kind == "document":
        st = WorkflowState(kind, task.get("instruction", ""), material_name=str(Path(base_dir) / task["document"]))
    else:
        st = WorkflowState(kind, task.get("instruction", ""), material=task["brief"])
    st.task_id = str(task.get("id", ""))
    if task.get("lang") in ("ar", "fr"):
        st.lang = task["lang"]
    st.trace = Trace(st.steps)
    st.budget = budget or (Budget.no_deadline() if kind == "document" else Budget.interactive())
    return st


def _feature(kind: str):
    # import only the chosen feature's module (draft.tool_route is a submodule, not loaded by `import draft`)
    import importlib
    module = {"ask": "ask.agent", "check": "check.agent", "draft": "draft.tool_route"}[KIND_TO_FEATURE[kind]]
    return importlib.import_module(f"{__package__}.{module}")


def error_result(state: WorkflowState, error: BaseException) -> dict:
    msg = f"Error: {type(error).__name__}: {error}"
    state.add_error("workflow", error)
    state.output = TaskOutput(id=state.task_id, answer=msg, refused=True)
    return {"kind": state.kind, "feature": state.feature, "request": state.request, "lang": state.lang,
            "answer": msg, "final_markdown": msg, "refused": True, "entry": {k: v for k, v in
            state.output.to_dict().items() if k != "id"}, "citations": [], "check": {}, "verification": None,
            "steps": state.steps, "errors": state.errors, "llm": {}, "error": msg[7:], "reasoning": "",
            "artifacts": state.artifacts}


def _remember_draft(state: WorkflowState, result: dict) -> None:
    """A tool-route draft (it has a document plan) can be revised later: its state is kept under a draft_id."""
    if state.feature != "draft" or result.get("refused") or not state.artifacts.get("document_plan"):
        return
    draft_id = state.artifacts.get("draft_id") or uuid.uuid4().hex[:12]
    state.artifacts["draft_id"] = result["draft_id"] = draft_id
    _drafts[draft_id] = state
    _drafts.move_to_end(draft_id)
    while len(_drafts) > DRAFT_MEMORY:
        _drafts.popitem(last=False)


def draft_state(draft_id: str) -> WorkflowState | None:
    """The kept state of a draft, or None when unknown or expired."""
    return _drafts.get(draft_id or "")


async def revise_workflow(draft_id: str, instruction: str, *, rt: Runtime | None = None, use_llm: bool = True,
                          budget: Budget | None = None) -> dict:
    """A follow-up instruction on a kept draft. The draft keeps its pool (no new research); this turn gets a new
    budget and its own trace. If the revision fails, tool_route.revise keeps the current draft."""
    rt = rt or get_runtime()
    state = draft_state(draft_id)
    if state is None:
        state = WorkflowState("brief", instruction or "")
        state.trace, state.budget = Trace(state.steps), budget or Budget.interactive()
        result = error_result(state, KeyError(f"unknown draft_id {draft_id!r}: expired, or not a tool-route draft"))
    else:
        state.steps, state.errors = [], []      # this turn only; the earlier result kept the first draft's steps
        state.trace, state.budget = Trace(state.steps), budget or Budget.interactive()
        try:
            result = await _feature(state.kind).revise(state, rt, instruction, use_llm=use_llm)
        except Exception as e:                   # never lose the turn
            result = error_result(state, e)
        _remember_draft(state, result)
        result.setdefault("draft_id", draft_id)
    result["budget"] = state.budget.as_dict()
    result["trace"] = state.trace.summary()
    return result


async def run_workflow(task: dict, base_dir: str | Path = ".", *, rt: Runtime | None = None, use_llm: bool = True,
                       budget: Budget | None = None, **options) -> dict:
    """`options` are passed to the feature's run() (e.g. n=5 for Ask). A task {"follow_up_of": draft_id,
    "instruction": ...} revises a kept draft (revise_workflow)."""
    if task.get("follow_up_of"):
        return await revise_workflow(task["follow_up_of"], task.get("instruction", ""), rt=rt, use_llm=use_llm,
                                     budget=budget)
    rt = rt or get_runtime()
    state = new_state(task, base_dir, budget)
    try:
        result = await _feature(state.kind).run(state, rt, use_llm=use_llm, **options)
    except Exception as e:                       # never lose the task (same contract as Pipeline.solve)
        result = error_result(state, e)
    _remember_draft(state, result)
    result["budget"] = state.budget.as_dict()
    result["trace"] = state.trace.summary()
    return result


async def run_task(task: dict, base_dir: str | Path = ".", trace: list | None = None, *, rt: Runtime | None = None,
                   use_llm: bool = True) -> TaskOutput:
    """Original API: the answers.json entry as a TaskOutput; the steps are appended to `trace` if given."""
    result = await run_workflow(task, base_dir, rt=rt, use_llm=use_llm)
    if trace is not None:
        trace.extend(result["steps"])
    return TaskOutput(id=str(task.get("id", "")), **result["entry"])
