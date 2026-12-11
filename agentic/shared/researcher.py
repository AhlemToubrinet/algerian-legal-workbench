"""Researcher: retrieval through the existing RAG (via the runtime), into the workflow's SourcePool.

    out = await research(["délai de dépôt", "autorité compétente"], pool, rt, per_query=3, max_new=6, budget=b)
    out.tags                 # tags added (or already present) for the chosen sources
    out.low_confidence       # queries whose best result was weak (rag's `confident` flag)

Same selection as Pipeline._task: every query is retrieved, the best `per_query` results of each are
pooled, de-duplicated by article (best probability kept), and the best `max_new` overall are added
to the pool (so only the chosen ones are made legally complete). For one question (Ask), use
`research([question], pool, rt, per_query=n, max_new=n)`: the same as ContextBuilder.build.

Time: retrieval is never cut by a timeout (rag runs in a worker thread that cannot be stopped; a timeout would
only discard the result while the search keeps the rag lock). The budget decides only whether to START a query:
the first query of a call always runs (without sources there is no grounded answer); later queries are skipped
once the budget is spent. A failed query is recorded and skipped; the other queries still run. Calling
research() again later (e.g. during repair) adds new sources with new tags and never changes existing tags.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..budget import Budget
from ..runtime import RetrievalError, Runtime
from ..sources import SourcePool, source_key
from ..trace import Trace
from ._common import traced


@dataclass
class ResearchResult:
    tags: list[str] = field(default_factory=list)            # pool tags of the chosen sources, best first
    by_query: dict[str, list[str]] = field(default_factory=dict)   # query -> citations found
    low_confidence: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    lang: str | None = None
    best_prob: float | None = None

    @property
    def confident(self) -> bool:
        """At least one query found a strongly relevant source."""
        return bool(self.by_query) and len(self.low_confidence) < len(self.by_query)


async def research(queries: list[str], pool: SourcePool, rt: Runtime, *, per_query: int = 3,
                   max_new: int | None = 6, budget: Budget | None = None, trace: Trace | None = None
                   ) -> ResearchResult:
    out = ResearchResult(lang=pool.lang)
    candidates: dict[str, dict] = {}
    for i, q in enumerate([q for q in dict.fromkeys(queries) if q and q.strip()]):
        if i > 0 and budget is not None and budget.expired:
            out.failed.append(q)
            if trace is not None:
                trace.skip("retrieve", reason="time budget spent", query=q)
            continue
        with traced(trace, "retrieve", query=q) as s:
            try:
                res = await rt.retrieve(q, lang=pool.lang, n=per_query)
            except RetrievalError as e:
                out.failed.append(q)
                s["skipped_reason"] = f"{type(e).__name__}: {e}"
                continue
            got = res["results"][:per_query]
            out.by_query[q] = [e["citation"] for e in got]
            if not res.get("confident", True):
                out.low_confidence.append(q)
            if res.get("best_prob") is not None:
                out.best_prob = max(out.best_prob or 0.0, res["best_prob"])
            for ev in got:
                k = source_key(ev)
                if k not in candidates or (ev.get("prob") or 0) > (candidates[k].get("prob") or 0):
                    candidates[k] = ev
            s.update({"found": out.by_query[q], "confident": res.get("confident")})
    chosen = sorted(candidates.values(), key=lambda e: -(e.get("prob") or 0))
    already = [e for e in chosen if source_key(e) in {source_key(x["ev"]) for x in pool.sources}]
    new = [e for e in chosen if e not in already]
    if max_new is not None:
        new = new[:max_new]
    if already or new:
        with traced(trace, "complete_sources", n=len(new)) as s:
            try:                                       # not timed out either (same reason as retrieval)
                tags = await rt.add_evidence(pool, already + new)
                out.tags = [t for t in tags if t]
            except RetrievalError as e:
                s["skipped_reason"] = f"{type(e).__name__}: {e}"
            s["tags"] = out.tags
    return out
