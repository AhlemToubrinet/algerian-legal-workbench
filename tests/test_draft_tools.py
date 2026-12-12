"""Draft tool route: the clause library, the plan tools, the limits and the router. Offline, no model, no index."""
import pytest

from agentic.draft import tool_config as C
from agentic.draft.plan_tools import (GroundingError, IncompletePlan, PlanTooLarge, TemplateNotFound, add_clause,
                                      add_definition, add_obligation, add_section, add_signature_block,
                                      create_document, cross_reference, finalize, flag_missing, load_library,
                                      set_preamble, template_params, templates_for)
from agentic.draft.schemas_tool import ClauseParameter, PlanOut
from agentic.draft.tool_route import LLMCounter, LLMLimit, classify_doc_type, research_queries, route_reason
from agentic.trace import Trace

LIB = load_library()
VALID = {"S1", "S2", "S2-R"}


def plan_fr():
    return create_document("demande_foncier", "Demande", "fr")


# ---------------------------------------------------------------- library
def test_library_entries_are_complete_and_paired():
    keys = {"template_id", "lang", "doc_types", "title", "text", "parameters", "requires_source",
            "grounding_queries", "expected_refs"}
    ids = {}
    for (tid, lang), e in LIB.items():
        assert keys <= set(e), tid
        assert len(tid) <= C.MAX_TEMPLATE_ID_LENGTH
        assert template_params(e) == set(e["parameters"]), tid          # every {param} is declared, and only those
        assert ("{cite}" in e["text"]) == e["requires_source"], tid
        ids.setdefault(tid, set()).add(lang)
    assert all(langs == {"fr", "ar"} for langs in ids.values())          # every template in both languages
    for (tid, lang), e in LIB.items():                                   # same parameters in fr and ar
        assert e["parameters"] == LIB[(tid, "ar" if lang == "fr" else "fr")]["parameters"]


def test_grounded_templates_have_queries_and_refs_and_gaps_are_marked():
    for (tid, lang), e in LIB.items():
        if "demande_foncier" in e["doc_types"] and e["requires_source"]:
            assert e["grounding_queries"] and e["expected_refs"], tid
        if "contrat_travail" in e["doc_types"]:                          # no in-scope article: never a fake source
            assert e["expected_refs"] == [] and e["grounding_queries"] == [], tid
            assert not e["requires_source"] or "todo" in e, tid
    assert "todo" in LIB[("lt_pieces_jointes", "fr")] and LIB[("lt_pieces_jointes", "fr")]["expected_refs"] == []
    note = LIB[("lt_destinataire", "fr")]["note"]
    assert "26-326" in note and "46" in note
    assert "contrat_travail" not in C.TOOL_DOC_TYPES and "contrat_travail" in C.UNGROUNDED_DOC_TYPES


def test_fe_enregistrement_cites_art_12():
    """B1: registration on the investor platform is Loi 23-17 art. 12 (the sole filing route), in both languages;
    art. 13 (processing of registered requests) is a different obligation."""
    fr, ar = LIB[("fe_enregistrement", "fr")], LIB[("fe_enregistrement", "ar")]
    assert "23-17" in fr["expected_refs"][0] and "Art. 12" in fr["expected_refs"][0]
    assert "23-17" in ar["expected_refs"][0] and "المادة 12" in ar["expected_refs"][0]
    assert not any("13" in r for r in fr["expected_refs"] + ar["expected_refs"])
    assert "12" in fr["grounding_queries"][0] and "12" in ar["grounding_queries"][0]


def test_templates_for_filters_by_type_and_language():
    fr = templates_for("demande_foncier", "fr", LIB)
    assert fr and all(e["lang"] == "fr" and "demande_foncier" in e["doc_types"] for e in fr)
    assert {e["template_id"] for e in templates_for("contrat_travail", "ar", LIB)} >= {"ct_parties", "ct_essai"}


# ---------------------------------------------------------------- tools
def test_create_document_checks_the_language():
    with pytest.raises(ValueError):
        create_document("demande_foncier", "x", "en")


