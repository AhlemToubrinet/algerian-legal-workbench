"""The whole inference in one object.

    from workbench import Pipeline
    p = Pipeline()                                  # loads Chroma, SQLite, embedder, reranker, LLM (gateway)
    r = p.ask("ما هي مهام الوكالة الجزائرية لترقية الاستثمار؟")
    print(r["final_markdown"])
    entry, full = p.solve({"id": "q01", "question": "…"})   # one task of the task file -> answers.json entry

Three kinds of task (the challenge's task file):
  question  retrieve -> make each article legally complete -> LLM answer -> citation check
  document  read the file -> LLM plans the legal questions -> retrieve for each -> LLM findings -> check
  brief     LLM plans the legal questions -> retrieve for each -> LLM draft -> check
Every step is recorded in result["steps"] (the work is shown), and every result is saved in outputs/.
"""
from __future__ import annotations

import datetime
import json
import logging
import re
import time
from pathlib import Path

from .ask import SYSTEM_ASK, ask_prompt
from .check import SYSTEM_CHECK, read_document
from .draft import SYSTEM_DRAFT
from .gateway import split_thinking
from .labels import T
from .prompts import PLAN_PROMPT, plan_prompt, task_prompt
from .retrieval import ContextBuilder
from .retrieval.search import LABELS, detect_lang
from .settings import Settings
from .verify import citations

log = logging.getLogger("workbench")
REFUSED_RX = re.compile(r"^\s*\**\[?REFUSED\]?\**\s*", re.I)


