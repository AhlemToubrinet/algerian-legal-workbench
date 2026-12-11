"""Draft: brief + instruction -> draft. The flow is Pipeline.draft_brief (plan -> retrieve -> write)."""
from __future__ import annotations

import asyncio

from ..state import TaskOutput
from .prompts import SYSTEM_DRAFT

__all__ = ["SYSTEM_DRAFT", "run"]


async def run(brief: str, instruction: str, trace: list | None = None, task_id: str = "") -> TaskOutput:
    from .. import shared_pipeline
    r = await asyncio.to_thread(shared_pipeline().draft_brief, brief, instruction)
    if trace is not None:
        trace.extend(r["steps"])
    return TaskOutput(id=task_id, **r["entry"])
