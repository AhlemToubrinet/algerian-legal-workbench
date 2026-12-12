"""Draft tool route: DocumentPlan -> markdown (render.py). Offline; a tiny fake pool with FICTIONAL citations."""
from agentic.draft import tool_config as C
from agentic.draft.plan_tools import add_clause, add_obligation, add_section, create_document, load_library
from agentic.draft.render import HEADINGS, basis_lines, clause_text, cited_tags, render
from agentic.draft.tool_route import unsupported_clauses
from agentic.schemas import ClaimVerdict, VerifyReport
from agentic.sources import Applicable

LIB = load_library()


class FakePool:
    """Only what render reads: applicable() and valid_tags(). Fictional texts."""
    TABLE = {
        "S1": Applicable("in_force", "S1", "Art. 5. — texte fictif.", "Décret fictif n° 90-001, Art. 5", False, ""),
        "S2": Applicable("repealed", "S2-R", "Art. 2. — texte fictif.", "Décret fictif n° 95-007, Art. 2", True, ""),
        "S2-R": Applicable("in_force", "S2-R", "Art. 2. — texte fictif.", "Décret fictif n° 95-007, Art. 2", False,
                           ""),
    }

    def applicable(self, tag):
        return self.TABLE.get(tag)

    def valid_tags(self):
        return {t: "https://example.invalid" for t in self.TABLE}


def sample(lang="fr"):
    p = create_document("demande_foncier", "Demande d'octroi" if lang == "fr" else "طلب منح", lang)
    s1 = add_section(p, "Destinataire" if lang == "fr" else "الجهة", 1)
    add_clause(p, s1, "lt_destinataire", {"wilaya": "Blida"}, ["S2-R"], library=LIB)
    s2 = add_section(p, "Demande" if lang == "fr" else "الطلب", 2)
    add_clause(p, s2, "fe_bien_sollicite", {"wilaya": "Blida", "zone": "zone industrielle"}, ["S1"], library=LIB)
    add_clause(p, s2, "fe_mode_octroi", {}, ["S1", "S2-R"], library=LIB)
    s3 = add_section(p, "Pièces jointes" if lang == "fr" else "المرفقات", 3)
    add_clause(p, s3, "lt_pieces_jointes", {}, library=LIB)
    p.grounding_gaps.append({"template_id": "lt_pieces_jointes", "grounding": "none_in_scope", "reason": "todo"})
    p.assumptions.append("La société est de droit algérien.")
    return p


def test_render_follows_the_system_draft_layout_fr():
    md = render(sample(), FakePool(), "fr", library=LIB)
    heads = [h for h in HEADINGS["fr"].values()]
    pos = [md.index(h) for h in heads]
    assert pos == sorted(pos)                                             # Projet, Fondement, Points, Avertissement
    assert "**Demande d'octroi**" in md and "### Demande" in md


def test_render_layout_ar():
    md = render(sample("ar"), FakePool(), "ar", library=LIB)
    for h in HEADINGS["ar"].values():
        assert h in md
    assert C.MISSING_MARK["ar"].format(field="superficie") in md


def test_missing_values_are_placeholders_and_listed():
    p = sample()
    md = render(p, FakePool(), "fr", library=LIB)
    assert "[À COMPLÉTER : superficie]" in md and "[À COMPLÉTER : liste_pieces]" in md
    todo = md.split(HEADINGS["fr"]["todo"])[1].split(HEADINGS["fr"]["warning"])[0]
    assert "[À COMPLÉTER : superficie]" in todo and "Hypothèse : La société est de droit algérien." in todo
    assert "26-326" in todo                                               # the lt_destinataire note
    assert "Pièces jointes : aucun article" in todo                       # the grounding gap, never a fake source
    assert "«" not in md                                                  # the verifier reads «…» as a quote


def test_clause_text_fills_parameters_and_tags():
    p = sample()
    c = p.clauses()[1]
    text = clause_text(c, p, LIB)
    assert "zone industrielle" in text and "wilaya de Blida" in text and text.rstrip().endswith("[S1].")
    assert "{" not in text
    assert clause_text(p.clauses()[2], p, LIB).count("[S") == 2


def test_free_text_obligation_renders_with_its_tags():
    p = create_document("demande_foncier", "x", "fr")
    s = add_section(p, "Engagements", 1)
    add_obligation(p, s, "Le concessionnaire respecte le cahier des charges.", ["S1"])
    assert clause_text(p.clauses()[0], p, LIB) == "Le concessionnaire respecte le cahier des charges. [S1]"


def test_basis_is_built_from_the_pool_in_order_of_use():
    p = sample()
    assert cited_tags(p) == ["S2-R", "S1"]
    lines = basis_lines(p, FakePool())
    assert lines == ["1. Décret fictif n° 95-007, Art. 2 [S2-R]", "2. Décret fictif n° 90-001, Art. 5 [S1]"]


def test_a_repealed_tag_points_to_its_replacement():
    p = create_document("demande_foncier", "x", "fr")
    s = add_section(p, "Demande", 1)
    add_clause(p, s, "fe_mode_octroi", {}, ["S2"], library=LIB)
    assert "[S2-R]" in basis_lines(p, FakePool())[0]


def test_unverified_clauses_are_marked_not_rewritten():
    p = sample()
    plain = render(p, FakePool(), "fr", library=LIB)
    cid = p.clauses()[1].id
    md = render(p, FakePool(), "fr", library=LIB, unverified=[cid])
    assert md.count(C.UNVERIFIED_MARK["fr"]) == 1
    assert md.replace(" " + C.UNVERIFIED_MARK["fr"], "").split(HEADINGS["fr"]["basis"])[0] == \
        plain.split(HEADINGS["fr"]["basis"])[0]
    assert "non confirmée par la source citée" in md


def test_unsupported_verdicts_map_to_clauses():
    p = sample()
    texts = {c.id: clause_text(c, p, LIB) for c in p.clauses()}
    target = texts["c2"]
    sentence = target.split("[S1]")[0]
    report = VerifyReport(cited=["S1"], verdicts=[
        ClaimVerdict(claim=sentence + "[S1].", tags=["S1"], verdict="unsupported"),
        ClaimVerdict(claim="1. Décret fictif n° 90-001, Art. 5 [S1]", tags=["S1"], verdict="supported")], issues=[])
    assert unsupported_clauses(report, texts) == ["c2"]
    assert unsupported_clauses(VerifyReport(cited=[], verdicts=[], issues=[]), texts) == []
