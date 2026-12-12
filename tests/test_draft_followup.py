"""graph wiring of the Draft follow-up: run_workflow keeps a tool-route draft under a draft_id, revise_workflow
(or a {"follow_up_of": ...} task) revises it. Offline: scripted model and fictional sources, as in
test_draft_end_to_end.py."""
import asyncio
import json

import pytest

from agentic import graph
from agentic.budget import Budget
from test_draft_end_to_end import B01, CDI, PLAN_B01, offline, rt, scripted   # noqa: F401  (fixtures)


def run(c):
    return asyncio.run(c)


def area_plan(value="8 000 m²"):
    plan = json.loads(json.dumps(PLAN_B01, ensure_ascii=False))
    plan["sections"][4]["clauses"][0]["parameters"][0]["value"] = value
    return plan


@pytest.fixture(autouse=True)
def empty_memory():
    graph._drafts.clear()
    yield
    graph._drafts.clear()


def first(monkeypatch, rt, revised=None):
    seen = scripted(monkeypatch, revised=revised)
    r = run(graph.run_workflow(B01, rt=rt, budget=Budget.batch_task()))
    return r, seen


def test_a_tool_route_draft_gets_a_draft_id(monkeypatch, rt):
    r, _ = first(monkeypatch, rt)
    assert r["draft_id"] and graph.draft_state(r["draft_id"]) is not None
    assert r["artifacts"]["draft_id"] == r["draft_id"]


def test_a_prose_draft_is_not_kept(monkeypatch, rt):
    scripted(monkeypatch)
    r = run(graph.run_workflow(CDI, rt=rt, budget=Budget.batch_task()))
    assert "draft_id" not in r and not graph._drafts


def test_revise_workflow_revises_the_kept_draft(monkeypatch, rt):
    r, seen = first(monkeypatch, rt, revised=area_plan())
    r2 = run(graph.revise_workflow(r["draft_id"], "La superficie est de 8 000 m².", rt=rt,
                                   budget=Budget.batch_task()))
    assert r2["draft_id"] == r["draft_id"]
    assert "8 000 m²" in r2["final_markdown"] and "5 000 m²" not in r2["final_markdown"]
    assert seen.count("draft.plan") == 1 and seen.count("draft.revise") == 1
    assert [s["step"] for s in r2["steps"]].count("draft.plan") == 0          # this turn's trace only
    assert r2["budget"] and r2["trace"]


def test_follow_up_task_goes_through_run_workflow(monkeypatch, rt):
    r, seen = first(monkeypatch, rt, revised=area_plan("9 000 m²"))
    r2 = run(graph.run_workflow({"follow_up_of": r["draft_id"], "instruction": "La superficie est de 9 000 m²."},
                                rt=rt, budget=Budget.batch_task()))
    assert "9 000 m²" in r2["final_markdown"] and seen.count("draft.revise") == 1


def test_two_follow_ups_in_a_row(monkeypatch, rt):
    r, _ = first(monkeypatch, rt, revised=area_plan())
    run(graph.revise_workflow(r["draft_id"], "8 000 m²", rt=rt, budget=Budget.batch_task()))
    scripted(monkeypatch, revised=area_plan("10 000 m²"))
    r3 = run(graph.revise_workflow(r["draft_id"], "10 000 m²", rt=rt, budget=Budget.batch_task()))
    assert "10 000 m²" in r3["final_markdown"]
    assert len(graph.draft_state(r["draft_id"]).artifacts["revisions"]) == 2


def test_unknown_draft_id_is_an_error_entry(rt):
    r = run(graph.revise_workflow("nope", "x", rt=rt))
    assert r["refused"] and "unknown draft_id" in r["answer"] and set(r["entry"]) >= {"answer", "refused"}


def test_memory_keeps_only_the_last_drafts(monkeypatch, rt):
    monkeypatch.setattr(graph, "DRAFT_MEMORY", 2)
    ids = [first(monkeypatch, rt)[0]["draft_id"] for _ in range(3)]
    assert graph.draft_state(ids[0]) is None and graph.draft_state(ids[2]) is not None
