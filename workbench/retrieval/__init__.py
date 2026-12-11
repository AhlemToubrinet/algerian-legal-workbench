"""Hybrid retrieval and legal context."""
from .context import ContextBuilder
from .search import Searcher, detect_lang, explicit_refs

__all__ = ["Searcher", "ContextBuilder", "detect_lang", "explicit_refs"]