def test_add_clause_rejects_unknown_wrong_type_and_long_ids():
    p = plan_fr()
    s = add_section(p, "Objet", 1)
    for tid in ("nope", "ct_parties", "x" * (C.MAX_TEMPLATE_ID_LENGTH + 1), ""):
        with pytest.raises(TemplateNotFound):
            add_clause(p, s, tid, {}, ["S1"], library=LIB, valid_tags=VALID)


def test_a_legal_clause_needs_a_valid_source():
    p = plan_fr()
    s = add_section(p, "Demande", 1)
    with pytest.raises(GroundingError):
        add_clause(p, s, "fe_mode_octroi", {}, [], library=LIB, valid_tags=VALID)
    with pytest.raises(GroundingError):
        add_clause(p, s, "fe_mode_octroi", {}, ["S9"], library=LIB, valid_tags=VALID)   # not in the pool
    cid = add_clause(p, s, "fe_mode_octroi", {}, ["[S2-R]", "S2-R"], library=LIB, valid_tags=VALID)
    assert p.clauses()[0].id == cid and p.clauses()[0].source_passage_ids == ["S2-R"]
    add_clause(p, s, "lt_objet", {}, library=LIB, valid_tags=VALID)                        # no source needed


def test_missing_parameters_are_flagged_never_guessed():
    p = plan_fr()
    s = add_section(p, "Demande", 1)
    add_clause(p, s, "fe_bien_sollicite", {"wilaya": "Blida", "zone": ""}, ["S1"], library=LIB, valid_tags=VALID)
    c = p.clauses()[0]
    assert c.param("wilaya").value == "Blida" and not c.param("wilaya").missing
    assert c.param("superficie").missing and c.param("superficie").value is None and c.param("superficie").missing_reason
    assert c.param("zone").missing
    assert {m.field for m in p.missing_fields} == {"superficie", "zone"}
    assert all(m.template_id == "fe_bien_sollicite" and m.section == s for m in p.missing_fields)


def test_clause_parameter_invariant():
    with pytest.raises(ValueError):
        ClauseParameter("x")                                  # no value and not missing
    with pytest.raises(ValueError):
        ClauseParameter("x", None, True)                      # missing without a reason
    with pytest.raises(ValueError):
        ClauseParameter("x", "v", True, "r")                  # a value and missing
    assert ClauseParameter("x", None, True, "absent").missing


def test_obligations_need_a_source_and_are_capped():
    p = plan_fr()
    s = add_section(p, "Engagements", 1)
    with pytest.raises(GroundingError):
        add_obligation(p, s, "Le concessionnaire respecte le cahier des charges.", [], valid_tags=VALID)
    s2 = add_section(p, "Suite", 2)
    for i in range(C.MAX_FREE_TEXT_OBLIGATIONS):
        add_obligation(p, s if i < 8 else s2, f"Obligation {i}.", ["S1"], valid_tags=VALID)
    with pytest.raises(PlanTooLarge):
        add_obligation(p, s2, "Une de trop.", ["S1"], valid_tags=VALID)


def test_section_clause_tool_call_and_missing_limits():
    p = plan_fr()
    for i in range(C.MAX_SECTIONS_PER_DOC):
        add_section(p, f"S{i}", i + 1)
    with pytest.raises(PlanTooLarge):
        add_section(p, "13th", 13)

    p = plan_fr()
    s = add_section(p, "Objet", 1)
    for _ in range(C.MAX_CLAUSES_PER_SECTION):
        add_clause(p, s, "lt_objet", {}, library=LIB)
    with pytest.raises(PlanTooLarge):
        add_clause(p, s, "lt_objet", {}, library=LIB)

    p = plan_fr()
    with pytest.raises(PlanTooLarge):
        for i in range(C.MAX_MISSING_FIELDS + 1):
            flag_missing(p, f"f{i}", "absent")

    p = plan_fr()
    p.tool_calls = C.MAX_TOTAL_TOOL_CALLS_PER_DRAFT
    with pytest.raises(PlanTooLarge):
        add_section(p, "one too many", 1)


