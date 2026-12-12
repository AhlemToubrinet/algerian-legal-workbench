"""Gateway configuration: which model, which embedding model, cache, concurrency, timeout.

The one setting that picks the provider and the model is MODEL:

    MODEL=hosted        a profile name from config/models.yaml
    MODEL=local         another profile
    MODEL=mock          no network: canned answers, for tests

If MODEL is not set, JO_LLM_PROFILE is used, then the `active` profile of models.yaml.
Fast steps (guard, plan, verify, extract… see STEP_TIER) use MODEL_FAST when it is set; otherwise MODEL.

API keys are never read here: each profile names an environment variable (api_key_env),
and the gateway reads that variable when it calls the provider.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # repository root
MODELS_YAML = ROOT / "config" / "models.yaml"
MOCK = "mock"
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-m3"             # the model the Chroma collections were built with
RERANK_MODEL = "BAAI/bge-reranker-v2-m3"           # local cross-encoder used by rag/retriever.py


@dataclass(frozen=True)
class Profile:
    name: str
    base_url: str
    model: str
    api_key_env: str
    temperature: float
    top_p: float
    max_tokens: int


def load_dotenv(path: Path) -> None:
    """KEY=VALUE lines of .env into the environment. Existing variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


def load_profile(models_yaml: Path, name: str | None) -> tuple[str, dict]:
    """(profile name, its settings) from models.yaml; `name` None means the `active` profile."""
    import yaml

    cfg = yaml.safe_load(models_yaml.read_text(encoding="utf-8")) if models_yaml.exists() else {}
    profiles = (cfg or {}).get("profiles", {})
    name = name or (cfg or {}).get("active")
    if name not in profiles:
        raise KeyError(f"LLM profile «{name}» not found in {models_yaml} (profiles: {', '.join(profiles)})")
    return name, dict(profiles[name] or {})


def profile(choice: str | None = None) -> Profile:
    """The profile for `choice` (a profile name, or MOCK), else from the environment."""
    load_dotenv(ROOT / ".env")
    choice = choice or os.environ.get("MODEL") or os.environ.get("JO_LLM_PROFILE") or None
    if choice == MOCK:
        return Profile(MOCK, "", MOCK, "", 0.0, 1.0, 0)
    name, data = load_profile(MODELS_YAML, choice)
    return Profile(
        name=name,
        base_url=str(data.get("base_url", "")),
        model=str(data.get("model", "")),
        api_key_env=str(data.get("api_key_env") or ""),
        temperature=float(data.get("temperature", 0.6)),
        top_p=float(data.get("top_p", 0.95)),
        max_tokens=int(data.get("max_tokens", 8192)),
    )


# ---------------------------------------------------------------- model-selection policy (the only place)
# Every acall names its step. A step is "fast" (MODEL_FAST, when set) or "strong" (MODEL).
# Feature code never names a model: it names the step, and this table decides.
# A dotted name uses its last part: "check.extract" -> "extract", "ask.answer" -> "answer".
FAST = "fast"
STRONG = "strong"
STEP_TIER: dict[str, str] = {
    # short classification / structuring: a small model is enough
    "guard": FAST,        # is the request in scope / lawful
    "classify": FAST,     # e.g. kind of document, language
    "plan": FAST,         # search queries for a document or a brief
    "grade": FAST,        # is a retrieved source relevant
    "verify": FAST,       # is a claim supported by the quoted source (short, focused)
    "extract": FAST,      # split a document into clauses / list requirements
    "format": FAST,       # re-layout an existing text, no new legal content
    "outline": FAST,      # structure of a document to draft
    # legal reasoning and writing: the strong model
    "answer": STRONG,     # Ask: the grounded answer
    "analyze": STRONG,    # Check: evaluate a clause against the law
    "draft": STRONG,      # Draft: write a section
    "repair": STRONG,     # rewrite a text to fix the verifier's issues
    "revise": STRONG,     # Check: the corrected version of the user's document
}
DEFAULT_TIER = STRONG     # unknown steps get the strong model (safe default)


def step_tier(step: str) -> str:
    """'fast' or 'strong' for a step name (see STEP_TIER)."""
    base = (step or "").rsplit(".", 1)[-1].strip().lower()
    return STEP_TIER.get(base, DEFAULT_TIER)


def profile_for_step(step: str) -> Profile:
    """The profile for a step: MODEL_FAST for fast steps when it is set, MODEL otherwise.
    MODEL=mock wins over MODEL_FAST, so an offline run never reaches a provider."""
    load_dotenv(ROOT / ".env")
    main = os.environ.get("MODEL") or os.environ.get("JO_LLM_PROFILE") or None
    fast = os.environ.get("MODEL_FAST")
    if step_tier(step) == FAST and fast and main != MOCK:
        return profile(fast)
    return profile()


def describe_policy() -> dict[str, str]:
    """step -> profile name actually used, with the current environment (for logs and docs)."""
    return {step: profile_for_step(step).name for step in STEP_TIER}


def embedding_model() -> str:
    return os.environ.get("EMBEDDING_MODEL") or DEFAULT_EMBEDDING_MODEL


def device() -> str:
    """'' means: cuda when available, else cpu (JO_DEVICE overrides, as before)."""
    return os.environ.get("JO_DEVICE", "")


def cache_dir() -> Path:
    raw = os.environ.get("LLM_CACHE")
    return Path(raw) if raw else ROOT / ".llm_cache"


def concurrency() -> int:
    return max(1, int(os.environ.get("LLM_CONCURRENCY", "8")))


def task_timeout() -> float:
    return float(os.environ.get("TASK_TIMEOUT", "240"))
