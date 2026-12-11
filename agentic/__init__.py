"""Agentic workflow: ask, check, draft and verify, on top of rag (retrieval) and gateway (models).

    pipeline.py  Pipeline: ask(), check_document(), draft_brief(), solve(task)  (unchanged)
    ask/ check/ draft/   each exposes  async def run(...) -> TaskOutput
    verify/      citation check, page links, source table, fallback answer
    state.py     TaskOutput, WorkflowState      graph.py   run_task(): routes a task
"""
from rag.settings import Settings

from .pipeline import Pipeline

__all__ = ["Pipeline", "Settings", "shared_pipeline"]

_pipeline: Pipeline | None = None


def shared_pipeline() -> Pipeline:
    """One Pipeline per process (loading the index and models is slow)."""
    global _pipeline
    if _pipeline is None:
        _pipeline = Pipeline()
    return _pipeline
