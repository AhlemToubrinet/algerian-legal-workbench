"""Draft tool route end to end, offline: guard -> plan -> research -> draft.plan -> tools -> render -> verify ->
critic (skipped) -> finalize -> docx, and every prose fallback.

The model is a scripted fake (by system prompt) or the gateway's mock mode; retrieval is the FICTIONAL
RetrievingBuilder (every query finds A then B: S1 = an amended article, S2 = a repealed one replaced by S2-R).
These tests check wiring, routing and controls, not legal quality.
"""
import asyncio
import json
from pathlib import Path

import pytest

from agentic import graph
from agentic.budget import Budget
from agentic.draft import tool_route
from agentic.draft.prompts import OUTLINE_PROMPT, SYSTEM_DRAFT
from agentic.draft.prompts_tool import DRAFT_PLAN, REVISE_PLAN, revise_plan_prompt
from agentic.prompts import GUARD_PROMPT, PLAN_PROMPT, VERIFY_PROMPT
from agentic.runtime import Runtime
from fixtures.legal_sources import RetrievingBuilder
from gateway import config, llm
from rag.settings import Settings

ENTRY_KEYS = {"answer", "refused", "citations", "passages"}
B01 = {"id": "b01", "instruction": "Rédigez une demande d'octroi d'un terrain relevant du foncier économique.",
       "brief": "La SARL Exemple (PME fictive) souhaite obtenir un terrain de 5 000 m² dans la wilaya de Blida pour "
                "une unité de production ; 25 emplois prévus. Montant de l'investissement non arrêté."}
CDI = {"id": "b02", "instruction": "Rédigez un contrat de travail à durée indéterminée.",
       "brief": "Une SARL recrute un comptable à Alger. Salaire non précisé."}


def p(name, value=None):
    return {"name": name, "value": value, "missing": value is None,
            "missing_reason": "non précisé dans le brief" if value is None else ""}


def clause(tid, params=(), tags=()):
    return {"template_id": tid, "parameters": list(params), "source_tags": list(tags), "text": ""}


