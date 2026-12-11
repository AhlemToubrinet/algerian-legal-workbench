"""Ask code steps (agentic/ask/claims.py) and schemas, offline, on FICTIONAL sources (tests/fixtures).

The workflow end to end (plan, grade, correct, answer, verify, validate, repair, refusals, call budget) is tested
in test_features.py with a scripted model.
"""
import pytest

from agentic.ask import claims as C
from agentic.ask.schemas import AskAnswer, AskPlan, ClaimFix, Grade, RepairPlan
from agentic.schemas import Claim
from agentic.sources import SourcePool
from fixtures.legal_sources import FakeBuilder, completed


@pytest.fixture
def pool():
    p = SourcePool(FakeBuilder(), "fr")
    p.add_sources(completed("A", "B", "C"))     # S1 amended, S2 repealed (replacement S2-R), S3 repealed, none
    return p


# ---------------------------------------------------------------- schemas (mock mode validates from {})
@pytest.mark.parametrize("schema", [AskPlan, Grade, AskAnswer, ClaimFix, RepairPlan])
def test_every_ask_schema_validates_from_empty(schema):
    schema.model_validate({})


def test_mock_defaults_never_invent_anything():
    assert Grade().verdict == "ambiguous" and AskPlan().queries == [] and AskAnswer().empty
    assert ClaimFix().action == "drop"


def test_schema_values_are_normalised():
    g = Grade.model_validate({"verdict": " Correct ", "relevant": "[s1], S2-r"})
    assert g.verdict == "correct" and g.relevant == ["S1", "S2-R"]
    assert AskPlan.model_validate({"queries": "une seule requête"}).queries == ["une seule requête"]


def test_claims_come_in_a_fixed_order_conclusion_first():
    a = AskAnswer.model_validate({"rules": [{"text": "r1", "tags": ["S1"]}, {"text": " "}],
                                  "application": [{"text": "a1", "tags": ["S2"]}],
                                  "conclusion": {"text": "c", "tags": ["S1"]}})
    assert [c.text for c in a.claims()] == ["c", "r1", "a1"]


# ---------------------------------------------------------------- 5 order
def test_best_evidence_first_and_second_best_last(pool):
    order = [s["tag"] for s in C.order_evidence(pool.sources, ["S3", "S1"])]
    assert order[0] == "S3" and order[-1] == "S1"


def test_without_grade_the_order_follows_retrieval(pool):
    assert [s["tag"] for s in C.order_evidence(pool.sources)] == ["S1", "S3", "S2"]   # probs .91, .86, .55


def test_the_grader_sees_the_law_in_force(pool):
    texts = {tag: (state, txt) for tag, _, state, txt in C.grade_texts(pool)}
    assert "quarante-cinq jours" in texts["S1"][1]                        # the amended wording
    assert "agence fictive" in texts["S2"][1] and texts["S2"][0].startswith("repealed")   # its replacement


# ---------------------------------------------------------------- 8 validate (exact checks)
def test_a_valid_claim_has_no_problem(pool):
    c = Claim(text="Le délai est de quarante-cinq jours", tags=["S1"],
              quote="Le délai de dépôt est de quarante-cinq jours")
    assert C.validate(c, pool) == []


@pytest.mark.parametrize("claim, problem", [
    (Claim(text="Sans source"), "no source cited"),
    (Claim(text="Inventé", tags=["S9"]), "unknown source tag"),
    (Claim(text="Délai", tags=["S1"], quote="Le délai de dépôt est de soixante jours"), "not verbatim"),
    (Claim(text="La demande va au ministère", tags=["S2"]), "S2-R"),            # repealed cited as the law
])
def test_exact_checks_find_each_problem(pool, claim, problem):
    assert any(problem in p for p in C.validate(claim, pool))


def test_a_quote_from_what_the_model_was_shown_under_the_tag_is_verbatim(pool):
    """Real-run lesson: quoting the repealing article shown in the source block was flagged as not verbatim."""
    assert C.validate(Claim(text="Fondement", tags=["S1"], quote="Vu la loi fictive n° 00-01"), pool) == []


