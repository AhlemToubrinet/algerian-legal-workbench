"""Embeddings: aembed(texts, model=None) -> list[list[float]], in input order.

Only local sentence-transformers models are supported (EMBEDDING_MODEL, default BAAI/bge-m3,
optionally written local/<name>). The Chroma collections were built with bge-m3, and vectors
from another model are not comparable with them, so remote embedding providers are refused.
Changing the embedding model means re-embedding the collection; see the README.

Results are cached per (model, text). Dimensions must agree within a call.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from . import cache, config, usage
from .errors import ProviderError

log = logging.getLogger("gateway.embed")

BATCH = 64
REMOTE_PREFIXES = ("gemini/", "openai/", "ollama/", "anthropic/", "cohere/", "voyage/", "mistral/", "azure/")
_models: dict[str, Any] = {}


def _resolve(model: str | None) -> str:
    name = model or config.embedding_model()
    if name.startswith(REMOTE_PREFIXES):
        raise ProviderError(
            f"{name!r}: remote embeddings are not supported. The index was built with "
            f"{config.DEFAULT_EMBEDDING_MODEL}, and vectors from another model cannot be compared with it. "
            f"Use a local model, or re-embed the collection first.")
    return name[len("local/"):] if name.startswith("local/") else name


def _load(name: str):
    """The sentence-transformers model, loaded once per process (half precision on cuda, as before)."""
    if name not in _models:
        from sentence_transformers import SentenceTransformer

        device = config.resolve_device()               # same device as the reranker (rag/retriever.py)
        model = SentenceTransformer(name, device=device)
        if device.startswith("cuda"):
            model.half()
        _models[name] = model
        log.info("embedding model %s on %s", name, device)
    return _models[name]


def _encode(name: str, texts: list[str]) -> list[list[float]]:
    return _load(name).encode(texts, normalize_embeddings=True).tolist()


async def aembed(texts: list[str], model: str | None = None) -> list[list[float]]:
    name = _resolve(model)
    out: list[list[float] | None] = [None] * len(texts)
    todo: list[tuple[int, str, str]] = []
    for i, text in enumerate(texts):
        k = cache.key(name, text)
        hit = cache.get("embed", k)
        if hit is not None:
            out[i] = json.loads(hit)
            usage.bump("embed_cached")
        else:
            todo.append((i, text, k))
    for start in range(0, len(todo), BATCH):
        batch = todo[start:start + BATCH]
        vectors = await asyncio.to_thread(_encode, name, [t for _, t, _ in batch])
        for (i, _, k), vec in zip(batch, vectors):
            out[i] = vec
            cache.put("embed", k, json.dumps(vec))
    usage.bump("embed_texts", len(texts))
    dims = {len(v) for v in out if v is not None}
    if len(dims) > 1:
        raise ProviderError(f"embedding dimensions differ within one call: {sorted(dims)}")
    return out  # type: ignore[return-value]