PLAN_B01 = {
    "title": "Demande d'octroi d'un terrain relevant du foncier économique",
    "sections": [
        {"title": "En-tête", "clauses": [clause("lt_entete", [p("raison_sociale", "SARL Exemple"),
                                                              p("forme_juridique", "SARL")])]},
        {"title": "Destinataire", "clauses": [clause("lt_destinataire", [p("wilaya", "Blida")], ["S2-R"])]},
        {"title": "Objet", "clauses": [clause("lt_objet")]},
        {"title": "Projet d'investissement", "clauses": [
            clause("fe_projet", [p("objet_projet", "une unité de production"), p("montant_investissement"),
                                 p("emplois_prevus", "25")], ["S1"])]},
        {"title": "Terrain et mode d'octroi", "clauses": [
            clause("fe_bien_sollicite", [p("superficie", "5 000 m²"), p("zone"), p("wilaya", "Blida")], ["S1"]),
            clause("fe_mode_octroi", [], ["S2"])]},                       # repealed tag: cited as S2-R by code
        {"title": "Engagements", "clauses": [clause("fe_engagements", [p("delai_realisation")], ["S1"]),
                                             clause("fe_redevance", [], ["S1"])]},
        {"title": "Pièces jointes", "clauses": [clause("lt_pieces_jointes", [p("liste_pieces")])]},
        {"title": "Signature", "clauses": [clause("lt_signature", [p("lieu", "Blida")])]},
    ],
    "assumptions": ["La demande est déposée par le gérant de la société."],
}


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "load_dotenv", lambda path: None)
    monkeypatch.setenv("LLM_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("MODEL", "local")
    monkeypatch.delenv("MODEL_FAST", raising=False)
    monkeypatch.delenv("AGENT_TIME_BUDGET", raising=False)


@pytest.fixture
def rt(tmp_path):
    return Runtime(settings=Settings(out_dir=tmp_path / "out"), context=RetrievingBuilder())


def scripted(monkeypatch, plan=None, verify=None, revised=None):
    """A fake provider answering by system prompt; returns the steps it saw."""
    seen = []

    def reply(system, user):
        if system == GUARD_PROMPT:
            seen.append("guard")
            if "couscous" in user:
                return '{"allowed": false, "category": "out_of_scope", "language": "fr", "reason": "cuisine"}'
            return '{"allowed": true, "category": "in_scope", "language": "fr"}'
        if system == PLAN_PROMPT:
            seen.append("plan")
            return '{"queries": ["foncier économique concession"], "summary": "test"}'
        if system == DRAFT_PLAN:
            seen.append("draft.plan")
            return json.dumps(plan if plan is not None else PLAN_B01, ensure_ascii=False)
        if system == REVISE_PLAN:
            seen.append("draft.revise")
            assert "CURRENT PLAN" in user and "INSTRUCTION" in user and "SOURCES" in user
            return json.dumps(revised, ensure_ascii=False)
        if system == VERIFY_PROMPT:
            seen.append("verify")
            return verify or '{"verdicts": [{"claim": "1", "verdict": "supported"}]}'
        if system == OUTLINE_PROMPT:
            seen.append("outline")
            return '{"title": "Projet", "sections": [{"id": "s1", "title": "Objet", "content": "x"}]}'
        if system == SYSTEM_DRAFT:
            seen.append("draft")
            return "## Projet\nTexte [S1]."
        raise AssertionError(f"unexpected prompt: {system[:60]}")

    async def _chat(profile, messages):
        return reply(messages[0]["content"], messages[-1]["content"]), "", {"model": "fake", "finish_reason": "stop"}

    monkeypatch.setattr(llm, "_chat", _chat)
    return seen


def run(c):
    return asyncio.run(c)


def solve(task, rt, use_llm=True, budget=None):
    state = graph.new_state(task, ".", budget or Budget.batch_task())
    return run(tool_route.run(state, rt, use_llm=use_llm))


def routes(r):
    return [(s["route"], s["reason"]) for s in r["steps"] if s["step"] == "draft_route"]


def steps(r, name):
    return [s for s in r["steps"] if s["step"] == name]


# ---------------------------------------------------------------- the tool route (Phase 5: brief b01)
def test_b01_goes_through_the_tool_route(monkeypatch, rt):
    seen = scripted(monkeypatch)
    r = solve(B01, rt)
    assert routes(r) == [("tool", "doc_type=demande_foncier")]
    assert seen[:4] == ["guard", "plan", "draft.plan", "verify"]          # no outline, no prose writing
    assert "outline" not in seen and "draft" not in seen
    md = r["final_markdown"]
    for h in ("## Projet", "## Fondement juridique", "## Points à compléter ou à vérifier", "## Avertissement"):
        assert h in md
    assert "[À COMPLÉTER : montant_investissement]" in md and "5 000 m²" in md
    assert set(r["entry"]) == ENTRY_KEYS and r["entry"]["citations"] and not r["refused"]
    plan = r["artifacts"]["document_plan"]
    assert len(plan["sections"]) == 8 and plan["tool_calls"] <= 100
    tags = {t for s in plan["sections"] for c in s["clauses"] for t in c["source_passage_ids"]}
    assert tags == {"S1", "S2-R"}                                         # the repealed S2 is cited as S2-R
    assert steps(r, "critic")[0]["status"] == "skipped" and steps(r, "critic")[0]["reason"] == "not implemented"
    gaps = steps(r, "grounding")
    assert [(g["template_id"], g["grounding"]) for g in gaps] == [("lt_pieces_jointes", "none_in_scope")]
    files = r["artifacts"]["files"]
    assert len(files) == 1 and Path(files[0]["path"]).is_file() and files[0]["path"].endswith(".docx")


def test_unsupported_clauses_get_a_mark_and_no_rewrite(monkeypatch, rt):
    verdicts = {"verdicts": [{"claim": str(i), "verdict": "unsupported", "reason": "x"} for i in range(1, 9)]}
    seen = scripted(monkeypatch, verify=json.dumps(verdicts))
    r = solve(B01, rt)
    assert routes(r) == [("tool", "doc_type=demande_foncier")]
    assert steps(r, "mark_unverified") and steps(r, "mark_unverified")[0]["clauses"]
    assert "[À VÉRIFIER]" in r["final_markdown"]
    assert seen.count("draft.plan") == 1 and "draft" not in seen         # no LLM repair or rewrite


# ---------------------------------------------------------------- fallbacks and refusals (Phase 6)
def test_cdi_brief_falls_back_to_prose(monkeypatch, rt):
    seen = scripted(monkeypatch)
    r = solve(CDI, rt)
    assert routes(r) == [("prose_fallback", "doc_type=contrat_travail, no in-scope templates")]
    assert "draft.plan" not in seen and "draft" in seen                   # agent.run wrote it
    assert r["artifacts"]["doc_type"] == "contrat_travail"


@pytest.mark.parametrize("instruction, doc_type", [
    ("Rédigez une note juridique sur le foncier économique.", "memo"),
    ("Rédigez un document.", "unknown"),
])
def test_memo_and_untyped_documents_fall_back(monkeypatch, rt, instruction, doc_type):
    scripted(monkeypatch)
    r = solve({"id": "b3", "instruction": instruction, "brief": "x"}, rt)
    assert [x[0] for x in routes(r)] == ["prose_fallback"] and routes(r)[0][1].startswith(f"doc_type={doc_type}")


def test_a_plan_too_large_falls_back_after_the_route_decision(monkeypatch, rt):
    big = {"title": "x", "sections": [{"title": f"S{i}", "clauses": [clause("lt_objet")]} for i in range(50)]}
    scripted(monkeypatch, plan=big)
    r = solve(B01, rt)
    rs = routes(r)
    assert rs[0] == ("tool", "doc_type=demande_foncier") and rs[1][0] == "prose_fallback"
    assert rs[1][1].startswith("PlanTooLarge")


def test_a_tag_outside_the_pool_is_a_grounding_error(monkeypatch, rt):
    bad = {"title": "x", "sections": [{"title": "Demande", "clauses": [clause("fe_mode_octroi", [], ["S9"])]}]}
    scripted(monkeypatch, plan=bad)
    r = solve(B01, rt)
    assert routes(r)[1][0] == "prose_fallback" and routes(r)[1][1].startswith("GroundingError")


def test_an_unknown_template_falls_back(monkeypatch, rt):
    bad = {"title": "x", "sections": [{"title": "Demande", "clauses": [clause("invented_clause", [], ["S1"])]}]}
    scripted(monkeypatch, plan=bad)
    assert routes(solve(B01, rt))[1][1].startswith("TemplateNotFound")


def test_out_of_scope_is_refused_by_the_guard(monkeypatch, rt):
    seen = scripted(monkeypatch)
    r = solve({"id": "b4", "instruction": "Rédigez une recette de couscous.", "brief": "couscous"}, rt)
    assert routes(r) == [("refused", "guard: out_of_scope")] and r["refused"]
    assert seen == ["guard"]


def test_without_llm_the_prose_route_answers(monkeypatch, rt):
    r = solve(B01, rt, use_llm=False)
    assert routes(r) == [("prose_fallback", "use_llm=False")] and "files" not in r["artifacts"]


def test_draft_plan_has_its_own_cap(monkeypatch, rt):
    """A1: "draft.plan" must not inherit the shared 15 s "plan" cap (CAPS looks at the last word of the step)."""
    scripted(monkeypatch)
    caps, real = [], tool_route.write_structured

    async def spy(step, *a, **kw):
        caps.append((step, kw.get("cap")))
        return await real(step, *a, **kw)

    monkeypatch.setattr(tool_route, "write_structured", spy)
    r = solve(B01, rt)
    assert caps == [("draft.plan", tool_route.NO_CAP_S)]       # no time limit: in effect no cap (not the shared 15 s)
    assert routes(r) == [("tool", "doc_type=demande_foncier")]


def test_late_fallback_without_time_answers_from_the_pool(monkeypatch, rt):
    """A2: a fallback after research with less than PROSE_FALLBACK_MIN_S left does not restart the prose route."""
    bad = {"title": "x", "sections": [{"title": "Demande", "clauses": [clause("invented_clause", [], ["S1"])]}]}
    seen = scripted(monkeypatch, plan=bad)
    monkeypatch.setattr(tool_route.C, "DRAFT_TIME_BUDGET_S", 0.0)          # keep the 60 s given (no draft budget)
    r = solve(B01, rt, budget=Budget(60.0))                               # 60 s < 90 s: no time for prose
    rs = routes(r)
    assert rs[0] == ("tool", "doc_type=demande_foncier") and rs[1][0] == "sources_only"
    assert rs[1][1].startswith("TemplateNotFound") and "for the prose route" in rs[1][1]
    assert "outline" not in seen and "draft" not in seen                  # agent.run was not started
    assert r["artifacts"]["draft_route"]["route"] == "sources_only"
    assert r["answer"].strip() and "files" not in r["artifacts"]


def test_mock_mode_gives_an_empty_plan_and_falls_back(monkeypatch, rt):
    monkeypatch.setenv("MODEL", "mock")
    r = solve(B01, rt)
    rs = routes(r)
    assert rs[0][0] == "tool" and rs[-1] == ("prose_fallback", "plan builder returned no plan")
    assert set(r["entry"]) == ENTRY_KEYS
    json.dumps(r["entry"], ensure_ascii=False)


# ---------------------------------------------------------------- follow-up revision (draft.revise)
def first_draft(monkeypatch, rt, revised):
    """b01 through the tool route, keeping the state for the follow-up."""
    seen = scripted(monkeypatch, revised=revised)
    state = graph.new_state(B01, ".", Budget.batch_task())
    r = run(tool_route.run(state, rt))
    assert routes(r) == [("tool", "doc_type=demande_foncier")]
    return state, r, seen


def revised_plan(**changes):
    plan = json.loads(json.dumps(PLAN_B01, ensure_ascii=False))
    for fn in changes.values():
        fn(plan)
    return plan


def test_plan_to_out_round_trips(monkeypatch, rt):
    state, r, _ = first_draft(monkeypatch, rt, None)
    out = tool_route.plan_to_out(r["artifacts"]["document_plan"])
    again = tool_route.execute_plan(out, "demande_foncier", "fr", state.pool)
    assert again.to_dict()["sections"] == r["artifacts"]["document_plan"]["sections"]


def test_revision_changes_only_what_is_asked(monkeypatch, rt):
    def area(plan):                                # the instruction's change
        plan["sections"][4]["clauses"][0]["parameters"][0]["value"] = "8 000 m²"

    def drop_tag(plan):                            # a model slip on a clause it was told not to touch
        plan["sections"][5]["clauses"][0]["source_tags"] = []
    state, r, seen = first_draft(monkeypatch, rt, revised_plan(a=area, b=drop_tag))
    r2 = run(tool_route.revise(state, rt, "La superficie demandée est de 8 000 m²."))
    assert seen.count("draft.revise") == 1 and seen.count("draft.plan") == 1        # no new plan, no research
    md = r2["final_markdown"]
    assert "8 000 m²" in md and "5 000 m²" not in md
    rev = state.artifacts["revisions"][-1]
    assert rev["status"] == "applied" and rev["changed"] == ["fe_bien_sollicite"]
    assert rev["added"] == [] and rev["removed"] == [] and rev["tags_restored"] == 1
    plan = r2["artifacts"]["document_plan"]
    assert plan["sections"][5]["clauses"][0]["source_passage_ids"] == ["S1"]        # rule 7, enforced by code
    assert len(r2["artifacts"]["files"]) == 2                                        # a new .docx


def test_revision_that_breaks_the_plan_keeps_the_draft(monkeypatch, rt):
    def invent(plan):
        plan["sections"][2]["clauses"].append(clause("clause_inventee", [], ["S1"]))
    state, r, _ = first_draft(monkeypatch, rt, revised_plan(a=invent))
    r2 = run(tool_route.revise(state, rt, "Ajoutez une clause de confidentialité."))
    rev = state.artifacts["revisions"][-1]
    assert rev["status"] == "kept" and rev["reason"].startswith("TemplateNotFound")
    assert r2["entry"]["answer"] == r["entry"]["answer"] and routes(r2) == routes(r)  # same draft, no prose restart


def test_ambiguous_instruction_changes_nothing(monkeypatch, rt):
    def ask(plan):
        plan["assumptions"].append("Instruction ambiguë : « modifiez le terrain » ne précise pas quoi changer.")
    state, r, _ = first_draft(monkeypatch, rt, revised_plan(a=ask))
    run(tool_route.revise(state, rt, "Modifiez le terrain."))
    rev = state.artifacts["revisions"][-1]
    assert rev["status"] == "kept" and rev["reason"] == "no change"
    assert rev["new_assumptions"] == ["Instruction ambiguë : « modifiez le terrain » ne précise pas quoi changer."]


def test_value_given_is_never_missing():
    old = tool_route.plan_to_out({"title": "t", "sections": [{"title": "s", "clauses": [
        {"template_id": "fe_projet", "source_passage_ids": ["S1"], "parameters": [
            {"name": "montant_investissement", "value": None, "missing": True, "missing_reason": "x"}]}]}]})
    new = old.model_copy(deep=True)
    p = new.sections[0].clauses[0].parameters[0]
    p.value, p.missing = "50 000 000 DA", True                                       # the model forgot missing=False
    new, diff = tool_route.enforce_revision(old, new)
    assert (p.missing, p.missing_reason) == (False, "") and diff["changed"] == ["fe_projet"]


def test_revise_needs_a_finished_draft(rt):
    state = graph.new_state(B01, ".", Budget.batch_task())
    with pytest.raises(ValueError):
        run(tool_route.revise(state, rt, "x"))


def test_revise_prompt_carries_plan_and_instruction():
    msg = revise_plan_prompt('{"title": "T"}', "Supprimez la clause de redevance.", [], "\n[S1] texte", "fr")
    assert '{"title": "T"}' in msg and "Supprimez la clause de redevance." in msg and "[S1] texte" in msg
    for rule in ("ENTIRE updated plan", "Do NOT touch any clause", "set \"missing\": false",
                 "Preserve every existing source_tag", "ambiguous"):
        assert rule in REVISE_PLAN
