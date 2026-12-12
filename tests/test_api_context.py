"""Follow-up questions in /ask: the conversation's earlier turns make them standalone (api/context.py)."""
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import api.main as M  # noqa: E402
from api import context  # noqa: E402
from gateway import llm  # noqa: E402

CID = "0123456789ab"
VIEW = {"refused": False, "summary": "En bref.", "details": [{"text": "Détail.", "passage_id": "p1"}],
        "passages": {"p1": {"ref": "r", "text": "t"}}}


class FakePipeline:
    def __init__(self, tmp_path):
        self.asked, self.llm_ready = [], True
        self.cfg = type("Cfg", (), {"out_dir": tmp_path})()

    def ask(self, question, save=False):
        self.asked.append(question)
        return {"view": VIEW}


@pytest.fixture
def api(monkeypatch, tmp_path):
    fake = FakePipeline(tmp_path)
    monkeypatch.setattr(M, "_pipeline", fake)
    return TestClient(M.app), fake


def rewriter(monkeypatch, answer, seen):
    async def acall(name, system, user, schema, model=None):
        seen.append(user)
        return llm.TextAnswer(answer=answer)
    monkeypatch.setattr(llm, "acall", acall)


def test_a_follow_up_is_answered_as_a_standalone_question(api, monkeypatch):
    client, fake = api
    seen = []
    rewriter(monkeypatch, "Quel est le prix de cession du foncier économique selon la loi 23-17 ?", seen)
    client.post("/ask", json={"lang": "fr", "question": "Comment obtenir un terrain économique ?",
                              "conversation_id": CID})
    assert seen == []                                   # first question: nothing to rewrite, no model call
    body = client.post("/ask", json={"lang": "fr", "question": "Et le prix ?", "conversation_id": CID}).json()
    assert fake.asked[-1].startswith("Quel est le prix") and body["question_translated"] == fake.asked[-1]
    assert "Comment obtenir un terrain économique ?" in seen[0] and "En bref." in seen[0]
    turns = M.chats.get(M._chat_root(), CID)["turns"]
    assert turns[2]["text"] == "Et le prix ?" and turns[2]["standalone"] == fake.asked[-1]


def test_without_a_conversation_or_a_model_the_question_is_kept(api, monkeypatch):
    client, fake = api
    seen = []
    rewriter(monkeypatch, "autre chose", seen)
    client.post("/ask", json={"lang": "fr", "question": "Et le prix ?"})
    assert fake.asked == ["Et le prix ?"] and seen == []
    fake.llm_ready = False
    client.post("/ask", json={"lang": "fr", "question": "Q1 ?", "conversation_id": CID})
    client.post("/ask", json={"lang": "fr", "question": "Et le prix ?", "conversation_id": CID})
    assert fake.asked[-1] == "Et le prix ?" and seen == []


def test_a_bad_rewrite_keeps_the_question(monkeypatch):
    conv = {"turns": [{"role": "user", "kind": "ask", "text": "Q1 ?"}, {"role": "assistant", "kind": "ask",
                                                                        "text": "R1."}]}
    for bad in ("", "[mock:rewrite_question] no model is configured", "x" * 2000):
        rewriter(monkeypatch, bad, [])
        assert context.standalone("Et le prix ?", conv) == ("Et le prix ?", False)

    async def boom(*a, **k):
        raise RuntimeError("network")
    monkeypatch.setattr(llm, "acall", boom)
    assert context.standalone("Et le prix ?", conv) == ("Et le prix ?", False)


def test_the_window_is_the_last_ask_turns_only():
    turns = [{"role": "user", "kind": "ask", "text": f"Q{i}"} for i in range(10)]
    turns.append({"role": "user", "kind": "draft", "text": "un brouillon"})
    block = context.history_block({"turns": turns})
    assert block.count("\n") == context.MAX_TURNS - 1 and "Q9" in block and "Q3" not in block
    assert "brouillon" not in block
