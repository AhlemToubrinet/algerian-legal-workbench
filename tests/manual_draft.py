"""Manual run of the Draft tool route on the REAL index (read-only), with no real model. Not collected by pytest.

    MODEL=mock python tests/manual_draft.py [eval/samples.json] [b01]

guard / plan / verify run in the gateway's mock mode. The "draft.plan" call is replaced by a deterministic stand-in
planner: for each template of the brief's document type it cites the pool tags whose citation matches the
template's expected_refs (text number + article), gives no parameter value (all missing), and leaves a legal
clause out when no tag matches. It shows which templates the real collection grounds, end to end through render,
verify, finalize and the .docx. Nothing is written to data/; outputs go to the configured out_dir.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentic import graph                                                  # noqa: E402
from agentic.budget import Budget                                          # noqa: E402
from agentic.draft import tool_route                                       # noqa: E402
from agentic.draft.plan_tools import load_library, templates_for           # noqa: E402
from agentic.draft.schemas_tool import PlanOut                             # noqa: E402
from agentic.runtime import get_runtime                                    # noqa: E402

NUM = re.compile(r"\b(\d{2}-\d{2,3})\b")
ART = re.compile(r"(?:Art\.?|Article|المادة|المادتان)", re.I)


def matching_tags(entry: dict, pool) -> list[str]:
    """Pool tags whose citation has one of the expected text numbers and article numbers."""
    tags = []
    for ref in entry.get("expected_refs", []):
        core = re.sub(r"\(.*?\)", "", ref)                       # «(modifié par …)» names another text
        nums = NUM.findall(core)[:1]
        m = ART.search(core)
        arts = set(re.findall(r"\d+", core[m.start():].split(" ", 1)[-1])) if m else set()
        for s in pool.sources:
            ev = s["ev"]
            if nums and nums[0] in ev["citation"] and (not arts or str(ev.get("article_no")) in arts):
                a = pool.applicable(s["tag"])
                tag = a.tag if a else s["tag"]
                if tag not in tags:
                    tags.append(tag)
    return tags


def stand_in_plan(state) -> PlanOut:
    lib = load_library()
    sections = []
    for e in templates_for(state.artifacts["doc_type"], state.lang, lib):
        tags = matching_tags(e, state.pool)
        if e["requires_source"] and not tags:
            print(f"  - {e['template_id']}: no matching source in the pool, left out")
            continue
        print(f"  + {e['template_id']}: {tags or 'no source needed'}")
        sections.append({"title": e["title"], "clauses": [{
            "template_id": e["template_id"], "source_tags": tags,
            "parameters": [{"name": n, "value": None, "missing": True, "missing_reason": "stand-in planner"}
                           for n in e["parameters"]]}]})
    return PlanOut.model_validate({"title": "Demande (stand-in plan)", "sections": sections[:12]})


def main() -> None:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "eval/samples.json")
    task_id = sys.argv[2] if len(sys.argv) > 2 else "b01"
    tasks = json.loads(path.read_text(encoding="utf-8"))
    task = next(t for t in (tasks if isinstance(tasks, list) else tasks["tasks"]) if t.get("id") == task_id)
    rt = get_runtime()
    state = graph.new_state(task, path.parent, Budget.batch_task())
    real = tool_route.write_structured

    async def fake_write_structured(step, system, prompt, schema, **kw):
        if step == "draft.plan":
            return stand_in_plan(state)
        return await real(step, system, prompt, schema, **kw)

    tool_route.write_structured = fake_write_structured
    r = asyncio.run(tool_route.run(state, rt))
    print("\nroute:", [(s["route"], s["reason"]) for s in r["steps"] if s["step"] == "draft_route"])
    print("steps:", [f"{s['step']}:{s.get('status')}" for s in r["steps"]])
    print("citations:", len(r["entry"]["citations"]), "| files:", [f["path"] for f in r["artifacts"].get("files", [])])
    print("\n" + r["final_markdown"])


if __name__ == "__main__":
    main()
