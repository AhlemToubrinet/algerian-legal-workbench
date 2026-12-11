"""RAG: retrieval and legal context over data/db/jo.sqlite + data/chroma.
Imports the gateway for embeddings only (aembed); never calls a language model."""
from __future__ import annotations

from .context import ContextBuilder
from .retriever import Hit, Searcher, detect_lang, explicit_refs
from .settings import Settings

Passage = dict          # one evidence dict, as returned by Searcher.evidence()

__all__ = ["retrieve", "get_passage", "build_index", "Passage", "Searcher", "ContextBuilder",
           "Hit", "Settings", "detect_lang", "explicit_refs"]

_searcher: Searcher | None = None


def _shared() -> Searcher:
    global _searcher
    if _searcher is None:
        cfg = Settings.from_env()
        _searcher = Searcher(cfg.db_path, cfg.chroma_path, device=cfg.device or None)
    return _searcher


def retrieve(query: str, lang: str, as_of: str | None = None, k: int = 10) -> list[Passage]:
    """Ranked evidence for a query: Searcher.search(query, lang, k)["results"].
    as_of is accepted for the API contract but not used yet: the date window is
    Searcher.until (COLLECTION_END, 2026-11-30)."""
    return _shared().search(query, lang=lang, k=k)["results"]


def get_passage(pid: str) -> Passage | None:
    raise NotImplementedError("the retriever has no lookup by passage id yet")


def build_index(docs) -> None:
    raise NotImplementedError("the Chroma index is built outside this repository (data/chroma.zip)")
