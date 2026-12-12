"""The Check result as the web interface expects it (agentic/check/view.py, POST /check in api/main.py), offline,
on FICTIONAL sources (tests/fixtures)."""
import pytest

from agentic.check import view as V
from agentic.sources import SourcePool
from fixtures.legal_sources import FakeBuilder, completed

CLAUSES = [{"id": "c1", "text": "CONTRAT DE TRAVAIL"},
           {"id": "c2", "text": "Article 1\nFonction. Assistante administrative."},
           {"id": "c3", "text": "Article 2\nLa salariée renonce à tout syndicat [S1]."},
           {"id": "c4", "text": "Article 3\nLa durée est de 40 heures."}]
FINDINGS = [
    {"clause_id": "c3", "clause_text": "La salariée renonce à tout syndicat", "label": "non_compliant",
     "tags": ["S1"], "requirement": "La liberté syndicale est garantie [S1].", "explanation": "Clause nulle.",
     "suggestion": "Supprimer la clause."},
    {"clause_id": "c4", "clause_text": "La durée est de 40 heures.", "label": "compliant", "tags": ["S2-R"],
     "requirement": "Durée légale : 40 heures.", "explanation": "", "suggestion": ""},
    {"clause_id": "", "clause_text": "", "label": "missing", "tags": ["S1"], "requirement": "Le salaire doit figurer.",
     "explanation": "Aucune clause de rémunération.", "suggestion": "Ajouter une clause de rémunération."},
    {"clause_id": "c2", "clause_text": "Assistante administrative.", "label": "to_verify", "tags": [],
     "requirement": "", "explanation": "Pas de source.", "suggestion": "Vérifier."},
]
REVISION = {"title": "Contrat corrigé", "markdown": "## Article 1\nTexte [S1].", "refined": True, "applied": 2,
            "changes": ["Article 2 supprimé."], "notes": []}


@pytest.fixture
def pool():
    p = SourcePool(FakeBuilder(), "fr")
    p.add_sources(completed("A", "B", "C"))
    return p


def test_the_view_has_every_part_of_the_check(pool):
    out = V.build(pool, "fr", False, CLAUSES, FINDINGS, summary="Un contrat [S1].", recommendations=["Relire."],
                  revision=REVISION, files=[{"filename": "corrected-x.docx"}])
    assert out["refused"] is False and out["summary"] == "Un contrat."
    assert [c["status"] for c in out["clauses"]] == ["neutral", "verify", "bad", "ok", "missing"]
    assert out["clauses"][1]["n"] == "Article 1" and out["clauses"][1]["text"] == "Fonction. Assistante administrative."
    assert out["clauses"][4]["text"] is None                     # the missing clause gets a place in the document
    assert [f["type"] for f in out["findings"]] == ["illegal", "ok", "missing", "verify"]
    assert out["findings"][2]["clause_index"] == 4 and out["clauses"][4]["findings"] == [2]
    assert out["stats"]["findings"] == {"illegal": 1, "missing": 1, "verify": 1, "ok": 1}
    assert out["recommendations"] == ["Relire."]
    assert out["revision"]["file"] == "corrected-x.docx" and out["revision"]["markdown"] == "## Article 1\nTexte."


def test_every_reference_opens_a_passage_and_tags_never_show(pool):
    out = V.build(pool, "fr", False, CLAUSES, FINDINGS)
    for f in out["findings"]:
        for r in f["refs"]:
            assert r["passage_id"] in out["passages"] and r["ref"]
        assert "[S" not in f["requirement"] + f["desc"] + f["fix"]
    assert out["findings"][0]["passage_id"] == out["findings"][0]["refs"][0]["passage_id"]
    assert out["findings"][3]["refs"] == [] and out["findings"][3]["passage_id"] is None


def test_a_refusal_or_a_run_without_findings(pool):
    assert V.build(pool, "ar", True, CLAUSES, [], message="Hors sujet [S1].") == \
        {"refused": True, "lang": "ar", "message": "Hors sujet."}
    out = V.build(None, "fr", False, CLAUSES, [], fallback=True)
    assert out["fallback"] is True and out["findings"] == [] and out["revision"] is None
    assert all(c["status"] == "neutral" for c in out["clauses"])


# ---------------------------------------------------------------- POST /check
fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import api.main as M  # noqa: E402


class FakeCfg:
    def __init__(self, out_dir):
        self.out_dir = out_dir


