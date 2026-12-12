"""POST /ask (api/main.py) with a fake pipeline: the route keeps the API contract's shape."""
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import api.main as M  # noqa: E402

VIEW = {"refused": False, "summary": "En bref.", "fallback": False,
        "details": [{"text": "Détail.", "passage_id": "p1"}],
        "passages": {"p1": {"ref": "Loi n° 1 · Art. 2", "text": "Texte.", "url": "https://x/a.pdf#page=3",
                            "journal": "Journal officiel n° 1 · 2024 · page 3", "state": "in_force", "tag": "S1"}}}


class FakePipeline:
    def __init__(self, view):
        self.view = view

    def ask(self, question, save=False):
        return {"refused": self.view.get("refused", False), "view": self.view}


@pytest.fixture
def client(monkeypatch):
    def use(view):
        monkeypatch.setattr(M, "_pipeline", FakePipeline(view))
        return TestClient(M.app)
    return use


def test_ask_answers_in_the_contract_shape(client):
    body = client(VIEW).post("/ask", json={"lang": "fr", "question": "Une question ?"}).json()
    assert body["refused"] is False and body["id"] is None and body["question_translated"] == "Une question ?"
    assert body["summary"] == "En bref." and body["details"][0]["passage_id"] in body["passages"]
    assert body["passages"]["p1"]["url"].endswith("#page=3")


def test_ask_refusal_is_just_refused(client):
    assert client({"refused": True}).post("/ask", json={"lang": "ar", "question": "x"}).json() == {"refused": True}
    assert client(VIEW).post("/ask", json={"lang": "fr", "question": "  "}).json() == {"refused": True}


def test_the_interface_origin_is_allowed(client):
    r = client(VIEW).options("/ask", headers={"Origin": "http://127.0.0.1:5500", "Access-Control-Request-Method": "POST",
                                              "Access-Control-Request-Headers": "content-type"})
    assert r.headers.get("access-control-allow-origin") == "http://127.0.0.1:5500"
