"""Check: document + instruction -> findings. The flow is Pipeline.check_document (plan -> retrieve -> write)."""
from __future__ import annotations

import asyncio

from ..state import TaskOutput
from .documents import read_document
from .prompts import SYSTEM_CHECK

__all__ = ["SYSTEM_CHECK", "read_document", "run"]


async def run(doc_path, instruction: str, trace: list | None = None, task_id: str = "") -> TaskOutput:
    from .. import shared_pipeline
    r = await asyncio.to_thread(shared_pipeline().check_document, doc_path, instruction)
    if trace is not None:
        trace.extend(r["steps"])
    return TaskOutput(id=task_id, **r["entry"])
