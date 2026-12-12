"""Draft: brief + instruction -> grounded draft (+ .docx). The workflow is agentic/draft/agent.py."""
from __future__ import annotations

from ..state import TaskOutput
from . import agent, tool_route   # graph.py routes Draft to tool_route: it must be loaded with the package
from .prompts import SYSTEM_DRAFT

__all__ = ["SYSTEM_DRAFT", "agent", "tool_route", "run"]


async def run(brief: str, instruction: str, trace: list | None = None, task_id: str = "") -> TaskOutput:
    """Original entry point (kept): one brief -> TaskOutput, through the coordinator."""
    from ..graph import run_task
    return await run_task({"id": task_id, "brief": brief, "instruction": instruction}, trace=trace)
