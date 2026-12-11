"""The whole inference in one object: the public, synchronous entry point (run.py, notebooks, later the API).

    from agentic import Pipeline
    p = Pipeline()                                  # loads Chroma, SQLite, embedder, reranker (once)
    r = p.ask("ما هي مهام الوكالة الجزائرية لترقية الاستثمار؟")
    print(r["final_markdown"])
    entry, full = p.solve({"id": "q01", "question": "…"})   # one task of the task file -> answers.json entry

Pipeline delegates every task to the coordinator (agentic/graph.py), which runs the feature workflow:
  question  agentic/ask/agent.py     guard -> research -> answer -> verify -> repair -> finalize
  document  agentic/check/agent.py   read -> guard -> clauses -> plan -> research -> analyze -> validate -> report
  brief     agentic/draft/agent.py   guard -> plan -> outline -> research -> draft -> verify -> repair -> .docx
Every step is recorded in result["steps"] (the work is shown); every result is saved in outputs/.
The loaded searcher is shared with the async runtime (agentic/runtime.py): the models are loaded once.
"""
from __future__ import annotations

import datetime
import json
import logging
import time
from pathlib import Path

from gateway import describe
from rag import ContextBuilder
from rag.settings import Settings

from . import graph
from .budget import Budget
from .runtime import Runtime, run_sync, set_runtime
from .shared.finalize import answer_entry as _answer_entry, short_cite as _short_cite

log = logging.getLogger("workbench")
RETRIEVAL_STEPS = {"retrieve", "complete_sources"}


class Pipeline:
<<<<<<< Updated upstream
    def __init__(self, settings: Settings | None = None, use_llm: bool = True, runtime: Runtime | None = None):
        """`runtime`: reuse an existing Runtime (tests pass one with a fake retriever); otherwise the retriever
        is loaded here, as before, and shared with the process-wide runtime."""
        self.cfg = settings or (runtime.cfg if runtime else Settings.from_env())
        if runtime is None:
            from rag.retriever import Searcher
            for p, what in ((self.cfg.db_path, "jo.sqlite"), (self.cfg.chroma_path, "chroma folder")):
                if not Path(p).exists():
                    raise FileNotFoundError(f"{what} not found at {p}")
            t0 = time.time()
            searcher = Searcher(self.cfg.db_path, self.cfg.chroma_path, device=self.cfg.device or None)
            log.info("retriever ready on %s in %.0fs (%s)", searcher.device, time.time() - t0,
                     {l: c.count() for l, c in searcher.cols.items()})
            runtime = Runtime(self.cfg, searcher=searcher, context=ContextBuilder(searcher, self.cfg))
            set_runtime(runtime)
        self.rt = runtime
        self.context = runtime.context
        self.searcher = self.context.S
=======
    def __init__(self, settings: Settings | None = None, use_llm: bool = True):
        from rag.retriever import Searcher
        self.cfg = settings or Settings.from_env()
        for p, what in ((self.cfg.db_path, "jo.sqlite"), (self.cfg.chroma_path, "chroma folder")):
            if not Path(p).exists():
                raise FileNotFoundError(f"{what} not found at {p}")
        t0 = time.time()
        self.searcher = Searcher.from_settings(self.cfg)
        self.context = ContextBuilder(self.searcher, self.cfg)
        log.info("retriever ready on %s in %.0fs (%s)", self.searcher.device, time.time() - t0,
                 {l: c.count() for l, c in self.searcher.cols.items()})
>>>>>>> Stashed changes
        self.llm_ready = use_llm                  # the model is called through the gateway (acall)
        if use_llm:
            log.info("llm: %s", describe())

    # ================================================================ tasks
    def ask(self, question: str, n: int | None = None, lang: str | None = None, use_llm: bool = True,
            save: bool = True) -> dict:
        """A question about Algerian law."""
        opts = {"n": n} if n else {}
        return self._run({"question": question, **({"lang": lang} if lang else {})}, ".", use_llm, save,
                         request=question, **opts)

    def check_document(self, path: str | Path, instruction: str, use_llm: bool = True, save: bool = True) -> dict:
        """A document checked against the law, clause by clause, following the instruction."""
        p = Path(path)
        return self._run({"document": p.name, "instruction": instruction}, p.parent, use_llm, save,
                         request=f"[document] {instruction} ({p.name})")

    def draft_brief(self, brief: str, instruction: str, use_llm: bool = True, save: bool = True) -> dict:
        """A draft written from a brief (and a .docx in outputs/documents/)."""
        return self._run({"brief": brief, "instruction": instruction}, ".", use_llm, save,
                         request=f"[brief] {instruction}")

    def solve(self, task: dict, base_dir: str | Path = ".", use_llm: bool = True, save: bool = True):
        """One task of the task file -> (answers.json entry, full result)."""
        tid = task.get("id", "?")
        try:
            graph.task_kind(task)
            r = self._run(task, base_dir, use_llm, save, budget=Budget.batch_task())
        except Exception as e:                   # bad task: the batch goes on
            log.exception("task %s failed", tid)
            return {"id": tid, "answer": f"Error: {type(e).__name__}: {e}", "refused": True, "citations": [],
                    "passages": []}, {"id": tid, "error": f"{type(e).__name__}: {e}"}
        return {"id": tid, **r["entry"]}, r

    # ================================================================ common
    def _run(self, task: dict, base_dir, use_llm: bool, save: bool, request: str | None = None,
             budget: Budget | None = None, **options) -> dict:
        """budget: None = Budget.interactive() (ask / check_document / draft_brief); solve passes batch_task()."""
        t0 = time.time()
        use = use_llm and self.llm_ready
        result = run_sync(graph.run_workflow(task, base_dir, rt=self.rt, use_llm=use, budget=budget, **options))
        if request:
            result["request"] = request
        result["prompt"] = (result.get("artifacts") or {}).pop("prompt", None)   # saved locally, never traced
        steps = result.get("steps") or []
        retrieval = sum(s.get("duration_s", 0) for s in steps if s.get("step") in RETRIEVAL_STEPS)
        llm = sum(s.get("duration_s", 0) for s in steps if s.get("llm"))
        result["timing"] = {"retrieval_context": round(retrieval, 2), "llm": round(llm, 2),
                            "total": round(time.time() - t0, 2)}
        log.info("%s done in %.1fs (retrieval %.1fs, llm %.1fs) | refused=%s | cited %s", result.get("kind"),
                 result["timing"]["total"], retrieval, llm, result.get("refused"),
                 (result.get("check") or {}).get("cited"))
        if save:
            result["saved_to"] = str(self.save(result))
        return result

    # ================================================================ answers.json entry
    def short_cite(self, text_id: str) -> str:
        """The text by its type and number («مرسوم تنفيذي رقم 24-111»); see agentic/shared/finalize.py."""
        return _short_cite(self.context, text_id)

    def answer_entry(self, final_markdown, refused, sources, chk) -> dict:
        """The answers.json entry (the challenge format); see agentic/shared/finalize.py."""
        return _answer_entry(self.context, final_markdown, refused, sources, chk)

    def save(self, result: dict) -> Path:
        self.cfg.out_dir.mkdir(parents=True, exist_ok=True)
        f = self.cfg.out_dir / f"{datetime.datetime.now():%Y%m%d-%H%M%S-%f}.json"
        f.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return f