class Pipeline:
    def __init__(self, settings: Settings | None = None, use_llm: bool = True):
        from .retrieval.search import Searcher
        self.cfg = settings or Settings.from_env()
        for p, what in ((self.cfg.db_path, "jo.sqlite"), (self.cfg.chroma_path, "chroma folder")):
            if not Path(p).exists():
                raise FileNotFoundError(f"{what} not found at {p}")
        t0 = time.time()
        self.searcher = Searcher(self.cfg.db_path, self.cfg.chroma_path, device=self.cfg.device or None)
        self.context = ContextBuilder(self.searcher, self.cfg)
        log.info("retriever ready on %s in %.0fs (%s)", self.searcher.device, time.time() - t0,
                 {l: c.count() for l, c in self.searcher.cols.items()})
        self.llm = None
        if use_llm:
            from .gateway import LLM
            self.llm = LLM(self.cfg)
            log.info("llm: %s", self.llm.name)

    # ================================================================ tasks
    def ask(self, question: str, n: int | None = None, lang: str | None = None, use_llm: bool = True,
            save: bool = True) -> dict:
        """A question about Algerian law."""
        t0 = time.time()
        sources, res = self.context.build(question, n=n, lang=lang)
        steps = [{"step": "retrieve", "query": question, "found": ContextBuilder.summary(sources),
                  "confident": res["confident"]}]
        for line in steps[0]["found"]:
            log.info("  %s", line)
        prompt = ask_prompt(question, sources, res)
        return self._finish("question", question, res["lang"], sources, SYSTEM_ASK, prompt, steps, t0,
                            use_llm, save, extra={"confident": res["confident"], "best_prob": res["best_prob"]})

    def check_document(self, path: str | Path, instruction: str, use_llm: bool = True, save: bool = True) -> dict:
        """A document checked against the law, following the instruction."""
        t0 = time.time()
        text = read_document(path)
        log.info("document %s: %d chars", Path(path).name, len(text))
        return self._task("document", instruction, text, t0, use_llm, save, source_name=str(path))

    def draft_brief(self, brief: str, instruction: str, use_llm: bool = True, save: bool = True) -> dict:
        """A draft written from a brief."""
        return self._task("brief", instruction, brief, time.time(), use_llm, save)

    def solve(self, task: dict, base_dir: str | Path = ".", use_llm: bool = True, save: bool = True):
        """One task of the task file -> (answers.json entry, full result)."""
        tid = task.get("id", "?")
        try:
            if task.get("question"):
                r = self.ask(task["question"], use_llm=use_llm, save=save)
            elif task.get("document"):
                r = self.check_document(Path(base_dir) / task["document"], task.get("instruction", ""), use_llm, save)
            elif task.get("brief"):
                r = self.draft_brief(task["brief"], task.get("instruction", ""), use_llm, save)
            else:
                raise ValueError("task has no question, document or brief")
        except Exception as e:
            log.exception("task %s failed", tid)
            return {"id": tid, "answer": f"Error: {type(e).__name__}: {e}", "refused": True, "citations": [],
                    "passages": []}, {"id": tid, "error": f"{type(e).__name__}: {e}"}
        return {"id": tid, **r["entry"]}, r

    # ================================================================ document / brief: plan -> retrieve -> write
    def _task(self, kind, instruction, material, t0, use_llm, save, source_name=None):
        lang = detect_lang(instruction or material[:2000])
        steps = []
        plan = self._plan(kind, instruction, material, lang) if use_llm and self.llm else None
        queries = (plan or {}).get("queries") or [instruction or material[:300]]
        lang = (plan or {}).get("language") if (plan or {}).get("language") in ("ar", "fr") else lang
        steps.append({"step": "plan", "summary": (plan or {}).get("summary"), "queries": queries,
                      "planned_by": "llm" if plan else "fallback (instruction used as the query)"})
        # retrieve for each legal question, keep the best distinct articles
        pool: dict[str, dict] = {}
        for q in queries[: self.cfg.max_queries]:
            res = self.context.retrieve(q, n=self.cfg.per_query, lang=lang)
            got = res["results"][: self.cfg.per_query]
            steps.append({"step": "retrieve", "query": q, "found": [e["citation"] for e in got],
                          "confident": res["confident"]})
            log.info("  query «%s» -> %s", q[:80], [e["citation"] for e in got])
            for e in got:
                key = e.get("part_id") or e["chunk_id"]
                if key not in pool or e["prob"] > pool[key]["prob"]:
                    pool[key] = e
        evs = sorted(pool.values(), key=lambda e: -e["prob"])[: self.cfg.task_sources]
        sources = self.context.complete(evs, lang)
        for line in ContextBuilder.summary(sources):
            log.info("  %s", line)
        system = SYSTEM_CHECK if kind == "document" else SYSTEM_DRAFT
        prompt = task_prompt(kind, instruction, material, sources, lang)
        request = f"[{kind}] {instruction}" + (f" ({Path(source_name).name})" if source_name else "")
        return self._finish(kind, request, lang, sources, system, prompt, steps, t0, use_llm, save)

    def _plan(self, kind, instruction, material, lang) -> dict | None:
        try:
            answer, _, _ = self.llm.complete(PLAN_PROMPT, plan_prompt(kind, instruction, material))
            m = re.search(r"\{.*\}", answer, re.S)
            plan = json.loads(m.group(0)) if m else None
            if plan and isinstance(plan.get("queries"), list):
                plan["queries"] = [str(q) for q in plan["queries"] if str(q).strip()][: self.cfg.max_queries]
                return plan
        except Exception as e:
            log.warning("planning failed (%s): using the instruction as the query", e)
        return None

    # ================================================================ common end: LLM -> check -> result
    def _finish(self, kind, request, lang, sources, system, prompt, steps, t0, use_llm, save, extra=None):
        if len(prompt) > self.cfg.max_prompt_chars:
            log.warning("prompt is %d chars: may not fit the model's context (lower n_sources or annex_chars)", len(prompt))
        t1 = time.time()
        answer, reasoning, llm_info, error = "", "", {}, None
        if use_llm and self.llm is not None and sources:
            try:
                answer, reasoning, llm_info = self.llm.complete(system, prompt)
                if "</think>" in answer or "<think>" in answer:     # belt and braces: no reasoning in the answer
                    answer, more = split_thinking(answer)
                    reasoning = (reasoning + "\n" + more).strip()
            except Exception as e:                       # never lose the task: fall back to the sources
                error = f"{type(e).__name__}: {e}"
                log.error("llm failed: %s", error)
        if not answer:
            answer = citations.fallback_answer(sources, lang) if sources else ""
            llm_info["fallback"] = True
        refused = bool(REFUSED_RX.match(answer)) or not sources
        answer = REFUSED_RX.sub("", answer, count=1).strip() if refused else answer
        chk = citations.check(answer, sources)
        final = citations.link(answer, chk["links"])
        if sources and not refused:
            final += f"\n\n{T[lang]['sources_title']}\n\n" + citations.table(sources, chk, lang)
        if chk["unknown"]:
            log.warning("unknown citations in the answer: %s", chk["unknown"])
        steps.append({"step": "write", "model": llm_info.get("model"), "fallback": bool(llm_info.get("fallback")),
                      "cited": chk["cited"], "unknown_citations": chk["unknown"], "refused": refused})
        entry = self.answer_entry(final, refused, sources, chk)
        result = {
            "kind": kind, "request": request, "lang": lang, "answer": answer, "final_markdown": final,
            "refused": refused, "entry": entry, "citations": citations.citation_list(sources, chk),
            "check": {k: v for k, v in chk.items() if k != "links"}, "steps": steps, "llm": llm_info, "error": error,
            "reasoning": reasoning, "prompt": prompt, **(extra or {}),
            "timing": {"retrieval_context": round(t1 - t0, 2), "llm": round(time.time() - t1, 2),
                       "total": round(time.time() - t0, 2)},
        }
        log.info("%s done in %.1fs (retrieval+context %.1fs, llm %.1fs) | refused=%s | cited %s", kind,
                 result["timing"]["total"], result["timing"]["retrieval_context"], result["timing"]["llm"],
                 refused, chk["cited"])
        if save:
            result["saved_to"] = str(self.save(result))
        return result

    # ================================================================ answers.json entry
    def short_cite(self, text_id: str) -> str:
        """The text by its type and number («مرسوم تنفيذي رقم 24-111»); the date when it has no number."""
        t = self.context.text_row(text_id)
        if t is None:
            return text_id
        lang = t["lang"]
        label = t["type_label"] or LABELS[lang].get(t["type_code"] or "", t["type_code"] or "")
        if t["number"]:
            return f"{label} {'رقم' if lang == 'ar' else 'n°'} {t['number']}"
        return f"{label} {'مؤرخ في' if lang == 'ar' else 'du'} {t['signed_date']}"

    def answer_entry(self, final_markdown, refused, sources, chk) -> dict:
        """{"answer", "refused", "citations": [{"text", "article"}], "passages": [ids]} (the challenge format).
        Citations = the sources the answer cites (all sources if it cites none)."""
        used = [(tag, ev) for tag, ev, _ in citations.rows(sources) if tag in chk["cited"]] or \
               [(tag, ev) for tag, ev, _ in citations.rows(sources)]
        cites, passages = [], []
        for _, ev in ([] if refused else used):
            part = self.context.db.execute("SELECT label, kind FROM parts WHERE part_id=?",
                                           ((ev.get("part_id") or "").split(",")[0],)).fetchone()
            c = {"text": self.short_cite(ev["text_id"]), "article": part["label"] if part and part["kind"] == "article" else ""}
            if c not in cites:
                cites.append(c)
            passages += [p for p in (ev.get("part_id") or ev["chunk_id"]).split(",") if p and p not in passages]
        return {"answer": final_markdown, "refused": refused, "citations": cites, "passages": passages}

    def save(self, result: dict) -> Path:
        self.cfg.out_dir.mkdir(parents=True, exist_ok=True)
        f = self.cfg.out_dir / f"{datetime.datetime.now():%Y%m%d-%H%M%S-%f}.json"
        f.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return f
