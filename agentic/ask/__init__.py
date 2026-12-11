"""Ask: question -> grounded answer. The workflow is agentic/ask/agent.py (run(state, rt, use_llm))."""
from __future__ import annotations

from ..state import TaskOutput
from . import agent
from .prompts import SYSTEM_ASK, ask_prompt

__all__ = ["SYSTEM_ASK", "ask_prompt", "agent", "run"]


async def run(question: str, trace: list | None = None, task_id: str = "") -> TaskOutput:
    """Original entry point (kept): one question -> TaskOutput, through the coordinator."""
    from ..graph import run_task
    return await run_task({"id": task_id, "question": question}, trace=trace)
