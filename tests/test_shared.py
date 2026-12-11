"""Shared components (agentic/shared/*) and the deterministic checks added to agentic/verify/citations.py.

Offline: the provider is replaced by a scripted fake (gateway.llm._chat), retrieval by a fake ContextBuilder
on fictional sources. These tests check behaviour and controls, not legal quality.
"""
import asyncio
import json

import pytest

from agentic import runtime as R
from agentic.budget import Budget
from agentic.schemas import Finding, VerifyReport
from agentic.shared import (finalize, guard, make_plan, repair, research, short_cite, answer_entry, verify, write,
                            write_structured, Written)
from agentic.sources import SourcePool
from agentic.state import TaskOutput, WorkflowState
from agentic.trace import Trace
from agentic.verify import citations
from fixtures.legal_sources import FakeBuilder, evidence
from gateway import ProviderError, config, llm


# ---------------------------------------------------------------- fakes
@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "load_dotenv", lambda path: None)
    monkeypatch.setenv("LLM_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("MODEL", "local")                   # a real profile, but the provider call is faked
    monkeypatch.delenv("MODEL_FAST", raising=False)


def script(monkeypatch, handler):
    """handler(system, user) -> reply text (or raises). Returns the list of (system, user) seen."""
    seen = []

    async def _chat(profile, messages):
        system, user = messages[0]["content"], messages[-1]["content"]
        seen.append((system, user))
        out = handler(system, user)
        if asyncio.iscoroutine(out):
            out = await out
        return out, "", {"model": "fake", "finish_reason": "stop"}

    monkeypatch.setattr(llm, "_chat", _chat)
    return seen


def fail(*_):
    raise ProviderError("provider down")


class FakeContext(FakeBuilder):
    """Retrieval by query: QUERIES[q] = (evidence names, confident) ; «boom» fails."""
    QUERIES = {"délai": (["A", "D"], True), "demande": (["B", "A"], True), "formulaire": (["C"], False)}

    def retrieve(self, question, n=None, lang=None):
        if question == "boom":
            raise ValueError("index broken")
        names, conf = self.QUERIES.get(question, ([], False))
        res = evidence(*names)
        for i, e in enumerate(res):
            e["prob"] = round(e["prob"] - 0.01 * i, 3)
        return {"query": question, "lang": lang or "fr", "confident": conf,
                "best_prob": res[0]["prob"] if res else None, "results": res[: n or 8]}


def rt():
    return R.Runtime(context=FakeContext())


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- guard
def test_guard_empty_request_needs_no_model(monkeypatch):
    seen = script(monkeypatch, fail)
    d = run(guard("   "))
    assert not d.allowed and d.category == "unclear" and seen == []


def test_guard_keeps_fields_consistent_and_fills_language(monkeypatch):
    script(monkeypatch, lambda s, u: '{"allowed": true, "category": "out_of_scope", "reason": "cuisine"}')
    d = run(guard("Quelle est la recette du couscous royal ?"))
    assert not d.allowed and d.category == "out_of_scope" and d.language == "fr"


def test_guard_fails_open_when_the_model_is_down(monkeypatch):
    script(monkeypatch, fail)
    t = Trace()
    d = run(guard("ما هي مهام الوكالة؟", trace=t))
    assert d.allowed and d.language == "ar" and "not screened" in d.reason
    assert t.steps[0]["fail_open"] is True and t.steps[0]["status"] == "ok"


def test_guard_without_llm(monkeypatch):
    seen = script(monkeypatch, fail)
    assert run(guard("question", use_llm=False)).allowed and seen == []


# ---------------------------------------------------------------- planner
def test_plan_from_the_model_is_cleaned(monkeypatch):
    script(monkeypatch, lambda s, u: json.dumps({"language": "xx", "summary": "contrat",
                                                  "queries": ["q1", " q1 ", "", "q2", "q3", "q4", "q5", "q6"]}))
    p = run(make_plan("document", "vérifier", "texte", "fr", max_queries=3))
    assert p.queries == ["q1", "q2", "q3"] and p.language == "fr" and p.summary == "contrat"


@pytest.mark.parametrize("handler", [fail, lambda s, u: '{"queries": []}'])
def test_plan_falls_back_to_the_instruction(monkeypatch, handler):
    script(monkeypatch, handler)
    t = Trace()
    p = run(make_plan("brief", "Rédigez une demande", "brief", "fr", trace=t))
    assert p.queries == ["Rédigez une demande"] and t.steps[0]["planned_by"].startswith("fallback")


# ---------------------------------------------------------------- researcher
def test_research_merges_queries_and_keeps_the_best():
    r, pool = rt(), SourcePool(FakeBuilder(), "fr")
    out = run(research(["délai", "demande", "formulaire"], pool, r, per_query=2, max_new=3))
    assert len(pool) == 3                                   # A, D, B, C -> best 3 distinct articles
    assert {pool.get(t)["ev"]["part_id"] for t in out.tags} == {s["ev"]["part_id"] for s in pool.sources}
    assert out.low_confidence == ["formulaire"] and out.confident
    assert set(out.by_query) == {"délai", "demande", "formulaire"}


def test_research_survives_a_failing_query_and_tags_stay_stable():
    r, pool = rt(), SourcePool(FakeBuilder(), "fr")
    t = Trace()
    first = run(research(["boom", "délai"], pool, r, per_query=2, trace=t))
    assert first.failed == ["boom"] and len(pool) == 2
    before = {s["tag"]: s["ev"]["part_id"] for s in pool.sources}
    run(research(["demande", "formulaire"], pool, r, per_query=2))           # e.g. during repair
    assert {k: pool.get(k)["ev"]["part_id"] for k in before} == before
    assert len(pool) == 4
    assert t.steps[0]["step"] == "retrieve" and "skipped_reason" in t.steps[0]


def test_research_out_of_time_still_runs_the_first_query_only():
    """Retrieval is never cut (it cannot be stopped); the budget only prevents starting more queries."""
    r, pool = rt(), SourcePool(FakeBuilder(), "fr")
    b = Budget(0.001, reserve=0)
    import time
    time.sleep(0.01)
    t = Trace()
    out = run(research(["délai", "demande"], pool, r, budget=b, trace=t))
    assert out.failed == ["demande"] and len(pool) == 2      # the first query's sources are kept
    assert [s["status"] for s in t.steps] == ["ok", "skipped", "ok"]


def test_slow_retrieval_is_not_discarded():
    """Real-index lesson: a search slower than any step cap must still deliver its sources."""
    import time

    class Slow(FakeContext):
        def retrieve(self, question, n=None, lang=None):
            time.sleep(0.3)
            return super().retrieve(question, n, lang)

    r, pool = R.Runtime(context=Slow()), SourcePool(FakeBuilder(), "fr")
    out = run(research(["délai"], pool, r, budget=Budget(0.1, reserve=0)))
    assert len(pool) == 2 and out.failed == []


# ---------------------------------------------------------------- writer
def test_write_removes_reasoning_and_detects_refusal(monkeypatch):
    script(monkeypatch, lambda s, u: "<think>hmm</think>**[REFUSED]** Hors du champ du droit algérien.")
    w = run(write("answer", "sys", "prompt"))
    assert w.refused and w.answer == "Hors du champ du droit algérien." and "hmm" in w.reasoning


def test_write_never_raises(monkeypatch):
    script(monkeypatch, fail)
    w = run(write("answer", "sys", "prompt"))
    assert w.answer == "" and "ProviderError" in w.error


def test_write_structured(monkeypatch):
    script(monkeypatch, lambda s, u: '{"label": "non_compliant", "tags": ["[s1]"], "clause_id": "3"}')
    f = run(write_structured("analyze", "sys", "p", Finding))
    assert f.label == "non_compliant" and f.tags == ["S1"]
    script(monkeypatch, fail)
    assert run(write_structured("analyze", "sys", "p2", Finding)) is None


# ---------------------------------------------------------------- deterministic checks (citations.py)
def pool_ab():
    p = SourcePool(FakeBuilder(), "fr")
    p.add_evidence(evidence("A", "B", "C"))               # S1 amended, S2 repealed->S2-R, S3 repealed no replacement
    return p


def test_sentences_keep_article_numbers_and_tags_together():
    s = citations.sentences("Selon l'Art. 5 du décret n° 90-001, le délai change. [S1] Ensuite rien.\nفقرة [S2]")
    assert s[0] == "Selon l'Art. 5 du décret n° 90-001, le délai change [S1]."
    assert s[1] == "Ensuite rien." and s[-1] == "فقرة [S2]"
    assert citations.cited_sentences("Règle un. [S1][S2-R] Règle deux [S3].") == [
        ("Règle un [S1][S2-R].", ["S1", "S2-R"]), ("Règle deux [S3].", ["S3"])]


def test_quotes_must_be_verbatim():
    p = pool_ab()
    ok = "Le délai est fixé : «Le délai de dépôt est de quarante-cinq jours» [S1]."
    bad = "Le texte dit «Le délai de dépôt est de soixante jours» [S1]."
    assert citations.quote_issues(ok, p) == []
    assert citations.quote_issues("Il prévoyait «le délai de dépôt est de trente jours» [S1].", p) == []  # published wording
    issues = citations.quote_issues(bad, p)
    assert len(issues) == 1 and issues[0]["kind"] == "quote_mismatch"


def test_quotes_from_the_users_document_are_allowed():
    p = pool_ab()
    doc = "Clause 3 : La durée de la concession est de 99 ans renouvelable."
    a = "Le contrat prévoit «La durée de la concession est de 99 ans» alors que [S1] fixe autre chose."
    assert citations.quote_issues(a, p, material=doc) == []
    assert len(citations.quote_issues(a, p)) == 1


def test_repealed_article_cited_as_current_is_flagged():
    p = pool_ab()
    assert [i["tag"] for i in citations.repealed_issues("La demande va au ministère [S2].", p)] == ["S2"]
    assert citations.repealed_issues("La demande va à l'agence [S2-R], l'article [S2] étant abrogé.", p) == []
    assert citations.repealed_issues("La demande va à l'agence [S2][S2-R].", p) == []
    assert [i["tag"] for i in citations.repealed_issues("Le formulaire est obligatoire [S3].", p)] == ["S3"]
    assert citations.repealed_issues("Le délai est de 45 jours [S1].", p) == []


def test_unknown_tags_and_uncited_answers():
    p = pool_ab()
    kinds = [i["kind"] for i in citations.tag_issues("Texte [S9].", p)]
    assert kinds == ["unknown_tag"]
    assert [i["kind"] for i in citations.tag_issues("Aucune citation.", p)] == ["no_citation"]
    assert citations.tag_issues("Aucune citation.", p, refused=True) == []


# ---------------------------------------------------------------- verifier
def test_verify_combines_deterministic_and_semantic(monkeypatch):
    p = pool_ab()
    seen = script(monkeypatch, lambda s, u: json.dumps({"verdicts": [
        {"claim": "1", "verdict": "supported"}, {"claim": "2", "verdict": "unsupported", "reason": "pas dans S1"}]}))
    a = "Le délai est de quarante-cinq jours [S1].\nLe dépôt se fait en ligne [S1].\nVoir aussi [S9]."
    rep = run(verify(a, p))
    assert [v.verdict for v in rep.verdicts] == ["supported", "unsupported"]
    assert {i.kind for i in rep.issues} == {"unknown_tag", "unsupported_claim"} and not rep.ok
    assert "quarante-cinq" in seen[0][1]                    # the model judged against the applicable wording


def test_verify_when_the_model_is_down(monkeypatch):
    p = pool_ab()
    script(monkeypatch, fail)
    t = Trace()
    rep = run(verify("Le délai est de quarante-cinq jours [S1].", p, trace=t))
    assert rep.ok and rep.verdicts[0].verdict == "not_checked"
    assert t.steps[0]["semantic"].startswith("not checked")


def test_verify_in_mock_mode(monkeypatch):
    monkeypatch.setenv("MODEL", "mock")
    assert run(verify("Le délai est de quarante-cinq jours [S1].", pool_ab())).ok


# ---------------------------------------------------------------- repair
def bad_report():
    return VerifyReport(issues=[{"kind": "unknown_tag", "tag": "S9", "detail": "x"},
                                {"kind": "repealed_as_current", "tag": "S2", "detail": "y"}])


def test_repair_is_skipped_when_not_needed_or_no_time(monkeypatch):
    seen = script(monkeypatch, fail)
    p, w = pool_ab(), Written(answer="Texte [S1].")
    assert run(repair("sys", "p", w, VerifyReport(), p)).reason == "verification ok"
    b = Budget(5, reserve=0)
    t = Trace()
    r = run(repair("sys", "p", w, bad_report(), p, budget=b, trace=t))
    assert not r.changed and "not enough time" in r.reason and t.steps[0]["status"] == "skipped"
    assert seen == []


def test_repair_is_kept_only_when_better(monkeypatch):
    p, w = pool_ab(), Written(answer="La demande va au ministère [S2]. Voir [S9].")
    script(monkeypatch, lambda s, u: "La demande va à l'agence [S2-R] (l'article [S2] est abrogé).")
    r = run(repair("sys", "p", w, bad_report(), p))
    assert r.changed and r.report.ok and "[S2-R]" in r.written.answer
    script(monkeypatch, lambda s, u: "Pire [S9] [S8] au ministère [S2].")
    r2 = run(repair("sys", "p2", w, bad_report(), p))
    assert not r2.changed and r2.written is w


def test_repair_never_keeps_an_empty_or_refused_rewrite(monkeypatch):
    p, w = pool_ab(), Written(answer="Voir [S9].")
    script(monkeypatch, lambda s, u: "[REFUSED] non")
    assert not run(repair("sys", "p", w, bad_report(), p)).changed


# ---------------------------------------------------------------- finalize
def test_answer_entry_and_short_cite():
    p = pool_ab()
    ctx = p.builder
    assert short_cite(ctx, "fr-T1") == "Décret exécutif n° 90-001"
    assert short_cite(ctx, "fr-T3") == "Arrêté du 2020-05-05"
    chk = citations.check("x [S1] y [S2-R]", p.sources)
    e = answer_entry(ctx, "md", False, p.sources, chk)
    assert e["citations"] == [{"text": "Décret exécutif n° 90-001", "article": "Art. 5"},
                              {"text": "Décret exécutif n° 95-007", "article": "Art. 2"}]
    assert e["passages"] == ["fr-T1-a5", "fr-T7-a2"]
    assert answer_entry(ctx, "md", True, p.sources, chk)["citations"] == []


def test_pipeline_answer_entry_is_the_shared_one():
    from agentic.pipeline import Pipeline
    p = pool_ab()
    pl = object.__new__(Pipeline)                 # no model loading: only the context is needed
    pl.context = p.builder
    chk = citations.check("x [S1]", p.sources)
    assert pl.answer_entry("md", False, p.sources, chk) == answer_entry(p.builder, "md", False, p.sources, chk)
    assert pl.short_cite("fr-T2") == "Décret exécutif n° 90-002"


def _state(r):
    st = WorkflowState("question", "Quel est le délai ?", lang="fr", task_id="q01")
    st.pool = r.new_pool("fr")
    st.trace = Trace(st.steps)
    return st


def test_finalize_builds_the_entry_and_the_output():
    r = rt()
    st = _state(r)
    run(research(["délai"], st.pool, r))
    res = run(finalize(st, r, Written(answer="Le délai est de quarante-cinq jours [S1].")))
    assert isinstance(st.output, TaskOutput) and st.output.id == "q01" and not st.output.refused
    assert res["entry"]["citations"][0] == {"text": "Décret exécutif n° 90-001", "article": "Art. 5"}
    assert "[S1](https://example.invalid" in res["final_markdown"] and "| ✔ S1 |" in res["final_markdown"]
    assert set(st.output.to_dict()) == {"id", "answer", "refused", "citations", "passages"}
    assert st.steps[-1]["step"] == "finalize" and st.steps[-1]["cited"] == ["S1"]


def test_finalize_falls_back_to_the_sources_when_there_is_no_answer():
    r = rt()
    st = _state(r)
    run(research(["délai"], st.pool, r))
    res = run(finalize(st, r, Written(error="ProviderError: down")))
    assert res["llm"]["fallback"] and "Textes les plus proches" in res["answer"] and not res["refused"]


def test_finalize_refusal_without_sources_does_not_load_the_retriever(tmp_path):
    from rag.settings import Settings
    r = R.Runtime(settings=Settings(db_path=tmp_path / "x", chroma_path=tmp_path / "y"))
    st = WorkflowState("question", "couscous ?", lang="fr", task_id="q04")
    res = run(finalize(st, r, Written(answer="Hors champ.", refused=True)))
    assert res["refused"] and st.output.citations == [] and not r.loaded
