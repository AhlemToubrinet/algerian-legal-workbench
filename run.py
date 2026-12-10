"""Entry point: python run.py tasks.json answers.json

Reads the task file and writes the answer file. Until the pipelines are wired in,
every task is answered with a refusal so the output always parses.
"""
import json
import sys


def answer_task(task: dict) -> dict:
    # TODO: route to workbench.ask / workbench.check / workbench.draft
    return {"id": task["id"], "answer": "", "refused": True, "citations": [], "passages": []}


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit("usage: python run.py tasks.json answers.json")
    with open(sys.argv[1], encoding="utf-8") as f:
        tasks = json.load(f)
    answers = [answer_task(t) for t in tasks]
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(answers, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
