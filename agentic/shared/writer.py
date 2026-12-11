"""Writer: one generation call through the gateway, with the feature's own prompts.

    w = await write("answer", SYSTEM_ASK, prompt, budget=b, trace=t)          # free text
    w.answer, w.refused, w.reasoning, w.error

    findings = await write_structured("analyze", SYSTEM, prompt, FindingList, budget=b, trace=t)

`write` never raises for a model failure or a timeout: it returns an empty answer with `error` set, and
finalize() then answers from the sources (citations.fallback_answer), as Pipeline does today. The model's
reasoning (<think>…</think>) is never left in the answer. «[REFUSED]» on the first line sets `refused`
and is removed from the text.

`write_structured` returns the validated schema, or None on failure (the feature decides the fallback).
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic import BaseModel

from gateway import GatewayError, TextAnswer, acall, split_thinking

from ..budget import Budget, BudgetExhausted
from ..trace import Trace
from ._common import traced, within

REFUSED_RX = re.compile(r"^\s*\**\[?REFUSED\]?\**\s*", re.I)       # same rule as agentic/pipeline.py
S = TypeVar("S", bound=BaseModel)


@dataclass
class Written:
    answer: str = ""
    refused: bool = False
    reasoning: str = ""
    info: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


def strip_refusal(text: str) -> tuple[str, bool]:
    if REFUSED_RX.match(text or ""):
        return REFUSED_RX.sub("", text, count=1).strip(), True
    return text, False


async def write(step: str, system: str, prompt: str, *, budget: Budget | None = None,
                trace: Trace | None = None, cap: float | None = None) -> Written:
    with traced(trace, step) as s:
        try:
            out = await within(acall(step, system, prompt, TextAnswer), step, budget, cap)
        except (GatewayError, BudgetExhausted, asyncio.TimeoutError) as e:
            w = Written(error=f"{type(e).__name__}: {e}")
            s["failed"] = w.error
            return w
        answer, reasoning = out.answer, out.reasoning
        if "<think>" in answer or "</think>" in answer:          # belt and braces
            answer, more = split_thinking(answer)
            reasoning = (reasoning + "\n" + more).strip()
        answer, refused = strip_refusal(answer)
        w = Written(answer=answer, refused=refused, reasoning=reasoning, info=dict(out.info))
        s.update({"model": w.info.get("model"), "refused": refused, "chars": len(answer)})
        return w


async def write_structured(step: str, system: str, prompt: str, schema: type[S], *, budget: Budget | None = None,
                           trace: Trace | None = None, cap: float | None = None) -> S | None:
    with traced(trace, step, schema=schema.__name__) as s:
        try:
            return await within(acall(step, system, prompt, schema), step, budget, cap)
        except (GatewayError, BudgetExhausted, asyncio.TimeoutError) as e:
            s["failed"] = f"{type(e).__name__}: {e}"
            return None
