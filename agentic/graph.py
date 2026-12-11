"""Router: one task of the task file -> the workflow that handles it (same routing as Pipeline.solve)."""
from __future__ import annotations

from pathlib import Path

from . import ask, check, draft
from .state import TaskOutput


async def run_task(task: dict, base_dir: str | Path = ".", trace: list | None = None) -> TaskOutput:
    tid = task.get("id", "")
    if task.get("question"):
        return await ask.run(task["question"], trace, task_id=tid)
    if task.get("document"):
        return await check.run(Path(base_dir) / task["document"], task.get("instruction", ""), trace, task_id=tid)
    if task.get("brief"):
        return await draft.run(task["brief"], task.get("instruction", ""), trace, task_id=tid)
    raise ValueError("task has no question, document or brief")
