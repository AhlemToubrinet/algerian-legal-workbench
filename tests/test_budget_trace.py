"""Budget (agentic/budget.py) and Trace (agentic/trace.py)."""
import asyncio

import pytest

from agentic.budget import Budget, BudgetExhausted
from agentic.state import WorkflowState
from agentic.trace import Trace, sanitize
from gateway import usage


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


# ---------------------------------------------------------------- budget
def test_remaining_usable_and_expiry():
    c = Clock()
    b = Budget(10, clock=c, reserve=2)
    assert b.remaining() == 10 and b.usable() == 8 and not b.expired
    c.t += 7
    assert b.remaining() == 3 and b.usable() == 1 and b.can_afford(1) and not b.can_afford(2)
    c.t += 1.5
    assert b.expired
    with pytest.raises(BudgetExhausted) as e:
        b.check("repair")
    assert e.value.step == "repair"
    c.t += 100
    assert b.remaining() == 0


def test_invalid_budget():
    with pytest.raises(ValueError):
        Budget(0)


def test_interactive_default_and_env(monkeypatch):
    monkeypatch.delenv("AGENT_TIME_BUDGET", raising=False)
    assert Budget.interactive().total == 55
    monkeypatch.setenv("AGENT_TIME_BUDGET", "20")
    assert Budget.interactive().total == 20


def test_run_returns_within_time():
    async def quick():
        await asyncio.sleep(0.01)
        return "done"

    b = Budget(5, reserve=0)
    assert asyncio.run(b.run(quick(), "plan")) == "done"


def test_step_cap_stops_a_slow_step():
    async def slow():
        await asyncio.sleep(2)

    b = Budget(10, reserve=0)
    with pytest.raises(BudgetExhausted, match="step cap"):
        asyncio.run(b.run(slow(), "answer", cap=0.05))
    assert b.remaining() > 9                         # one capped step does not consume the workflow


def test_deadline_stops_a_slow_step():
    async def slow():
        await asyncio.sleep(2)

    b = Budget(0.1, reserve=0)
    with pytest.raises(BudgetExhausted, match="deadline"):
        asyncio.run(b.run(slow(), "answer", cap=30))


def test_exhausted_budget_never_starts_the_step():
    started = []

    async def step():
        started.append(1)

    c = Clock()
    b = Budget(1, clock=c, reserve=0)
    c.t += 5
    with pytest.raises(BudgetExhausted):
        asyncio.run(b.run(step(), "verify"))
    assert started == []


def test_child_budget_never_outlives_its_parent():
    c = Clock()
    parent = Budget(10, clock=c, reserve=2)
    assert parent.child(seconds=100).total == 8
    assert parent.child(fraction=0.5).total == 4
    kid = parent.child(seconds=3)
    c.t += 3.5
    assert kid.expired and not parent.expired


# ---------------------------------------------------------------- trace
def test_steps_are_recorded_with_status_and_duration():
    c = Clock()
    st = WorkflowState("question", "q")
    tr = Trace(st.steps, clock=c)
    with tr.step("retrieve", query="délai") as s:
        c.t += 1.25
        s["found"] = ["S1", "S2"]
    tr.skip("repair", reason="verification ok")
    tr.event("fallback", why="no llm")
    assert [x["step"] for x in st.steps] == ["retrieve", "repair", "fallback"]
    r = st.steps[0]
    assert r["status"] == "ok" and r["duration_s"] == 1.25 and r["found"] == ["S1", "S2"] and r["query"] == "délai"
    assert st.steps[1]["status"] == "skipped"
    assert tr.summary()["status"] == {"ok": 2, "skipped": 1}


def test_errors_and_timeouts_are_recorded_and_re_raised():
    tr = Trace()
    with pytest.raises(ValueError):
        with tr.step("plan"):
            raise ValueError("bad plan")
    with pytest.raises(BudgetExhausted):
        with tr.step("answer"):
            raise BudgetExhausted("answer")
    assert tr.steps[0]["status"] == "error" and "bad plan" in tr.steps[0]["error"]
    assert tr.steps[1]["status"] == "timeout"


def test_llm_calls_are_counted_per_step(monkeypatch):
    monkeypatch.setattr(usage, "COUNTERS", usage.Counters())
    tr = Trace()
    with tr.step("answer"):
        usage.bump("llm_calls")
        usage.bump("prompt_tokens", 120)
    with tr.step("finalize"):
        pass
    assert tr.steps[0]["llm"] == {"llm_calls": 1, "prompt_tokens": 120}
    assert "llm" not in tr.steps[1]


def test_metadata_cannot_overwrite_the_record():
    tr = Trace()
    with tr.step("x", status="fake", duration_s=-1):
        pass
    tr.event("y", step="zzz")
    assert tr.steps[0]["status"] == "ok" and tr.steps[0]["duration_s"] >= 0 and tr.steps[1]["step"] == "y"


def test_sensitive_data_is_kept_out():
    out = sanitize({"api_key": "abc", "AIGRID_API_KEY": "x", "prompt": "full prompt", "material": "the contract",
                    "note": "key sk-abcdefghijklmnopqrstuvwxyz used", "long": "a" * 1000, "n": 3,
                    "nested": {"Authorization": "Bearer abc", "ok": [1, 2]}})
    assert out["api_key"] == out["AIGRID_API_KEY"] == out["prompt"] == out["material"] == "[redacted]"
    assert "sk-" not in out["note"] and "[redacted]" in out["note"]
    assert len(out["long"]) < 400 and out["n"] == 3
    assert out["nested"] == {"Authorization": "[redacted]", "ok": [1, 2]}
    tr = Trace()
    with tr.step("guard", prompt="secret prompt", token="t") as s:
        s["document"] = "whole confidential document"
    assert tr.steps[0]["prompt"] == tr.steps[0]["token"] == tr.steps[0]["document"] == "[redacted]"
