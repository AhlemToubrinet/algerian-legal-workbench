"""Give a task file, get the answer file: each task goes to its dedicated agent.

    python solve.py tasks.json                  -> answers.json next to tasks.json
    python solve.py tasks.json out.json         -> out.json

    question  -> Ask agent    (agentic/ask)          a grounded answer, or a refusal
    document  -> Check agent  (agentic/check)        findings clause by clause + a corrected .docx
    brief     -> Draft agent  (agentic/draft)        a new document + a .docx

Input:  [{"id": "q01", "question": "…"},
         {"id": "d01", "document": "files/d01.pdf", "instruction": "…"},   (path relative to tasks.json)
         {"id": "b01", "brief": "…", "instruction": "…"}]
Output: [{"id", "answer", "refused", "citations": [{"text", "article"}], "passages": [...]}], same order.

The models load once. The answer file is rewritten after every task, so an interrupted run keeps its answers.
`run.py` does the same with more options (time guard, --resume, --profile, --no-llm).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

AGENT = {"question": "Ask", "document": "Check", "brief": "Draft"}


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 1
    tasks_path = Path(argv[0]).resolve()
    out_path = Path(argv[1]).resolve() if len(argv) > 1 else tasks_path.with_name("answers.json")
    tasks = json.loads(tasks_path.read_text(encoding="utf-8"))
    if isinstance(tasks, dict):
        tasks = tasks.get("tasks", [])

    for s in (sys.stdout, sys.stderr):                  # Arabic on the Windows console
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass

    from agentic import Pipeline, Settings
    print(f"{len(tasks)} tasks from {tasks_path.name}; loading the models (once)…", flush=True)
    pipe = Pipeline(Settings.from_env())

    answers = []
    for i, task in enumerate(tasks, 1):
        task.setdefault("id", f"t{i:02d}")
        kind = next((k for k in AGENT if task.get(k)), None)
        t0 = time.time()
        if kind is None:                                # nothing to answer: still one entry, in place
            entry = {"id": task["id"], "answer": "Error: the task has no question, document or brief",
                     "refused": True, "citations": [], "passages": []}
        else:
            print(f"[{i}/{len(tasks)}] {task['id']} -> {AGENT[kind]} agent …", flush=True)
            entry, _ = pipe.solve(task, base_dir=tasks_path.parent)       # routes to the agent of `kind`
        entry = {"id": task["id"], "answer": entry.get("answer", ""), "refused": bool(entry.get("refused")),
                 "citations": entry.get("citations") or [], "passages": entry.get("passages") or []}
        answers.append(entry)
        tmp = out_path.with_suffix(out_path.suffix + ".part")
        tmp.write_text(json.dumps(answers, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(out_path)
        print(f"    done in {time.time() - t0:.0f}s | refused={entry['refused']} | "
              f"{len(entry['citations'])} citations", flush=True)

    print(f"wrote {len(answers)} answers to {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
