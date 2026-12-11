"""Ask: question -> grounded answer. The flow is Pipeline.ask (agentic/pipeline.py)."""
from __future__ import annotations

import asyncio

from ..state import TaskOutput
from .prompts import SYSTEM_ASK, ask_prompt

__all__ = ["SYSTEM_ASK", "ask_prompt", "run"]


async def run(question: str, trace: list | None = None, task_id: str = "") -> TaskOutput:
    from .. import shared_pipeline
    r = await asyncio.to_thread(shared_pipeline().ask, question)
    if trace is not None:
        trace.extend(r["steps"])
    return TaskOutput(id=task_id, **r["entry"])
