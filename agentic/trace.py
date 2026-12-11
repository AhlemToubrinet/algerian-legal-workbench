"""Trace: what a workflow did, step by step, safe to log and to show in the UI ("the work is shown").

Each step records: name, status (ok | error | timeout | skipped), start offset and duration, the gateway
calls it made (from gateway.usage counters), small metadata, and the error if any.

    trace = Trace(state.steps)                       # writes into WorkflowState.steps (the existing list)
    with trace.step("retrieve", query=q) as s:
        res = await rt.retrieve(q)
        s["found"] = [e["citation"] for e in res["results"]]
    trace.skip("repair", reason="verification ok")

The step's exception is recorded and re-raised: the workflow decides what to do with it.

Kept out of the trace: API keys and tokens, prompts, the user's document, long texts. Metadata goes through
sanitize(): sensitive keys are redacted, values that look like secrets are redacted, long strings are cut.
"""
from __future__ import annotations

import re
import time
from contextlib import contextmanager
from typing import Any, Iterator

from gateway import snapshot

MAX_STR = 300
MAX_ITEMS = 30
SENSITIVE_KEY = re.compile(r"(api[_-]?key|token|secret|password|authorization|cookie|"
                           r"^prompt$|^system$|^messages$|^material$|^document(_text)?$|^brief$|^reasoning$)", re.I)
SECRET_VALUE = re.compile(r"\b(sk-[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{20,}|hf_[A-Za-z0-9]{20,}|"
                          r"Bearer\s+[A-Za-z0-9._\-]{16,}|eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]+)")
RESERVED = {"step", "status", "start_s", "duration_s", "error", "llm"}   # metadata cannot overwrite these
LLM_COUNTERS = ("llm_calls", "llm_cached", "llm_errors", "schema_retries", "prompt_tokens", "completion_tokens")


def sanitize(value: Any, key: str = "", depth: int = 0) -> Any:
    """A log-safe copy of `value`."""
    if key and SENSITIVE_KEY.search(key):
        return "[redacted]"
    if depth > 4:
        return "…"
    if isinstance(value, str):
        v = SECRET_VALUE.sub("[redacted]", value)
        return v if len(v) <= MAX_STR else v[:MAX_STR] + f"… (+{len(v) - MAX_STR} chars)"
    if isinstance(value, dict):
        return {str(k): sanitize(v, str(k), depth + 1) for k, v in list(value.items())[:MAX_ITEMS]}
    if isinstance(value, (list, tuple, set)):
        items = [sanitize(v, "", depth + 1) for v in list(value)[:MAX_ITEMS]]
        return items + ([f"… (+{len(value) - MAX_ITEMS} more)"] if len(value) > MAX_ITEMS else [])
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return sanitize(str(value), "", depth + 1)


class Trace:
    def __init__(self, steps: list | None = None, clock=time.monotonic):
        self.steps: list[dict] = steps if steps is not None else []
        self._clock = clock
        self._t0 = clock()

    def _usage(self) -> dict:
        s = snapshot()
        return {k: s.get(k, 0) for k in LLM_COUNTERS}

    @contextmanager
    def step(self, name: str, **meta: Any) -> Iterator[dict]:
        """Record one step. Yields a dict the caller may fill with results (sanitised at the end)."""
        rec: dict[str, Any] = {"step": name, "status": "running", "start_s": round(self._clock() - self._t0, 3)}
        extra: dict[str, Any] = dict(meta)
        before = self._usage()
        t = self._clock()
        self.steps.append(rec)
        try:
            yield extra
            rec["status"] = "ok"
        except TimeoutError as e:                    # includes budget.BudgetExhausted and asyncio timeouts
            rec["status"] = "timeout"
            rec["error"] = sanitize(f"{type(e).__name__}: {e}")
            raise
        except BaseException as e:                   # recorded, then re-raised (cancellation included)
            rec["status"] = "error"
            rec["error"] = sanitize(f"{type(e).__name__}: {e}")
            raise
        finally:
            rec["duration_s"] = round(self._clock() - t, 3)
            after = self._usage()
            calls = {k: after[k] - before[k] for k in LLM_COUNTERS if after[k] - before[k]}
            if calls:
                rec["llm"] = calls                   # approximate when steps of several tasks run concurrently
            rec.update({k: v for k, v in sanitize(extra).items() if k not in RESERVED})

    def skip(self, name: str, reason: str = "", **meta: Any) -> dict:
        rec = {k: v for k, v in sanitize({"reason": reason, **meta}).items() if k not in RESERVED}
        rec.update({"step": name, "status": "skipped", "start_s": round(self._clock() - self._t0, 3), "duration_s": 0.0})
        self.steps.append(rec)
        return rec

    def event(self, name: str, **meta: Any) -> dict:
        """An instant record (a decision, a fallback) with no duration."""
        rec = {k: v for k, v in sanitize(meta).items() if k not in RESERVED}
        rec.update({"step": name, "status": "ok", "start_s": round(self._clock() - self._t0, 3), "duration_s": 0.0})
        self.steps.append(rec)
        return rec

    def total_s(self) -> float:
        return round(self._clock() - self._t0, 3)

    def summary(self) -> dict:
        by: dict[str, int] = {}
        for s in self.steps:
            by[s.get("status", "?")] = by.get(s.get("status", "?"), 0) + 1
        return {"steps": len(self.steps), "status": by, "total_s": self.total_s()}
