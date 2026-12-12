"""Entry point: python run.py tasks.json answers.json

Reads the task file (questions, documents with an instruction, briefs) and writes the answer file
({"id", "answer", "refused", "citations": [{"text", "article"}], "passages": [...]} per task).
Run it from the repository root. Other commands:

    python run.py tasks.json answers.json            the challenge run (questions, documents, briefs)
    python run.py ask "ما هي مهام الوكالة الجزائرية لترقية الاستثمار؟"
    python run.py ask                                several questions in a row, the models load once
    python run.py context "missions de l'agence …"   retrieval + legal context only, no LLM
    python run.py check                              data, GPU, models and LLM reachability

Options (any command, before the command name):
    --profile hosted|local|gemini|mock   model: a profile of config/models.yaml (sets MODEL)
    --n-sources N  --device cpu|cuda|gpu  --no-llm  -v
Model and embeddings are chosen by environment variables (see the README, «AI gateway»):
    MODEL=hosted|local|gemini|mock    MODEL_FAST (optional)    EMBEDDING_MODEL (must match the index)
Every other setting can also be given as an environment variable JO_<NAME> (e.g. JO_N_SOURCES=5).
API keys are read from the environment or .env (see .env.example), never written anywhere.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agentic import Settings  # noqa: E402

log = logging.getLogger("workbench")


def setup_logging(out_dir: Path, verbose: bool):
    for s in (sys.stdout, sys.stderr):                 # Arabic on the Windows console
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    (out_dir / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
    root = logging.getLogger("workbench")
    root.handlers.clear()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    root.propagate = False
    for h in (logging.StreamHandler(sys.stderr),
              logging.FileHandler(out_dir / "logs" / f"run-{time.strftime('%Y%m%d-%H%M%S')}.log", encoding="utf-8")):
        h.setFormatter(fmt)
        root.addHandler(h)
    for noisy in ("httpx", "chromadb", "sentence_transformers", "transformers", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def load_tasks(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):                         # tolerate {"tasks": [...]}
        data = data.get("tasks", [])
    tasks = []
    for i, t in enumerate(data, 1):
        if isinstance(t, str):
            t = {"question": t}
        t.setdefault("id", f"t{i:02d}")
        tasks.append(t)
    return tasks


def write_json(path: Path, obj):
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)                                  # atomic: never a half-written answers.json


# ------------------------------------------------------------------ commands
def cmd_batch(args, cfg):
    from agentic import Pipeline
    t_start = time.time()
    tasks_path, out_path = Path(args.tasks), Path(args.answers)
    tasks = load_tasks(tasks_path)
    kinds = {k: sum(1 for t in tasks if t.get(k)) for k in ("question", "document", "brief")}
    log.info("%d tasks %s from %s | budget %.0f min", len(tasks), kinds, tasks_path, cfg.time_budget_s / 60)
    p = Pipeline(cfg, use_llm=not args.no_llm)
    done = {}
    if out_path.exists() and args.resume:              # re-run after a crash: keep finished answers
        done = {a["id"]: a for a in json.loads(out_path.read_text(encoding="utf-8")) if not a.get("_pending")}
        log.info("resuming: %d answers already in %s", len(done), out_path)
    answers = []
    for i, task in enumerate(tasks, 1):
        if task["id"] in done:
            answers.append(done[task["id"]])
            continue
        elapsed = time.time() - t_start
        left = cfg.time_budget_s - elapsed
        # out of time: answer the rest from retrieval only (no LLM), so every task gets an answer
        use_llm = not args.no_llm and left > 60
        kind = next((k for k in ("question", "document", "brief") if task.get(k)), "?")
        log.info("[%d/%d] %s (%s)%s | %.1f min left", i, len(tasks), task["id"], kind,
                 "" if use_llm else " RETRIEVAL ONLY", left / 60)
        entry, full = p.solve(task, base_dir=tasks_path.parent, use_llm=use_llm)
        answers.append(entry)
        write_json(out_path, answers + [{"id": t["id"], "answer": "", "refused": True, "citations": [], "passages": [],
                                         "_pending": True} for t in tasks[i:]])
    write_json(out_path, answers)
    log.info("wrote %d answers to %s in %.1f min (refused: %d)", len(answers), out_path,
             (time.time() - t_start) / 60, sum(a["refused"] for a in answers))


def cmd_ask(args, cfg):
    """One question, or with no question an interactive loop: the models load once, not per question."""
    from agentic import Pipeline
    p = Pipeline(cfg, use_llm=not args.no_llm)

    def answer(q):
        r = p.ask(q, use_llm=not args.no_llm)
        print(r["final_markdown"])
        if args.show_thinking and r.get("reasoning"):
            print("\n--- model reasoning ---\n" + r["reasoning"])
        log.info("saved to %s", r.get("saved_to"))

    if args.question:
        return answer(args.question)
    print("Ready. Type a question and press Enter (empty line, «exit» or Ctrl+C to quit).")
    while True:
        try:
            q = input("\n? ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q or q.lower() in ("exit", "quit", "q"):
            break
        try:
            answer(q)
        except Exception as e:                          # one bad question must not end the session
            log.error("failed: %s: %s", type(e).__name__, e)


def cmd_context(args, cfg):
    from agentic import Pipeline
    p = Pipeline(cfg, use_llm=False)
    sources, res = p.context.build(args.question)
    print(f"[{res['lang']}] confident={res['confident']} best={res['best_prob']}\n")
    for s in sources:
        print(s["block"], "\n" + "=" * 80)


def cmd_check(args, cfg):
    ok = True
    from gateway import describe
    from gateway.config import embedding_model
    print(f"model     : {describe()}")
    print(f"embedding : {embedding_model()}")
    print(f"jo.sqlite : {cfg.db_path} {'OK' if cfg.db_path.exists() else 'MISSING'}")
    print(f"chroma    : {cfg.chroma_path} {'OK' if cfg.chroma_path.exists() else 'MISSING'}")
    v = cfg.chroma_path / "VERSION.txt"
    if v.exists():
        print("            " + v.read_text().strip().replace("\n", " | "))
    try:
        import chromadb
        import torch
        print(f"chromadb  : {chromadb.__version__}")
        print(f"torch     : {torch.__version__} | cuda: {torch.cuda.is_available()}"
              + (f" ({torch.cuda.get_device_name(0)})" if torch.cuda.is_available() else ""))
    except ImportError as e:
        ok = False
        print("missing package:", e)
    if not args.no_llm:
        import asyncio
        from datetime import datetime
        from gateway import TextAnswer, acall, list_models
        try:
            try:
                print(f"llm       : {len(list_models())} models listed by the endpoint")
            except Exception as e:                      # some endpoints do not list models: not fatal
                print(f"llm       : model list not available ({type(e).__name__})")
            # a fresh question each time, so the cache cannot answer for the live endpoint
            out = asyncio.run(acall("check", "Reply with one word.",
                                    f"Say OK. ({datetime.now().isoformat()})", TextAnswer))
            print(f"llm       : answered «{out.answer[:40]}» ({out.info.get('finish_reason')})")
        except Exception as e:
            ok = False
            print(f"llm       : FAILED {type(e).__name__}: {e}")
    if ok and cfg.db_path.exists() and cfg.chroma_path.exists():
        from agentic import Pipeline
        p = Pipeline(cfg, use_llm=False)
        r = p.searcher.search("تعيين المدير العام", k=1)
        print(f"retrieval : OK ({r['timing']['total']:.2f}s) -> {r['results'][0]['citation'] if r['results'] else 'nothing'}")
    print("\nall good" if ok else "\nsomething is missing (see above)")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # «run tasks.json answers.json» (options allowed before): two .json paths and no command -> batch
    if not any(a in ("batch", "ask", "context", "check") for a in argv):
        js = [i for i, a in enumerate(argv) if a.lower().endswith(".json")]
        if len(js) >= 2:
            argv.insert(js[0], "batch")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", help="model: a profile of config/models.yaml, or mock (sets MODEL)")
    ap.add_argument("--n-sources", dest="n_sources", type=int)
    ap.add_argument("--device")
    ap.add_argument("--no-llm", action="store_true", help="retrieval + context only")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("batch", help="tasks.json -> answers.json")
    b.add_argument("tasks")
    b.add_argument("answers")
    b.add_argument("--resume", action="store_true", help="keep answers already in answers.json")
    a = sub.add_parser("ask", help="one question; without one, ask several in a row (models load once)")
    a.add_argument("question", nargs="?")
    a.add_argument("--show-thinking", action="store_true")
    c = sub.add_parser("context", help="retrieval + legal context only")
    c.add_argument("question")
    sub.add_parser("check", help="check data, packages, GPU and LLM")
    args = ap.parse_args(argv)

    if args.profile:
        os.environ["MODEL"] = args.profile          # the one setting that picks the model (see the gateway)
    if args.device:
        os.environ["JO_DEVICE"] = args.device       # the embedding model (gateway) reads it too: one device
    cfg = Settings.from_env(n_sources=args.n_sources, device=args.device)
    setup_logging(cfg.out_dir, args.verbose)
    {"batch": cmd_batch, "ask": cmd_ask, "context": cmd_context, "check": cmd_check}[args.cmd](args, cfg)


if __name__ == "__main__":
    main()
