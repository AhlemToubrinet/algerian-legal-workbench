"""All settings in one place.

Model selection (provider, model, embedding model, cache, concurrency) is in the AI gateway:
see gateway/config.py and the README section «AI gateway».
Everything else has a default here and can be overridden with an environment variable
JO_<FIELD NAME IN CAPITALS> (e.g. JO_N_SOURCES=5, JO_DEVICE=cpu) or with the flags of run.py.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # repository root


@dataclass
class Settings:
    # data (git-ignored, rebuilt by collection/; the Chroma folder comes from the embedding run)
    db_path: Path = ROOT / "data" / "db" / "jo.sqlite"
    chroma_path: Path = ROOT / "data" / "chroma"
    out_dir: Path = ROOT / "outputs"

    # retrieval
    n_sources: int = 4                 # articles given to the model for a question (3-5)
    k_retrieve: int = 8                # retrieved before keeping the best n_sources
    annex_chars: int = 3000            # annex text per law (the rest stays behind the page link)
    max_visas: int = 8
    device: str = ""                   # "" = cuda if available, else cpu; gpu is an alias for cuda
    rerank_max_length: int = 512       # reranker tokens per (query, passage); 1024 is ~25-60% slower, same top hits
    replacement_shortlist: int = 10    # repealed article -> new one: rerank only this many (by stored embeddings)

    # documents and briefs: plan -> several searches -> one answer
    max_queries: int = 5               # legal questions looked up per document / brief
    per_query: int = 3                 # articles kept per search
    task_sources: int = 6              # distinct articles given to the model in the end

    max_prompt_chars: int = 60000      # warning above this

    # batch run (tasks.json -> answers.json)
    time_budget_s: int = 42 * 60       # the official limit is 45 min: keep a margin

    @classmethod
    def from_env(cls, **overrides) -> "Settings":
        from gateway.config import load_dotenv
        load_dotenv(ROOT / ".env")
        s = cls()
        for f in fields(cls):
            raw = os.environ.get(f"JO_{f.name.upper()}")
            if raw not in (None, ""):
                setattr(s, f.name, _cast(getattr(s, f.name), raw))
        for k, v in overrides.items():
            if v is not None:
                setattr(s, k, _cast(getattr(s, k), v) if isinstance(v, str) else v)
        s.device = normalize_device(s.device)
        for k in ("db_path", "chroma_path", "out_dir"):
            p = Path(getattr(s, k))
            setattr(s, k, p if p.is_absolute() else ROOT / p)
        return s


def _cast(default, raw):
    if not isinstance(raw, str):
        return raw
    if isinstance(default, bool):
        return raw.lower() in ("1", "true", "yes")
    if isinstance(default, int):
        return int(raw)
    if isinstance(default, float):
        return float(raw)
    if isinstance(default, Path):
        return Path(raw)
    return raw


def normalize_device(device: str | None) -> str:
    """Accept the common `gpu` spelling while PyTorch uses `cuda`."""
    value = (device or "").strip().lower()
    if value == "gpu":
        return "cuda"
    if value.startswith("gpu:"):
        return "cuda:" + value.split(":", 1)[1]
    return value
