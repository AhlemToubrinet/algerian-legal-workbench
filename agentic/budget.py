"""Budget: one deadline shared by every step of a workflow.

Ask / Draft have an interactive deadline (55 s by default) and batch tasks use 150 s by default.
Check has no workflow deadline because CPU/GPU retrieval can take longer than those limits. The batch runner
still keeps its 42-minute overall guard.

What the budget limits: whether optional steps start (can_afford), and how long model calls may run. It never
cuts retrieval, which cannot be stopped once started (see agentic/shared/researcher.py).

Steps do not get their own unlimited time: each step runs with `await budget.run(coro, "step", cap=…)`,
whose timeout is the smallest of the step cap and the time left (minus a reserve kept for finishing).
When time is out, BudgetExhausted is raised; the workflow catches it and falls back (e.g. skips repair,
or answers from the sources only) instead of losing the task.

    budget = Budget.interactive()
    plan = await budget.run(acall("plan", ...), "plan", cap=15)
    if budget.can_afford(20): ...repair...
"""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Awaitable, Callable, TypeVar

T = TypeVar("T")

INTERACTIVE_SECONDS = 55.0     # an interactive request must finish under 60 s
BATCH_TASK_SECONDS = 150.0     # one task of tasks.json (run.py batch); run.py's 42-min guard still applies
FINISH_RESERVE = 3.0           # kept for finalisation (citation check, table, entry): never spent by steps


class BudgetExhausted(TimeoutError):
    """The workflow's time is out (or a step hit its cap). `step` names the step that was stopped."""

    def __init__(self, step: str, message: str = ""):
        super().__init__(message or f"time budget exhausted at step «{step}»")
        self.step = step


class Budget:
    def __init__(self, seconds: float | None, clock: Callable[[], float] = time.monotonic,
                 reserve: float = FINISH_RESERVE):
        if seconds is not None and seconds <= 0:
            raise ValueError("a budget needs a positive number of seconds")
        self.unlimited = seconds is None
        self.total = float(seconds) if seconds is not None else None
        self.reserve = min(float(reserve), self.total / 2) if self.total is not None else 0.0
        self._clock = clock
        self._start = clock()
        self.deadline = self._start + self.total if self.total is not None else float("inf")

    @classmethod
    def no_deadline(cls, **kw) -> "Budget":
        """A workflow budget that does not expire (used by document Check)."""
        return cls(None, **kw)

    @classmethod
    def interactive(cls, **kw) -> "Budget":
        """AGENT_TIME_BUDGET seconds (default 55): one Ask / Check / Draft request from the UI or the CLI."""
        return cls(float(os.environ.get("AGENT_TIME_BUDGET") or INTERACTIVE_SECONDS), **kw)

    @classmethod
    def batch_task(cls, **kw) -> "Budget":
        """AGENT_TASK_BUDGET seconds (default 150): one task of the challenge's task file (Pipeline.solve).
        Larger than the interactive budget: the batch is judged on the whole run (45 min), not per request."""
        return cls(float(os.environ.get("AGENT_TASK_BUDGET") or BATCH_TASK_SECONDS), **kw)

    # ------------------------------------------------------------ reading
    def elapsed(self) -> float:
        return self._clock() - self._start

    def remaining(self) -> float:
        """Seconds left before the deadline (never negative)."""
        return max(0.0, self.deadline - self._clock())

    def usable(self) -> float:
        """Seconds a step may still spend (the remaining time minus the finishing reserve)."""
        return max(0.0, self.remaining() - self.reserve)

    @property
    def expired(self) -> bool:
        return self.usable() <= 0

    def can_afford(self, seconds: float) -> bool:
        """Is there room for an optional step expected to take about `seconds`? (e.g. repair, a 2nd search)"""
        return self.usable() >= seconds

    def check(self, step: str) -> None:
        """Raise BudgetExhausted if no time is left for `step`."""
        if self.expired:
            raise BudgetExhausted(step)

    # ------------------------------------------------------------ running
    def timeout_for(self, cap: float | None = None) -> float:
        t = self.usable()
        return t if cap is None else min(t, float(cap))

    async def run(self, aw: Awaitable[T], step: str, cap: float | None = None) -> T:
        """Await `aw` within min(cap, usable time). Raises BudgetExhausted (and cancels `aw`) on timeout."""
        if self.unlimited and cap is None:
            return await aw
        t = self.timeout_for(cap)
        if t <= 0:
            if asyncio.iscoroutine(aw):
                aw.close()                              # never started: avoid "coroutine was never awaited"
            raise BudgetExhausted(step)
        try:
            return await asyncio.wait_for(aw, timeout=t)
        except asyncio.TimeoutError as e:
            raise BudgetExhausted(step, f"step «{step}» stopped after {t:.1f}s "
                                        f"({'step cap' if cap is not None and cap <= t else 'deadline'})") from e

    def child(self, seconds: float | None = None, fraction: float | None = None) -> "Budget":
        """A sub-budget (e.g. per clause, per section) that never ends after this one."""
        if self.unlimited:
            return Budget.no_deadline(clock=self._clock)
        avail = self.usable()
        want = avail if seconds is None and fraction is None else \
            (seconds if seconds is not None else avail * float(fraction))
        b = Budget(max(min(want, avail), 1e-3), clock=self._clock, reserve=0.0)
        return b

    def as_dict(self) -> dict[str, Any]:
        if self.unlimited:
            return {"total_s": None, "elapsed_s": round(self.elapsed(), 2), "remaining_s": None,
                    "unlimited": True}
        return {"total_s": round(self.total, 2), "elapsed_s": round(self.elapsed(), 2),
                "remaining_s": round(self.remaining(), 2), "unlimited": False}
