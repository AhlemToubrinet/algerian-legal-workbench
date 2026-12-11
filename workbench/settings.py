"""All settings in one place.

LLM provider and model come from config/models.yaml (`active` profile, see workbench/gateway.py).
Everything else has a default here and can be overridden with an environment variable
JO_<FIELD NAME IN CAPITALS> (e.g. JO_N_SOURCES=5, JO_DEVICE=cpu, JO_LLM_PROFILE=local)
or with the flags of run.py. API keys are never stored here: they are read from the
environment (or a .env file at the repository root), under the name given by the profile.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # repository root
MODELS_YAML = ROOT / "config" / "models.yaml"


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
    device: str = ""                   # "" = cuda if available, else cpu

    # documents and briefs: plan -> several searches -> one answer
    max_queries: int = 5               # legal questions looked up per document / brief
    per_query: int = 3                 # articles kept per search
    task_sources: int = 6              # distinct articles given to the model in the end

    # LLM: filled from the active profile of config/models.yaml (flags / JO_* can override)
    llm_profile: str = ""              # "" = the `active` profile of models.yaml
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key_env: str = ""
    temperature: float = 0.6
    top_p: float = 0.95
    max_tokens: int = 8192             # reasoning + answer; doubled once if the answer gets cut
    llm_timeout: int = 300             # seconds
    llm_retries: int = 2
    max_prompt_chars: int = 60000      # warning above this

    # batch run (tasks.json -> answers.json)
    time_budget_s: int = 42 * 60       # the official limit is 45 min: keep a margin

    @classmethod
    def from_env(cls, **overrides) -> "Settings":
        from .gateway import load_dotenv, load_profile
        load_dotenv(ROOT / ".env")
        s = cls()
        for f in fields(cls):
            raw = os.environ.get(f"JO_{f.name.upper()}")
            if raw not in (None, ""):
                setattr(s, f.name, _cast(getattr(s, f.name), raw))
        profile_name = overrides.get("llm_profile") or s.llm_profile
        name, profile = load_profile(MODELS_YAML, profile_name or None)
        s.llm_profile = name
        for key, value in profile.items():             # the profile fills the llm_* fields it defines
            field = key if key in ("temperature", "top_p", "max_tokens") else f"llm_{key}"
            if hasattr(s, field) and os.environ.get(f"JO_{field.upper()}") in (None, ""):
                setattr(s, field, _cast(getattr(s, field), str(value)))
        for k, v in overrides.items():
            if v is not None and k != "llm_profile":
                setattr(s, k, _cast(getattr(s, k), v) if isinstance(v, str) else v)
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
