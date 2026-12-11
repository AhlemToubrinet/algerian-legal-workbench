"""SourcePool (agentic/sources.py): stable tags, de-duplication, legal-version rule, compatibility with
agentic/verify/citations.py. Offline: fictional sources (tests/fixtures/legal_sources.py)."""
import pytest

from agentic.sources import SourcePool
from agentic.state import WorkflowState
from agentic.verify import citations
from fixtures.legal_sources import FakeBuilder, completed, evidence


def pool(**kw):
    return SourcePool(FakeBuilder(), "fr", **kw)


def test_tags_are_given_in_order():
    p = pool()
    assert p.add_evidence(evidence("A", "B", "C")) == ["S1", "S2", "S3"]
    assert [s["tag"] for s in p.sources] == ["S1", "S2", "S3"]
    assert p.sources[0]["block"].startswith("[S1] ")


def test_duplicates_keep_their_first_tag_and_best_prob():
    p = pool()
    p.add_evidence(evidence("A", "B"))
    dup = evidence("A")[0]
    dup["prob"] = 0.99
    assert p.add_evidence([dup]) == ["S1"]
    assert len(p) == 2
    assert p.get("S1")["ev"]["prob"] == 0.99


def test_tags_stay_stable_after_a_second_retrieval():
    """A repair-time retrieval must not invalidate tags already cited."""
    p = pool()
    p.add_evidence(evidence("B", "A"))
    first = {s["tag"]: s["ev"]["part_id"] for s in p.sources}
    blocks = {s["tag"]: s["block"] for s in p.sources}
    assert p.add_evidence(evidence("C", "A", "D")) == ["S3", "S2", "S4"]
    for tag, pid in first.items():
        assert p.get(tag)["ev"]["part_id"] == pid
        assert p.get(tag)["block"] == blocks[tag]          # earlier blocks are never re-written


def test_completed_sources_from_rag_are_retagged():
    """ContextBuilder.build() starts at S1 every time; the pool gives the next free tags."""
    p = pool()
    p.add_sources(completed("A", "B"))
    tags = p.add_sources(completed("C", "D"))              # rag tagged these S1, S2
    assert tags == ["S3", "S4"]
    assert p.get("S3")["block"].startswith("[S3] ")
    assert "[S1] " not in p.get("S3")["block"]


def test_existing_sources_are_not_completed_twice():
    b = FakeBuilder()
    p = SourcePool(b, "fr")
    p.add_evidence(evidence("A", "B"))
    n = b.lookups
    p.add_evidence(evidence("A", "B"))
    assert b.lookups == n


def test_text_info_is_shown_once_per_text():
    p = pool()
    p.add_evidence(evidence("A", "D"))                     # same text fr-T1
    assert "Vu la loi fictive" in p.get("S1")["block"]
    assert "Vu la loi fictive" not in p.get("S2")["block"]
    assert "[S1]" in p.get("S2")["block"]                  # «see above [S1]»


def test_max_sources():
    p = pool(max_sources=2)
    assert p.add_evidence(evidence("A", "B", "C")) == ["S1", "S2", None]
    assert len(p) == 2


def test_valid_tags_include_replacements_only():
    p = pool()
    p.add_evidence(evidence("A", "B", "C"))
    tags = p.valid_tags()
    assert set(tags) == {"S1", "S2", "S2-R", "S3"}          # C is repealed with no replacement: no S3-R
    assert "S2-R" in p and "S3-R" not in p and "S9" not in p
    assert p.get("S3-R") is None and p.evidence_for("S2-R")["part_id"] == "fr-T7-a2"


def test_amended_article_applies_its_new_wording():
    p = pool()
    p.add_evidence(evidence("A"))
    a = p.applicable("S1")
    assert a.tag == "S1" and not a.historical
    assert "quarante-cinq" in a.text and "trente" not in a.text


def test_repealed_article_points_to_its_replacement():
    p = pool()
    p.add_evidence(evidence("B"))
    a = p.applicable("S1")
    assert a.state == "repealed" and a.historical
    assert a.tag == "S1-R"
    assert "agence fictive" in a.text
    assert "ministère fictif" not in a.text                 # cv.current_text of a repealed article is never applicable


def test_repealed_without_replacement_has_no_applicable_text():
    p = pool()
    p.add_evidence(evidence("C"))
    a = p.applicable("S1")
    assert a.text is None and a.historical and a.tag == "S1"


def test_source_texts_cover_every_legitimate_wording():
    p = pool()
    p.add_evidence(evidence("A", "B"))
    s1 = p.source_texts("S1")
    assert any("trente" in t for t in s1) and any("quarante-cinq" in t for t in s1)
    assert any("agence fictive" in t for t in p.source_texts("S2-R"))
    assert p.source_texts("S9") == []


def test_pool_works_with_the_existing_citation_checker():
    p = pool()
    p.add_evidence(evidence("A", "B"))
    chk = citations.check("Le délai est de 45 jours [S1]. Voir [S2-R] et [S7].", p.sources)
    assert chk["cited"] == ["S1", "S2-R", "S7"] and chk["unknown"] == ["S7"]
    assert "| ✔ S1 |" in citations.table(p.sources, chk, "fr")
    assert "[S1](https://" in citations.link("x [S1]", chk["links"])


def test_prompt_block_and_summary():
    p = pool()
    p.add_evidence(evidence("A", "B"))
    assert "[S1] " in p.prompt_block() and "[S2] " in p.prompt_block()
    assert "[S2] " not in p.prompt_block(["S1"])
    s = p.summary()
    assert s[1]["cite_as"] == "S2-R" and s[0]["cite_as"] == "S1"
    assert all("block" not in x for x in s)


def test_bad_language_is_refused():
    with pytest.raises(ValueError):
        SourcePool(FakeBuilder(), "en")


def test_workflow_state_keeps_old_fields_and_adds_new_ones():
    st = WorkflowState("document", "vérifier ce contrat")          # original positional signature
    assert st.feature == "check" and st.sources == [] and st.output is None and st.steps == []
    st.pool = pool()
    st.pool.add_evidence(evidence("A"))
    assert [s["tag"] for s in st.sources] == ["S1"]
    st.add_error("retrieve", TimeoutError("too slow"))
    st.add_error("plan", "no plan")
    assert st.errors == [{"step": "retrieve", "error": "TimeoutError: too slow"}, {"step": "plan", "error": "no plan"}]
    assert WorkflowState("question", "q").feature == "ask" and WorkflowState("brief", "b").feature == "draft"
