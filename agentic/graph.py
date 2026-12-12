"""Coordinator: one task -> its feature workflow, with the shared state, trace and budget set up once.

    result = await run_workflow(task, base_dir, rt=rt, use_llm=True)     # full result dict (see finalize)
    output = await run_task(task, base_dir)                              # TaskOutput only (original API)

Routing (unchanged): «question» -> ask, «document» -> check, «brief» -> draft.
Each feature composes the shared components its own way (agentic/<feature>/agent.py); nothing here forces a
common sequence. This module only:
  - builds the WorkflowState (task id, request, material, lang) with a Trace writing into state.steps and a
    Budget (Budget.interactive(): AGENT_TIME_BUDGET, default 55 s, unless one is passed);
  - calls the feature's `run(state, rt, use_llm=...)`;
  - guarantees an answer: if the feature raises, the task gets an error entry (refused, no citations),
    as Pipeline.solve did before.
"""
from __future__ import annotations

from pathlib import Path

from .budget import Budget
from .runtime import Runtime, get_runtime
from .state import KIND_TO_FEATURE, TaskOutput, WorkflowState
from .trace import Trace

KINDS = ("question", "document", "brief")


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


async def run_workflow(task: dict, base_dir: str | Path = ".", *, rt: Runtime | None = None, use_llm: bool = True,
                       budget: Budget | None = None, **options) -> dict:
    """`options` are passed to the feature's run() (e.g. n=5 for Ask)."""
    rt = rt or get_runtime()
    state = new_state(task, base_dir, budget)
    try:
        result = await _feature(state.kind).run(state, rt, use_llm=use_llm, **options)
    except Exception as e:                       # never lose the task (same contract as Pipeline.solve)
        result = error_result(state, e)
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
