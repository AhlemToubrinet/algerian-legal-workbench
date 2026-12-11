"""Small helpers every shared component uses: run a step within the budget (if any) and trace it (if any)."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Awaitable, Iterator, TypeVar

from ..budget import Budget
from ..trace import Trace

T = TypeVar("T")

# Fixed caps (seconds) only for the short, optional model steps; the workflow budget can only shorten them.
# The main generation steps (answer, analyze, draft, repair) are limited by the workflow budget alone.
# Retrieval is NEVER timed out: it runs in a worker thread that a timeout cannot stop, so cutting it would only
# throw its result away while it keeps holding the rag lock (see researcher.py).
CAPS = {"guard": 10.0, "plan": 15.0, "outline": 15.0, "verify": 15.0}


async def within(aw: Awaitable[T], step: str, budget: Budget | None, cap: float | None = None) -> T:
    """Await `aw` under the workflow budget when there is one (cap defaults to CAPS[step])."""
    if budget is None:
        return await aw
    return await budget.run(aw, step, cap=CAPS.get(step.rsplit(".", 1)[-1]) if cap is None else cap)


@contextmanager
def traced(trace: Trace | None, name: str, **meta) -> Iterator[dict]:
    """trace.step(...) when tracing, else a plain dict that is thrown away."""
    if trace is None:
        yield dict(meta)
    else:
        with trace.step(name, **meta) as s:
            yield s
