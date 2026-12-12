"""Draft tool route: DocumentPlan -> markdown (render.py). Offline; a tiny fake pool with FICTIONAL citations."""
from pathlib import Path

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
        "S3": Applicable("amended", "S3", "Art. 7. — texte fictif modifié.", "Décret fictif n° 99-003, Art. 7", False,
                         "amended by Décret fictif n° 05-010"),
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


def test_missing_reason_follows_the_document_language():
    """C1: the reason shown for a missing field is always in the document's language, whatever the model wrote."""
    p = sample("ar")
    for m in p.missing_fields:
        m.reason = "not stated in the brief"                              # what the model copied from the prompt
    md = render(p, FakePool(), "ar", library=LIB)
    assert C.MISSING_REASON["ar"] in md and "not stated" not in md
    md_fr = render(sample(), FakePool(), "fr", library=LIB)
    assert C.MISSING_REASON["fr"] in md_fr
    root = Path(__file__).resolve().parents[1] / "agentic" / "draft"
    assert not any("not stated in the brief" in f.read_text(encoding="utf-8") for f in root.glob("*.py"))


def test_amended_source_is_flagged():
    """C2: an amended article keeps its tag (no «-R»: that is only for a repealed one) and gets a visible note,
    in the clause and in «Fondement juridique»; an article in force gets none."""
    p = create_document("demande_foncier", "x", "fr")
    s = add_section(p, "Projet", 1)
    add_clause(p, s, "fe_mode_octroi", {}, ["S3"], library=LIB)
    add_clause(p, s, "fe_redevance", {}, ["S1"], library=LIB)
    amended, in_force = p.clauses()
    note = "[S3 — article modifié par Décret fictif n° 05-010, vérifier la version applicable]"
    assert clause_text(amended, p, LIB, FakePool()).endswith(note)
    assert "modifié" not in clause_text(in_force, p, LIB, FakePool())
    assert clause_text(amended, p, LIB) == clause_text(amended, p, LIB, None)     # verdict matching: no note
    basis = basis_lines(p, FakePool())
    assert basis[0].startswith("1. Décret fictif n° 99-003, Art. 7 [S3]") and "modifié par Décret fictif n° 05-010" in basis[0]
    assert "modifié" not in basis[1]
    md = render(p, FakePool(), "fr", library=LIB)
    assert note in md and "[S3-R]" not in md and "«" not in md
    ar = create_document("demande_foncier", "x", "ar")
    add_clause(ar, add_section(ar, "المشروع", 1), "fe_mode_octroi", {}, ["S3"], library=LIB)
    assert "مادة معدّلة بموجب Décret fictif n° 05-010" in clause_text(ar.clauses()[0], ar, LIB, FakePool())


def test_project_description_is_lowercased():
    """C3: «porte sur Usine de meubles» -> «porte sur usine de meubles»; acronyms and names are left alone."""
    def projet(value):
        p = create_document("demande_foncier", "x", "fr")
        add_clause(p, add_section(p, "Projet", 1), "fe_projet", {"objet_projet": value}, ["S1"], library=LIB)
        return clause_text(p.clauses()[0], p, LIB)
    assert "porte sur usine de meubles," in projet("Usine de meubles")
    assert "porte sur SPA de transformation," in projet("SPA de transformation")
    p = create_document("demande_foncier", "x", "fr")
    add_clause(p, add_section(p, "Terrain", 1), "fe_bien_sollicite", {"wilaya": "Blida", "zone": "Rouiba"}, ["S1"],
               library=LIB)
    text = clause_text(p.clauses()[0], p, LIB)
    assert "wilaya de Blida" in text and "Rouiba" in text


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


def test_text_tidying_unit_duplicate_word_and_elision():
    from agentic.draft.render import _BARE_NUMBER, _ELIDE_DE, _FIRST_WORD
    assert _BARE_NUMBER.fullmatch("3000") and _BARE_NUMBER.fullmatch("8 000") and not _BARE_NUMBER.fullmatch("8 000 m²")
    assert _ELIDE_DE.sub(r"\1'", "wilaya de Alger, superficie de 8 000") == "wilaya d'Alger, superficie de 8 000"
    assert _ELIDE_DE.sub(r"\1'", "situé dans [À COMPLÉTER : zone], wilaya de Blida") == "situé dans [À COMPLÉTER : zone], wilaya de Blida"
    assert _FIRST_WORD.match(" emplois. Ces").group(1) == "emplois"