def test_a_quote_shortened_with_an_ellipsis_is_verbatim_when_its_pieces_are(pool):
    ok = Claim(text="Délai", tags=["S1"], quote="Le délai … est de quarante-cinq jours")
    bad = Claim(text="Délai", tags=["S1"], quote="Le délai … est de soixante jours")
    assert C.validate(ok, pool) == [] and C.validate(bad, pool)
    assert not C._in_order(["b", "a"], "a b")                            # the pieces must keep their order


def test_a_repealed_article_may_be_cited_when_the_claim_says_so(pool):
    assert C.validate(Claim(text="L'article 7 a été abrogé", tags=["S2"]), pool) == []
    assert C.validate(Claim(text="La demande va à l'agence", tags=["S2", "S2-R"]), pool) == []


def test_tags_written_in_the_text_move_to_the_tags():
    c = C.clean_claim(Claim(text="Le délai est fixé [S1] par le décret [S2-R].", tags=["S1"]))
    assert c.text == "Le délai est fixé par le décret." and c.tags == ["S1", "S2-R"]


# ---------------------------------------------------------------- 9 repair
def test_fixes_are_kept_only_when_they_validate(pool):
    claims = [Claim(text="a", tags=["S9"]), Claim(text="b", tags=["S9"]), Claim(text="c", tags=["S9"]),
              Claim(text="d", tags=["S1"])]
    fixes = [ClaimFix(claim="1", action="rewrite", text="Le délai est de quarante-cinq jours", tags=["S1"]),
             ClaimFix(claim="2", action="rewrite", text="toujours faux", tags=["S8"]),
             ClaimFix(claim="4", action="drop")]
    out, what = C.apply_fixes(claims, fixes, pool, must_fix={1, 2, 3}, may_fix={4})
    assert out[0].tags == ["S1"] and out[1] is None and out[2] is None and out[3] is None
    assert what[1] == "rewritten" and what[2].startswith("dropped (rewrite still invalid")
    assert what[3] == "dropped (not repaired)" and what[4] == "dropped"


def test_a_partly_supported_claim_is_kept_when_not_repaired(pool):
    out, what = C.apply_fixes([Claim(text="d", tags=["S1"])], [], pool, must_fix=set(), may_fix={1})
    assert out[0] is not None and what[1].startswith("kept")


def test_rebuild_puts_claims_back_in_their_section():
    a = AskAnswer.model_validate({"rules": [{"text": "r1", "tags": ["S1"]}, {"text": "r2", "tags": ["S1"]}],
                                  "application": [{"text": "a1", "tags": ["S1"]}],
                                  "conclusion": {"text": "c", "tags": ["S1"]}})
    new = C.rebuild(a, [None, Claim(text="R1", tags=["S1"]), None, Claim(text="A1", tags=["S1"])])
    assert new.conclusion is None and [c.text for c in new.rules] == ["R1"] and [c.text for c in new.application] == ["A1"]


# ---------------------------------------------------------------- render
def test_render_is_irac_with_the_status_from_the_database(pool):
    a = AskAnswer.model_validate({
        "issue": "Où adresser la demande ?",
        "rules": [{"text": "L'article 7 a été abrogé", "tags": ["S2"]},
                  {"text": "La demande est adressée à l'agence", "tags": ["S2-R"],
                   "quote": "La demande est adressée à l'agence fictive"}],
        "conclusion": {"text": "À l'agence fictive.", "tags": ["S2-R"]}})
    md = C.render(a, pool, "fr")
    assert md.index("## Réponse") < md.index("## Question juridique") < md.index("## Règles applicables") \
        < md.index("## État actuel des textes") < md.index("## Avertissement")
    assert "«La demande est adressée à l'agence fictive» [S2-R]" in md
    assert "abrogé — remplacé par Décret fictif n° 95-007" in md
    assert "Application" not in md                                          # empty section left out


def test_render_in_arabic_and_without_conclusion(pool):
    a = AskAnswer.model_validate({"rules": [{"text": "قاعدة", "tags": ["S1"]}]})
    md = C.render(a, pool, "ar")
    assert md.startswith("## الجواب") and C.HEADINGS["ar"]["no_conclusion"] in md and "## تنبيه" in md
