"""POST /draft and POST /draft/{id}/revise (api/main.py) with a fake pipeline: contract shape, pending previews,
the cache, follow-ups."""
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import api.main as M  # noqa: E402
from agentic import graph  # noqa: E402

VIEW = {"refused": False, "lang": "fr", "route": "tool", "title": "Demande",
        "articles": [{"label": "Objet", "text": "Demande de terrain [À COMPLÉTER : zone].",
                      "ref": "Loi n° 23-17 · Art. 12", "passage_id": "p12"}],
        "passages": {"p12": {"ref": "Loi n° 23-17 · Art. 12", "text": "Art. 12. — …"}}, "missing": [], "warning": ""}


class FakePipeline:
    def __init__(self, tmp_path):
        self.calls, self.rt, self.llm_ready = [], object(), True
        self.cfg = type("Cfg", (), {"out_dir": tmp_path})()

    def _run(self, task, base_dir, use_llm, save, request=None, **kw):
        self.calls.append(task)
        return {"view": VIEW, "draft_id": "abcdef123456", "final_markdown": "## Projet",
                "artifacts": {"files": [{"path": str(self.cfg.out_dir / "documents" / "draft-1.docx")}]}}

    def save(self, result):
        return self.cfg.out_dir / "saved.json"


@pytest.fixture
def api(monkeypatch, tmp_path):
    fake = FakePipeline(tmp_path)
    monkeypatch.setattr(M, "_pipeline", fake)
    M._draft_cache.clear()
    yield TestClient(M.app), fake
    M._draft_cache.clear()


BODY = {"lang": "fr", "request": "Un contrat de travail CDD pour un assistant.", "answers": {"a1": "6", "a2": "cc"}}


def test_draft_answers_in_the_contract_shape(api):
    client, fake = api
    body = client.post("/draft", json=BODY).json()
    a = body["articles"][0]
    assert set(a) >= {"label", "text", "ref", "passage_id"} and a["passage_id"] in body["passages"]
    assert body["draft_id"] == "abcdef123456" and body["file"] == "draft-1.docx" and body["refused"] is False
    task = fake.calls[0]
    assert task["instruction"] == BODY["request"] and task["lang"] == "fr"
    assert "Durée du contrat : 6 mois." in task["brief"] and "convention collective" in task["brief"]


def test_unanswered_questions_do_not_run_the_workflow(api):
    client, fake = api
    for answers in ({"a1": None, "a2": None}, {"a1": "6", "a2": None}):
        body = client.post("/draft", json={**BODY, "answers": answers}).json()
        assert body == {"refused": False, "pending": True, "lang": "fr", "articles": []}
    assert fake.calls == []


def test_a_body_without_answers_runs_on_the_request(api):
    client, fake = api
    client.post("/draft", json={"lang": "ar", "request": "طلب منح عقار اقتصادي"})
    assert fake.calls and fake.calls[0]["brief"] == "طلب منح عقار اقتصادي" and fake.calls[0]["lang"] == "ar"


def test_the_preview_and_the_write_click_run_once(api):
    client, fake = api
    first, second = client.post("/draft", json=BODY).json(), client.post("/draft", json=BODY).json()
    assert first == second and len(fake.calls) == 1


def test_empty_request_is_refused_with_a_list(api):
    client, _ = api
    assert client.post("/draft", json={"lang": "fr", "request": " "}).json() == {
        "refused": True, "message": "", "articles": []}


def test_revise_applies_a_follow_up(api, monkeypatch):
    client, fake = api
    client.post("/draft", json=BODY)
    seen = {}

    async def revise_workflow(draft_id, instruction, *, rt=None, use_llm=True, budget=None):
        seen.update(draft_id=draft_id, instruction=instruction, rt=rt)
        return {"view": {**VIEW, "title": "Demande révisée"}, "draft_id": draft_id, "final_markdown": "## Projet"}

    monkeypatch.setattr(graph, "draft_state", lambda d: object() if d == "abcdef123456" else None)
    monkeypatch.setattr(graph, "revise_workflow", revise_workflow)
    body = client.post("/draft/abcdef123456/revise", json={"lang": "fr", "instruction": "Durée : 12 mois."}).json()
    assert body["title"] == "Demande révisée" and body["draft_id"] == "abcdef123456"
    assert seen == {"draft_id": "abcdef123456", "instruction": "Durée : 12 mois.", "rt": fake.rt}
    assert not M._draft_cache                                   # the stale first version is dropped


def test_revise_errors(api, monkeypatch):
    client, _ = api
    monkeypatch.setattr(graph, "draft_state", lambda d: None)
    assert client.post("/draft/not-an-id/revise", json={"instruction": "x"}).status_code == 400
    assert client.post("/draft/abcdef123456/revise", json={"instruction": " "}).status_code == 400
    assert client.post("/draft/abcdef123456/revise", json={"instruction": "x"}).status_code == 404


# ---------------------------------------------------------------- chat history (api/chats.py)
CID = "0123456789ab"


def test_draft_and_revise_are_kept_in_the_conversation(api, monkeypatch):
    client, fake = api
    client.post("/draft", json={**BODY, "conversation_id": CID})

    async def revise_workflow(draft_id, instruction, *, rt=None, use_llm=True, budget=None):
        return {"view": VIEW, "draft_id": draft_id, "final_markdown": "## Projet"}

    monkeypatch.setattr(graph, "draft_state", lambda d: object())
    monkeypatch.setattr(graph, "revise_workflow", revise_workflow)
    client.post("/draft/abcdef123456/revise", json={"instruction": "Durée : 12 mois."})   # found by its draft_id
    h = client.get(f"/history/{CID}").json()
    assert [(t["role"], t["kind"]) for t in h["turns"]] == [
        ("user", "draft"), ("assistant", "draft"), ("user", "revise"), ("assistant", "revise")]
    assert h["turns"][1]["draft_id"] == "abcdef123456" and "Objet" in h["turns"][1]["text"]
    assert h["turns"][2]["text"] == "Durée : 12 mois."
    assert client.get("/history").json()[0]["conversation_id"] == CID


def test_ask_is_kept_only_with_a_conversation_id(api):
    client, fake = api
    fake.ask = lambda question, save=False: {"view": {"refused": False, "summary": "En bref.",
                                                      "details": [{"text": "Détail.", "passage_id": "p1"}],
                                                      "passages": {"p1": {"ref": "r", "text": "t"}}}}
    client.post("/ask", json={"lang": "fr", "question": "Sans historique ?"})
    assert client.get("/history").json() == []
    body = client.post("/ask", json={"lang": "fr", "question": "Une question ?", "conversation_id": CID}).json()
    assert body["summary"] == "En bref." and "conversation_id" not in body      # the contract shape is unchanged
    turns = client.get(f"/history/{CID}").json()["turns"]
    assert [t["text"] for t in turns] == ["Une question ?", "En bref."] and turns[1]["details"] == ["Détail."]


def test_history_rejects_bad_ids_and_unknown_ones_are_empty(api):
    client, _ = api
    assert client.get("/history/../etc").status_code in (400, 404)
    assert client.get("/history/not-an-id").status_code == 400
    assert client.get("/history/ffffffffffff").json() == {"conversation_id": "ffffffffffff", "turns": []}