def test_finalize_checks_completeness():
    p = plan_fr()
    with pytest.raises(IncompletePlan):
        finalize(p)                                           # no section
    s = add_section(p, "Objet", 1)
    with pytest.raises(IncompletePlan):
        finalize(p)                                           # empty section
    add_clause(p, s, "lt_objet", {}, library=LIB)
    with pytest.raises(IncompletePlan):
        finalize(p)                                           # nothing cites the law
    add_clause(p, s, "fe_mode_octroi", {}, ["S1"], library=LIB, valid_tags=VALID)
    assert finalize(p).finalized
    with pytest.raises(IncompletePlan):
        add_section(p, "after finalize", 2)


def test_secondary_tools():
    p = plan_fr()
    s = add_section(p, "Demande", 1)
    a = add_clause(p, s, "fe_mode_octroi", {}, ["S1"], library=LIB, valid_tags=VALID)
    b = add_clause(p, s, "fe_redevance", {}, ["S1"], library=LIB, valid_tags=VALID)
    cross_reference(p, b, a)
    assert p.clauses()[1].cross_references == [a]
    with pytest.raises(KeyError):
        cross_reference(p, b, "c99")
    with pytest.raises(GroundingError):
        set_preamble(p, "Vu la loi…", [], valid_tags=VALID)
    set_preamble(p, "Vu la loi…", ["S1"], valid_tags=VALID)
    add_definition(p, "Terrain", "l'assiette foncière sollicitée")
    sig = add_signature_block(p, ["M. X"], library=LIB)
    assert p.sections[-1].id == sig and p.sections[-1].clauses[0].template_id == "lt_signature"
    assert p.sections[-1].clauses[0].param("signataire").value == "M. X"


# ---------------------------------------------------------------- router and budgets
@pytest.mark.parametrize("instruction, brief, expected", [
    ("Rédigez une demande d'octroi.", "Une PME souhaite obtenir un terrain industriel à Blida.", "demande_foncier"),
    ("حرر طلبا", "مؤسسة صغيرة تطلب قطعة أرض في إطار العقار الاقتصادي", "demande_foncier"),
    ("Rédigez un contrat de travail à durée indéterminée.", "Une SARL recrute un comptable.", "contrat_travail"),
    ("Rédigez le contrat.", "Embauche en CDI d'un technicien.", "contrat_travail"),
    ("Rédigez une note juridique sur le foncier économique.", "Terrain demandé par une PME.", "memo"),
    ("Rédigez un document.", "x", "unknown"),
])
def test_classify_doc_type(instruction, brief, expected):
    assert classify_doc_type(instruction, brief) == expected


def test_route_reasons():
    assert route_reason("demande_foncier") is None
    assert route_reason("contrat_travail") == "doc_type=contrat_travail, no in-scope templates"
    assert route_reason("memo").startswith("doc_type=memo")
    assert route_reason("unknown") == "doc_type=unknown, no templates"


def test_research_queries_put_templates_first_dedupe_and_cap():
    qs = research_queries(templates_for("demande_foncier", "fr", LIB), ["q planner", "q planner"])
    assert len(qs) == len(set(qs)) <= C.MAX_RESEARCH_QUERIES
    assert "q planner" not in qs[:1]
    assert research_queries([], ["a", "a", "b"]) == ["a", "b"]


def test_llm_counter_skips_optional_and_stops_required():
    steps = []
    c = LLMCounter(Trace(steps), limit=1)
    assert c.take("guard")
    assert c.take("verify", optional=True) is False and steps[-1]["status"] == "skipped"
    with pytest.raises(LLMLimit):
        c.take("draft.plan")


def test_plan_out_defaults_to_an_empty_plan():
    assert PlanOut().sections == [] and PlanOut.model_validate({}).title == ""
