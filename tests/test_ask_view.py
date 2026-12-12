"""The Ask answer as the web interface expects it (agentic/ask/view.py, docs/api-contract.md POST /ask), offline,
on FICTIONAL sources (tests/fixtures)."""
import pytest

from agentic.ask import view as V
from agentic.ask.schemas import AskAnswer
from agentic.sources import SourcePool
from fixtures.legal_sources import FakeBuilder, completed


@pytest.fixture
def pool():
    p = SourcePool(FakeBuilder(), "fr")
    p.add_sources(completed("A", "B", "C"))     # S1 amended, S2 repealed (replacement S2-R), S3 repealed, none
    return p


def answer(**kw):
    base = {"issue": "Délai ?", "conclusion": {"text": "Le délai est de 45 jours.", "tags": ["S1"]},
            "rules": [{"text": "Le délai est fixé par la loi", "tags": ["S1"], "quote": "quarante-cinq jours"}],
            "application": [{"text": "L'agence fictive est compétente.", "tags": ["S2-R"]}]}
    base.update(kw)
    return AskAnswer.model_validate(base).model_dump()


def test_the_shape_follows_the_api_contract(pool):
    out = V.build(pool, "fr", False, answer(), fallback=False)
    assert out["refused"] is False and out["summary"] == "Le délai est de 45 jours."
    assert [d["text"] for d in out["details"]][1] == "L'agence fictive est compétente."
    assert "«quarante-cinq jours»" in out["details"][0]["text"]               # the quote is shown with its claim
    for d in out["details"]:                                                  # every passage_id is a key of passages
        assert d["passage_id"] in out["passages"]
    for p in out["passages"].values():
        assert p["ref"] and p["text"] and set(p) >= {"ref", "text", "url", "state", "tag"}


def test_the_answer_tags_never_reach_the_reader(pool):
    a = answer(conclusion={"text": "Abrogé [S1].", "tags": ["S1"]},
               application=[{"text": "Le texte en vigueur est le nouveau décret. (cites: S2-R)", "tags": ["S2-R"]}])
    out = V.build(pool, "fr", False, a, fallback=False)
    assert out["summary"] == "Abrogé." and out["details"][1]["text"] == "Le texte en vigueur est le nouveau décret."


def test_passages_are_the_law_in_force_and_say_their_status(pool):
    ps = {p["tag"]: p for p in V.build(pool, "fr", False, answer(), fallback=False)["passages"].values()}
    assert "quarante-cinq jours" in ps["S1"]["text"] and ps["S1"]["ref"].endswith("modifié")
    assert ps["S2-R"]["state"] == "in_force"
    assert set(ps) == {"S1", "S2-R"}                                          # only what the answer cites


def test_a_cited_repealed_article_comes_with_its_replacement(pool):
    a = answer(application=[{"text": "Ancien texte, abrogé.", "tags": ["S2"]}])
    ps = {p["tag"]: p for p in V.build(pool, "fr", False, a, fallback=False)["passages"].values()}
    assert ps["S2"]["ref"].endswith("abrogé") and "S2-R" in ps


def test_passage_ids_are_database_ids_not_answer_tags(pool):
    out = V.build(pool, "fr", False, answer(), fallback=False)
    assert not any(k.startswith("S") and k[1:2].isdigit() for k in out["passages"])


def test_refusals_and_empty_answers_are_refused(pool):
    assert V.build(pool, "fr", True, answer(), fallback=False) == {"refused": True}
    assert V.build(None, "fr", False, None, fallback=True) == {"refused": True}
    assert V.build(SourcePool(FakeBuilder(), "fr"), "fr", False, None, fallback=True) == {"refused": True}


def test_without_an_answer_the_closest_sources_are_shown_and_labelled(pool):
    out = V.build(pool, "fr", False, None, fallback=True)
    assert out["refused"] is False and out["fallback"] is True and "automatiquement" in out["summary"]
    assert all(d["passage_id"] in out["passages"] for d in out["details"]) and len(out["details"]) >= 3


@pytest.mark.parametrize("cite,ref", [
    ("Décret exécutif n° 22-298 du 2022-09-08, Art. 4", "Décret exécutif n° 22-298 · Art. 4"),
    ("مرسوم تنفيذي رقم 22-298 مؤرخ في 2022-09-08، المادة 4", "مرسوم تنفيذي رقم 22-298 · المادة 4"),
    ("Arrêté du 2022-09-28, Art. 2", "Arrêté du 2022-09-28 · Art. 2"),
])
def test_references_are_short(cite, ref):
    assert V.short_ref(cite) == ref
