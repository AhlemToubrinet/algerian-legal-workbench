"""The draft's time budget (tool_route.draft_budget) and the number of searches (query_limit).

A draft has no time limit by default, like Check: on the CPU the searches used to spend the whole 55 s interactive
budget and draft.plan started with 0 s left (every tool-route brief ended as sources_only, docs/DRAFT_ROUTE.md)."""
from types import SimpleNamespace

from agentic.budget import Budget
from agentic.draft import tool_config as C
from agentic.draft.tool_route import draft_budget, query_limit


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_by_default_a_draft_has_no_time_limit():
    assert C.DRAFT_TIME_BUDGET_S is None
    nb = draft_budget(SimpleNamespace(budget=Budget(55.0)))
    assert nb.unlimited and query_limit(nb) == C.MAX_RESEARCH_QUERIES


def test_a_set_draft_budget_raises_the_interactive_one(monkeypatch):
    monkeypatch.setattr(C, "DRAFT_TIME_BUDGET_S", 150.0)
    clock = Clock()
    b = Budget(55.0, clock=clock)
    clock.t = 5.0
    nb = draft_budget(SimpleNamespace(budget=b))
    assert nb is not b and abs(nb.total - 145.0) < 1.0
    big = Budget(300.0)
    assert draft_budget(SimpleNamespace(budget=big)) is big


def test_with_a_limit_searches_leave_time_for_the_plan():
    clock = Clock()
    full = Budget(150.0, clock=clock)
    n = query_limit(full)
    assert C.MIN_RESEARCH_QUERIES <= n <= C.MAX_RESEARCH_QUERIES
    assert full.usable() - n * C.SECONDS_PER_QUERY >= C.PLAN_RESERVE_S
    clock.t = 120.0
    assert query_limit(full) == C.MIN_RESEARCH_QUERIES


def test_no_cap_on_the_plan_call_without_a_time_limit():
    from agentic.draft.tool_route import plan_cap
    assert plan_cap(Budget.no_deadline()) >= 3600
    assert plan_cap(Budget(150.0)) == C.DRAFT_PLAN_CAP_S
