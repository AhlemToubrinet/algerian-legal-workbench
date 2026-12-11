"""Runtime: the async-safe way for agentic code to use the existing RAG service.

rag is synchronous and must stay so: Searcher loads torch models, reads SQLite and Chroma, and calls
`asyncio.run(aembed(...))` inside its vector search (rag/retriever.py). Calling it on a running event loop
would fail ("asyncio.run() cannot be called from a running event loop"). The runtime therefore:

  - runs every rag call in a worker thread (asyncio.to_thread), where there is no running loop;
  - serialises those calls with one lock (one reranker / encoder / SQLite connection shared by all tasks);
  - owns ONE Searcher + ContextBuilder per process, loaded on first use (loading takes 40 s to minutes);
  - never re-implements retrieval: it only calls ContextBuilder.retrieve / build and the SourcePool.

    rt = get_runtime()
    res = await rt.retrieve("missions de l'agence", lang="fr")          # Searcher result dict
    sources, res = await rt.build(question)                             # ContextBuilder.build
    pool = rt.new_pool("fr");  await rt.add_evidence(pool, res["results"][:3])

Sync entry points (Pipeline, run.py) start async code with run_sync(), which refuses to nest event loops.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable, Coroutine, TypeVar

from rag.settings import Settings

from .sources import SourcePool

log = logging.getLogger("workbench")
T = TypeVar("T")


class RetrievalError(RuntimeError):
    """A rag call failed (missing data, model error, SQLite error…). The original error is chained."""


class Runtime:
    def __init__(self, settings: Settings | None = None, searcher=None, context=None):
        """Pass `searcher` / `context` to reuse already-loaded objects (e.g. Pipeline's, or fakes in tests)."""
        self.cfg = settings or Settings.from_env()
        self._searcher = searcher
        self._context = context
        self._lock = threading.Lock()          # one rag call at a time (shared models and connection)
        self._load_lock = threading.Lock()

    # ------------------------------------------------------------ loading (blocking, once)
    def _load(self) -> None:
        with self._load_lock:
            if self._context is not None:
                return
            if self._searcher is None:
                from rag.retriever import Searcher       # heavy: imported only when really needed
                for p, what in ((self.cfg.db_path, "jo.sqlite"), (self.cfg.chroma_path, "chroma folder")):
                    if not Path(p).exists():
                        raise FileNotFoundError(f"{what} not found at {p}")
                t0 = time.time()
                self._searcher = Searcher(self.cfg.db_path, self.cfg.chroma_path, device=self.cfg.device or None)
                log.info("runtime: retriever ready on %s in %.0fs", self._searcher.device, time.time() - t0)
            from rag.context import ContextBuilder
            self._context = ContextBuilder(self._searcher, self.cfg)

    @property
    def loaded(self) -> bool:
        return self._context is not None

    @property
    def context(self):
        """The shared ContextBuilder (loads the retriever on first access; blocking)."""
        if self._context is None:
            self._load()
        return self._context

    @property
    def searcher(self):
        return self.context.S

    # ------------------------------------------------------------ the adapter
    def _locked(self, fn: Callable[..., T], *args, **kwargs) -> T:
        with self._lock:
            return fn(*args, **kwargs)

    async def blocking(self, fn: Callable[..., T], *args, **kwargs) -> T:
        """Run a blocking rag call in a worker thread, one at a time. Errors become RetrievalError.
        Cancellation (a budget timeout) stops the wait, not the thread: the call finishes in the background
        and its result is dropped."""
        try:
            return await asyncio.to_thread(self._locked, fn, *args, **kwargs)
        except asyncio.CancelledError:
            raise
        except RetrievalError:
            raise
        except Exception as e:
            raise RetrievalError(f"{getattr(fn, '__name__', 'rag call')} failed: {type(e).__name__}: {e}") from e

    async def ensure_loaded(self) -> None:
        """Load the retriever now (in a thread), e.g. at start-up, instead of on the first request."""
        if not self.loaded:
            await self.blocking(self._load)

    # ------------------------------------------------------------ rag operations (async)
    async def retrieve(self, query: str, lang: str | None = None, n: int | None = None) -> dict:
        """ContextBuilder.retrieve: {query, lang, refs, candidates, confident, best_prob, timing, results}."""
        await self.ensure_loaded()
        return await self.blocking(self._context.retrieve, query, n=n, lang=lang)

    async def build(self, question: str, n: int | None = None, lang: str | None = None) -> tuple[list[dict], dict]:
        """ContextBuilder.build: (sources tagged S1..Sn, retrieval result). Use a SourcePool to merge several."""
        await self.ensure_loaded()
        return await self.blocking(self._context.build, question, n=n, lang=lang)

    def new_pool(self, lang: str, max_sources: int | None = None) -> SourcePool:
        """A SourcePool bound to the shared ContextBuilder. Creating it does not load anything."""
        return SourcePool(_LazyBuilder(self), lang, max_sources=max_sources)

    async def add_evidence(self, pool: SourcePool, evidences: list[dict]) -> list[str | None]:
        """pool.add_evidence in a thread (it reads SQLite to make each article legally complete)."""
        await self.ensure_loaded()
        return await self.blocking(pool.add_evidence, evidences)

    async def add_sources(self, pool: SourcePool, sources: list[dict]) -> list[str | None]:
        """pool.add_sources (re-tags ContextBuilder output) in a thread."""
        return await self.blocking(pool.add_sources, sources)

    async def text_row(self, text_id: str) -> Any:
        await self.ensure_loaded()
        return await self.blocking(self._context.text_row, text_id)


class _LazyBuilder:
    """Forwards the SourcePool's builder calls to the runtime's ContextBuilder, loading it on first use."""

    def __init__(self, rt: Runtime):
        self._rt = rt

    def current_version(self, ev):
        return self._rt.context.current_version(ev)

    def text_info(self, text_id):
        return self._rt.context.text_info(text_id)

    def format_source(self, tag, ev, cv, info, lang, seen):
        return self._rt.context.format_source(tag, ev, cv, info, lang, seen)


# ---------------------------------------------------------------- one runtime per process
_runtime: Runtime | None = None
_runtime_lock = threading.Lock()


def get_runtime() -> Runtime:
    global _runtime
    with _runtime_lock:
        if _runtime is None:
            _runtime = Runtime()
        return _runtime


def set_runtime(rt: Runtime | None) -> Runtime | None:
    """Install a runtime (Pipeline shares its loaded searcher this way; tests install fakes). Returns the old one."""
    global _runtime
    with _runtime_lock:
        old, _runtime = _runtime, rt
        return old


def run_sync(coro: Coroutine[Any, Any, T]) -> T:
    """Run an async workflow from synchronous code (Pipeline, run.py). Never nests event loops: when the caller's
    thread already runs one (Jupyter, an async server calling sync code), the workflow runs on its own loop in a
    separate thread and this call waits for it. Async callers should simply `await` the coroutine."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="workflow") as pool:
        return pool.submit(asyncio.run, coro).result()
