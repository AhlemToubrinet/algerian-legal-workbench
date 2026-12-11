"""Runtime (agentic/runtime.py): blocking rag calls from async code, one at a time, errors, loading, run_sync."""
import asyncio
import threading
import time

import pytest

from agentic import runtime as R
from fixtures.legal_sources import FakeBuilder, completed, evidence


class SlowContext(FakeBuilder):
    """A ContextBuilder whose retrieval blocks like the real one and, like Searcher._vector, calls asyncio.run."""

    def __init__(self, delay=0.15):
        super().__init__()
        self.delay = delay
        self.active = 0
        self.max_active = 0
        self.threads = set()
        self._m = threading.Lock()

    def retrieve(self, question, n=None, lang=None):
        with self._m:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        self.threads.add(threading.get_ident())
        try:
            asyncio.run(asyncio.sleep(0))          # what rag does internally (aembed): only legal off the loop
            time.sleep(self.delay)
            if question == "boom":
                raise ValueError("index broken")
            return {"query": question, "lang": lang or "fr", "confident": True, "best_prob": 0.9,
                    "results": evidence("A", "B")[: n or 2]}
        finally:
            with self._m:
                self.active -= 1

    def build(self, question, n=None, lang=None):
        res = self.retrieve(question, n=n, lang=lang)
        return completed("A", "B")[: n or 2], res


def test_retrieve_runs_off_the_event_loop():
    ctx = SlowContext()
    rt = R.Runtime(context=ctx)

    async def main():
        return await rt.retrieve("délai de dépôt", lang="fr"), threading.get_ident()

    res, loop_thread = asyncio.run(main())
    assert res["results"][0]["part_id"] == "fr-T1-a5"
    assert loop_thread not in ctx.threads           # ran in a worker thread


def test_rag_calls_are_serialised_but_the_loop_stays_free():
    ctx = SlowContext(delay=0.2)
    rt = R.Runtime(context=ctx)
    ticks = []

    async def ticker():
        for _ in range(10):
            ticks.append(time.monotonic())
            await asyncio.sleep(0.03)

    async def main():
        await asyncio.gather(rt.retrieve("a"), rt.retrieve("b"), rt.retrieve("c"), ticker())

    t0 = time.monotonic()
    asyncio.run(main())
    assert ctx.max_active == 1                       # never two rag calls at once (shared models)
    assert time.monotonic() - t0 >= 0.55             # 3 x 0.2 s, one after the other
    assert len(ticks) == 10                          # the event loop kept running meanwhile


def test_errors_become_retrieval_errors():
    rt = R.Runtime(context=SlowContext(delay=0))
    with pytest.raises(R.RetrievalError) as e:
        asyncio.run(rt.retrieve("boom"))
    assert isinstance(e.value.__cause__, ValueError) and "index broken" in str(e.value)


def test_missing_data_is_reported_when_loading(tmp_path):
    from rag.settings import Settings
    cfg = Settings(db_path=tmp_path / "nope.sqlite", chroma_path=tmp_path / "nochroma")
    rt = R.Runtime(settings=cfg)
    assert not rt.loaded                             # constructing the runtime loads nothing
    with pytest.raises(R.RetrievalError) as e:
        asyncio.run(rt.retrieve("x"))
    assert isinstance(e.value.__cause__, FileNotFoundError)


def test_build_and_pool_through_the_runtime():
    rt = R.Runtime(context=SlowContext(delay=0))

    async def main():
        sources, res = await rt.build("q")
        pool = rt.new_pool("fr")
        t1 = await rt.add_sources(pool, sources)
        t2 = await rt.add_evidence(pool, evidence("C", "A"))
        return pool, t1, t2

    pool, t1, t2 = asyncio.run(main())
    assert t1 == ["S1", "S2"] and t2 == ["S3", "S1"]
    assert pool.applicable("S2").tag == "S2-R"


def test_new_pool_does_not_load_the_retriever(tmp_path):
    from rag.settings import Settings
    rt = R.Runtime(settings=Settings(db_path=tmp_path / "x", chroma_path=tmp_path / "y"))
    pool = rt.new_pool("ar")
    assert len(pool) == 0 and not rt.loaded


def test_a_timeout_does_not_break_the_runtime():
    ctx = SlowContext(delay=0.3)
    rt = R.Runtime(context=ctx)

    async def main():
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(rt.retrieve("slow"), timeout=0.05)
        return await rt.retrieve("again")            # waits for the abandoned call, then runs

    assert asyncio.run(main())["query"] == "again"


def test_shared_runtime_and_set_runtime():
    fake = R.Runtime(context=SlowContext(delay=0))
    old = R.set_runtime(fake)
    try:
        assert R.get_runtime() is fake
    finally:
        R.set_runtime(old)


def test_run_sync_never_nests_event_loops():
    async def inner():
        return threading.get_ident(), asyncio.get_running_loop()

    tid, _ = R.run_sync(inner())
    assert tid == threading.get_ident()                      # no loop running: asyncio.run in this thread

    async def outer():                                       # e.g. Jupyter: a loop already runs in this thread
        my_loop = asyncio.get_running_loop()
        other_tid, other_loop = R.run_sync(inner())
        return other_tid != threading.get_ident() and other_loop is not my_loop

    assert asyncio.run(outer())                              # ran on its own loop, in another thread
