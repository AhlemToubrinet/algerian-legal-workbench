"""Model-selection policy (gateway/config.py STEP_TIER, profile_for_step): fast vs strong steps, mock wins."""
import asyncio

import pytest

from gateway import TextAnswer, acall, config, llm
from agentic.schemas import GuardDecision


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "load_dotenv", lambda path: None)     # the developer's .env must not leak in
    monkeypatch.setenv("LLM_CACHE", str(tmp_path))
    monkeypatch.delenv("JO_LLM_PROFILE", raising=False)
    monkeypatch.setenv("MODEL", "local")
    monkeypatch.delenv("MODEL_FAST", raising=False)


def test_tiers():
    for s in ("guard", "plan", "verify", "extract", "classify", "format", "outline", "grade"):
        assert config.step_tier(s) == config.FAST, s
    for s in ("answer", "analyze", "draft", "repair"):
        assert config.step_tier(s) == config.STRONG, s
    assert config.step_tier("something-new") == config.STRONG          # unknown -> strong (safe)
    assert config.step_tier("check.extract") == config.FAST             # dotted names use the last part
    assert config.step_tier("ask.Answer") == config.STRONG


def test_without_model_fast_everything_uses_model():
    assert {config.profile_for_step(s).name for s in ("guard", "answer", "plan")} == {"local"}


def test_model_fast_is_used_for_fast_steps_only(monkeypatch):
    monkeypatch.setenv("MODEL_FAST", "gemini")
    assert config.profile_for_step("guard").name == "gemini"
    assert config.profile_for_step("draft.outline").name == "gemini"
    assert config.profile_for_step("answer").name == "local"
    assert config.profile_for_step("repair").name == "local"
    pol = config.describe_policy()
    assert pol["verify"] == "gemini" and pol["analyze"] == "local"


def test_mock_wins_over_model_fast(monkeypatch):
    monkeypatch.setenv("MODEL", "mock")
    monkeypatch.setenv("MODEL_FAST", "gemini")
    assert config.profile_for_step("guard").name == "mock"
    assert asyncio.run(acall("guard", "s", "u", GuardDecision)).allowed


def test_acall_routes_each_step_through_the_policy(monkeypatch):
    monkeypatch.setenv("MODEL_FAST", "gemini")
    used = []

    async def fake_chat(profile, messages):
        used.append(profile.name)
        return '{"allowed": true}', "", {"model": profile.model, "finish_reason": "stop"}

    monkeypatch.setattr(llm, "_chat", fake_chat)
    asyncio.run(acall("guard", "s", "u1", GuardDecision))
    asyncio.run(acall("answer", "s", "u2", TextAnswer))
    assert used == ["gemini", "local"]


def test_explicit_model_overrides_the_policy(monkeypatch):
    monkeypatch.setenv("MODEL_FAST", "gemini")
    used = []

    async def fake_chat(profile, messages):
        used.append(profile.name)
        return "ok", "", {"finish_reason": "stop"}

    monkeypatch.setattr(llm, "_chat", fake_chat)
    asyncio.run(acall("guard", "s", "u", TextAnswer, model="local"))
    assert used == ["local"]
