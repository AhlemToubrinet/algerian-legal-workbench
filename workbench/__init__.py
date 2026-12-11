"""Algerian Legal Workbench: the grounded core.

    retrieval/   search.py (Chroma vectors + SQLite keyword search + exact references, reranker,
                 status of each article) and context.py (makes each article legally complete:
                 version in force, replacement, amendments, annexes, visas, signers, twin)
    ask/         question -> grounded answer (prompts)
    check/       document -> findings (document reader, prompts)
    draft/       brief -> draft (prompts)
    verify/      citation check, page links, source table, fallback answer
    gateway/     AI gateway: the model (MODEL) and embeddings (EMBEDDING_MODEL), see the README
    pipeline.py  Pipeline: ask(), check_document(), draft_brief(), solve(task)
    settings.py  Settings (JO_* environment variables, run.py flags)
"""
from .pipeline import Pipeline
from .settings import Settings

__all__ = ["Pipeline", "Settings"]