class FakePipeline:
    def __init__(self, out_dir, view):
        self.cfg, self.view, self.calls = FakeCfg(out_dir), view, []

    def check_document(self, path, instruction, save=True):
        self.calls.append((path, instruction))
        return {"refused": False, "view": dict(self.view), "final_markdown": "## Constats"}


@pytest.fixture
def api(monkeypatch, tmp_path, pool):
    fake = FakePipeline(tmp_path, V.build(pool, "fr", False, CLAUSES, FINDINGS, revision=REVISION))
    monkeypatch.setattr(M, "_pipeline", fake)
    return TestClient(M.app), fake


def test_check_runs_the_agent_on_the_uploaded_file(api, tmp_path):
    client, fake = api
    r = client.post("/check", data={"lang": "fr", "instruction": "trouve les erreurs"},
                    files={"file": ("mon contrat (1).txt", "Article 1\nTexte.".encode(), "text/plain")})
    body = r.json()
    assert r.status_code == 200 and body["refused"] is False and body["document_name"] == "mon_contrat_1.txt"
    assert body["report_markdown"] == "## Constats" and body["findings"][0]["type"] == "illegal"
    path, instruction = fake.calls[0]
    assert instruction == "trouve les erreurs" and path.read_text(encoding="utf-8") == "Article 1\nTexte."
    assert tmp_path in path.parents                               # saved under outputs/uploads/, never elsewhere


def test_check_without_a_file_uses_the_sample_and_a_default_instruction(api):
    client, fake = api
    assert client.post("/check", data={"lang": "ar"}).status_code == 200
    path, instruction = fake.calls[0]
    assert path.parent.name == "files" and "القانون" in instruction


def test_check_refuses_files_it_cannot_read(api):
    client, _ = api
    assert client.post("/check", files={"file": ("x.exe", b"MZ", "application/octet-stream")}).status_code == 415
    assert client.post("/check", files={"file": ("x.txt", b"", "text/plain")}).status_code == 400


def test_the_corrected_docx_is_served_from_outputs_documents_only(api, tmp_path):
    client, _ = api
    (tmp_path / "documents").mkdir()
    (tmp_path / "documents" / "corrected-d01.docx").write_bytes(b"PK")
    assert client.get("/files/corrected-d01.docx").content == b"PK"
    assert client.get("/files/missing.docx").status_code == 404
    assert client.get("/files/..%2Fsecret.docx").status_code in (400, 404)
    assert client.get("/files/notes.txt").status_code == 400


# ---------------------------------------------------------------- POST /draft
class FakeDraftPipeline(FakePipeline):
    def draft_brief(self, brief, instruction, save=True):
        self.calls.append((brief, instruction))
        return {"refused": False, "answer": "# Contrat\n## Article 1 · Objet\nLe salarié est engagé [S1].\n## Article 2\nTexte libre.",
                "citations": [{"tag": "S1", "citation": "Loi n° 90-11 du 1990-04-21, Art. 8", "part_id": "fr-loi-90-11~a8",
                               "quote": "Art. 8. — …", "page_url": "https://x/F2026001.pdf#page=3"}],
                "artifacts": {"files": [{"filename": "draft-b1.docx"}]}}


def test_draft_returns_articles_with_their_sources(monkeypatch, tmp_path):
    fake = FakeDraftPipeline(tmp_path, {})
    monkeypatch.setattr(M, "_pipeline", fake)
    body = TestClient(M.app).post("/draft", json={"lang": "fr", "request": "Un CDD.",
                                                  "answers": {"a1": "6", "a2": "none"}}).json()
    assert fake.calls[0][0] == "Un CDD. Durée du contrat : 6 mois. Pas de période d'essai."
    a1, a2 = body["articles"][1], body["articles"][2]
    assert a1["label"] == "Article 1 · Objet" and a1["text"] == "Le salarié est engagé."
    assert a1["passage_id"] == "fr-loi-90-11~a8" and a1["passage_id"] in body["passages"]
    assert a2["passage_id"] is None and body["file"] == "draft-b1.docx" and "[S1]" not in body["markdown"]


def test_draft_needs_a_request(monkeypatch, tmp_path):
    monkeypatch.setattr(M, "_pipeline", FakeDraftPipeline(tmp_path, {}))
    assert TestClient(M.app).post("/draft", json={"lang": "fr", "request": " "}).status_code == 400
