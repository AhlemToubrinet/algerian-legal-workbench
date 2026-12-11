"""Gateway tests: offline. The provider and the embedding model are replaced by fakes.

    python -m pytest tests/ -q
"""
import asyncio

import pytest

from workbench.gateway import Plan, ProviderError, SchemaValidationError, TextAnswer, acall, aembed, snapshot
from workbench.gateway import embed, llm, usage
from workbench.gateway.llm import extract_json, split_thinking


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Fresh cache folder, fresh counters, and a non-mock profile that needs no key (local)."""
    monkeypatch.setenv("LLM_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("MODEL", "local")
    monkeypatch.delenv("MODEL_FAST", raising=False)
    monkeypatch.setattr(usage, "COUNTERS", usage.Counters())
    yield


def fake_chat(replies):
    """A stand-in for the provider: returns the given replies in order, counting the calls."""
    calls = []

    async def _chat(profile, messages):
        calls.append(messages)
        return replies[min(len(calls) - 1, len(replies) - 1)], "", {"model": "fake", "finish_reason": "stop"}

    return _chat, calls


def test_mock_profile_needs_no_network(monkeypatch):
    monkeypatch.setenv("MODEL", "mock")
    out = asyncio.run(acall("answer", "s", "u", TextAnswer))
    assert "mock" in out.answer
    assert asyncio.run(acall("plan", "s", "u", Plan)).queries == []


def test_json_is_extracted_from_fences_and_prose():
    assert extract_json('```json\n{"queries": ["a"]}\n```') == {"queries": ["a"]}
    assert extract_json('Here you go: {"queries": []} thanks') == {"queries": []}
    with pytest.raises(ValueError):
        extract_json("no object here")


def test_thinking_is_removed_from_the_answer():
    answer, reasoning = split_thinking("<think>weigh it</think>The answer.")
    assert answer == "The answer."
    assert reasoning == "weigh it"


def test_schema_retry_then_valid(monkeypatch):
    chat, calls = fake_chat(["not json at all", '{"queries": ["loi 22-298"]}'])
    monkeypatch.setattr(llm, "_chat", chat)
    out = asyncio.run(acall("plan", "s", "u", Plan))
    assert out.queries == ["loi 22-298"]
    assert len(calls) == 2
    assert snapshot()["schema_retries"] == 1


def test_schema_fails_after_three_attempts(monkeypatch):
    chat, calls = fake_chat(["still not json"])
    monkeypatch.setattr(llm, "_chat", chat)
    with pytest.raises(SchemaValidationError):
        asyncio.run(acall("plan", "s", "u", Plan))
    assert len(calls) == 3


def test_cache_hit_makes_no_provider_call(monkeypatch):
    chat, calls = fake_chat(['{"queries": ["q1"]}'])
    monkeypatch.setattr(llm, "_chat", chat)
    first = asyncio.run(acall("plan", "s", "u", Plan))
    second = asyncio.run(acall("plan", "s", "u", Plan))
    assert first == second
    assert len(calls) == 1
    assert snapshot()["llm_cached"] == 1


def test_different_inputs_do_not_share_cache(monkeypatch):
    chat, calls = fake_chat(["one", "two"])
    monkeypatch.setattr(llm, "_chat", chat)
    a = asyncio.run(acall("answer", "s", "question A", TextAnswer))
    b = asyncio.run(acall("answer", "s", "question B", TextAnswer))
    assert (a.answer, b.answer) == ("one", "two")


def test_missing_key_is_a_provider_error(monkeypatch):
    monkeypatch.setenv("MODEL", "hosted")          # hosted needs AIGRID_API_KEY
    monkeypatch.delenv("AIGRID_API_KEY", raising=False)
    monkeypatch.setattr(llm.config, "load_dotenv", lambda path: None)
    with pytest.raises(ProviderError):
        asyncio.run(acall("answer", "s", "u", TextAnswer))


def test_remote_embedding_models_are_refused():
    with pytest.raises(ProviderError):
        asyncio.run(aembed(["x"], model="gemini/text-embedding-004"))


def test_embeddings_keep_order_and_cache(monkeypatch):
    seen = []

    def fake_encode(name, texts):
        seen.append(list(texts))
        return [[float(len(t)), 1.0] for t in texts]

    monkeypatch.setattr(embed, "_encode", fake_encode)
    first = asyncio.run(aembed(["aa", "b", "cccc"], model="local/fake"))
    assert first == [[2.0, 1.0], [1.0, 1.0], [4.0, 1.0]]
    again = asyncio.run(aembed(["b", "aa"], model="local/fake"))
    assert again == [[1.0, 1.0], [2.0, 1.0]]
    assert seen == [["aa", "b", "cccc"]]          # the second call was served from the cache
    assert snapshot()["embed_cached"] == 2


def test_embedding_dimensions_must_agree(monkeypatch):
    monkeypatch.setattr(embed, "_encode", lambda name, texts: [[1.0, 2.0], [1.0]])
    with pytest.raises(ProviderError):
        asyncio.run(aembed(["a", "b"], model="local/fake"))
