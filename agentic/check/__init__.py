"""Check: document + instruction -> clause-by-clause findings. The workflow is agentic/check/agent.py."""
from __future__ import annotations

from ..state import TaskOutput
from . import agent
from .documents import read_document
from .prompts import SYSTEM_CHECK, SYSTEM_CHECK_JSON

__all__ = ["SYSTEM_CHECK", "SYSTEM_CHECK_JSON", "read_document", "agent", "run"]


async def run(doc_path, instruction: str, trace: list | None = None, task_id: str = "") -> TaskOutput:
    """Original entry point (kept): one document -> TaskOutput, through the coordinator."""
    from pathlib import Path

    from ..graph import run_task
    p = Path(doc_path)
    return await run_task({"id": task_id, "document": p.name, "instruction": instruction}, base_dir=p.parent,
                          trace=trace)
