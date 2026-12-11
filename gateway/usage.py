"""Counters for every gateway call, cached or not. Read them with snapshot()."""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass


@dataclass
class Counters:
    llm_calls: int = 0           # provider calls actually made
    llm_cached: int = 0          # answers served from the cache
    llm_errors: int = 0          # failed provider attempts (retried or raised)
    schema_retries: int = 0      # outputs rejected by the schema and asked again
    prompt_tokens: int = 0
    completion_tokens: int = 0
    embed_texts: int = 0
    embed_cached: int = 0


COUNTERS = Counters()


def bump(name: str, n: int = 1) -> None:
    setattr(COUNTERS, name, getattr(COUNTERS, name) + n)


def snapshot() -> dict:
    return asdict(COUNTERS)


def cost_estimate() -> float | None:
    """Rough cost in USD from token counts. Needs LLM_PRICE_IN and LLM_PRICE_OUT (USD per million tokens);
    returns None when they are not set, so no cost is claimed without a price."""
    price_in = os.environ.get("LLM_PRICE_IN")
    price_out = os.environ.get("LLM_PRICE_OUT")
    if price_in is None or price_out is None:
        return None
    return (COUNTERS.prompt_tokens * float(price_in) + COUNTERS.completion_tokens * float(price_out)) / 1_000_000
