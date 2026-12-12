"""Feature workflows end to end, offline: Ask, Check, Draft through graph and Pipeline.

The model is either the gateway's mock mode or a scripted fake (by system prompt); retrieval is a fake
ContextBuilder on FICTIONAL sources. These tests check wiring, contracts and controls (refusal, fallback,
validation, files, answers.json shape), NOT legal quality, which needs the real index and a real model.
"""
import asyncio
import json
from pathlib import Path

import pytest

from agentic import graph
from agentic.ask.prompts import ASK_PLAN_PROMPT, ASK_REPAIR_PROMPT, CORRECT_PROMPT, GRADE_PROMPT, SYSTEM_ASK
from agentic.check.clauses import split_clauses
from agentic.check.prompts import SYSTEM_CHECK_JSON, SYSTEM_REVISE
from agentic.draft.prompts import OUTLINE_PROMPT, SYSTEM_DRAFT
from agentic.pipeline import Pipeline
from agentic.prompts import GUARD_PROMPT, PLAN_PROMPT, VERIFY_PROMPT
from agentic.runtime import Runtime
from agentic.state import TaskOutput
from fixtures.legal_sources import RetrievingBuilder
from gateway import ProviderError, config, llm
from rag.settings import Settings

ENTRY_KEYS = {"answer", "refused", "citations", "passages"}
DOC = ("عقد امتياز (نص تجريبي)\n"
       "المادة 1 : يلتزم صاحب الامتياز بإيداع الملف لدى الوزارة الوهمية.\n"
       "المادة 2 : مدة الامتياز تسع وتسعون سنة.\n"
       "المادة 3 : يدفع المستفيد إتاوة رمزية.\n")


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


@pytest.fixture
def doc(tmp_path):
    d = tmp_path / "tasks" / "files"
    d.mkdir(parents=True)
    (d / "d01.txt").write_text(DOC, encoding="utf-8")
    return tmp_path / "tasks"


# an IRAC answer on fictional source A (S1): its amended wording is «Le délai de dépôt est de quarante-cinq jours.»
ASK_OK = json.dumps({
    "issue": "Quel est le délai de dépôt ?",
    "rules": [{"text": "Le délai de dépôt a été porté à quarante-cinq jours", "tags": ["S1"],
               "quote": "Le délai de dépôt est de quarante-cinq jours"}],
    "application": [],
    "conclusion": {"text": "Le délai de dépôt est de quarante-cinq jours.", "tags": ["S1"]}}, ensure_ascii=False)


def scripted(monkeypatch, answers=None):
    """A fake provider answering by system prompt. Returns the list of steps it saw.
    A list in `answers` gives one reply per call, in order (e.g. "grade": [incorrect, correct])."""
    answers = {k: (list(v) if isinstance(v, list) else v) for k, v in (answers or {}).items()}
    seen = []

    def pick(step, default):
        v = answers.get(step, default)
        return (v.pop(0) if len(v) > 1 else v[0]) if isinstance(v, list) else v

    def reply(system, user):
        if system == ASK_PLAN_PROMPT:
            seen.append("plan")
            return pick("ask_plan", '{"issues": ["le délai de dépôt"], "queries": [], "refs": []}')
        if system == GRADE_PROMPT:
            seen.append("grade")
            return pick("grade", '{"verdict": "correct", "relevant": ["S1"]}')
        if system == CORRECT_PROMPT:
            seen.append("correct")
            return pick("correct", '{"queries": ["requête reformulée"]}')
        if system == ASK_REPAIR_PROMPT:
            seen.append("repair")
            return pick("repair", '{"fixes": []}')
        if system == SYSTEM_ASK:
            seen.append("answer")
            return pick("answer", ASK_OK)
        if system == GUARD_PROMPT:
            seen.append("guard")
            if "couscous" in user:
                return '{"allowed": false, "category": "out_of_scope", "language": "fr", "reason": "cuisine"}'
            return '{"allowed": true, "category": "in_scope"}'
        if system == PLAN_PROMPT:
            seen.append("plan")
            return '{"queries": ["délai", "demande"], "summary": "test"}'
        if system == VERIFY_PROMPT:
            seen.append("verify")
            return answers.get("verify", '{"verdicts": [{"claim": "1", "verdict": "supported"}]}')
        if system == OUTLINE_PROMPT:
            seen.append("outline")
            return '{"title": "Demande d\'octroi", "sections": [{"id": "s1", "title": "Objet", "content": "x"}]}'
        if system == SYSTEM_CHECK_JSON:
            seen.append("analyze")
            return answers.get("analyze", "{}")
        if system == SYSTEM_REVISE:
            seen.append("revise")
            return answers.get("revise", "{}")
        if system == SYSTEM_DRAFT:
            step = "repair" if "ISSUES TO FIX" in user else "draft"
            seen.append(step)
            return answers.get(step, f"Texte {step} [S1].")
        raise AssertionError(f"unexpected prompt: {system[:60]}")

    async def _chat(profile, messages):
        return reply(messages[0]["content"], messages[-1]["content"]), "", {"model": "fake", "finish_reason": "stop"}

    monkeypatch.setattr(llm, "_chat", _chat)
    return seen


def flow(result):
    return [s["step"] for s in result["steps"]]


def run(c):
    return asyncio.run(c)


# ---------------------------------------------------------------- Ask
def ask_flow(result):
    """The Ask steps that ran (skipped ones and events left out), in order."""
    return [s["step"] for s in result["steps"] if s.get("status") not in ("skipped", "event")]


def test_ask_full_flow(monkeypatch, rt):
    seen = scripted(monkeypatch)
    r = run(graph.run_workflow({"id": "q1", "question": "Quel est le délai de dépôt ?"}, rt=rt))
    assert seen == ["guard", "plan", "grade", "answer", "verify"]          # 5 model calls, no correction, no repair
    steps = ask_flow(r)
    for a, b in [("guard", "retrieve"), ("retrieve", "grade"), ("grade", "answer"), ("answer", "verify"),
                 ("verify", "validate"), ("validate", "finalize")]:
        assert steps.index(a) < steps.index(b), (a, b, steps)
    assert next(s for s in r["steps"] if s["step"] == "repair")["status"] == "skipped"   # every claim valid
    assert not r["refused"] and r["lang"] == "fr" and r["verification"]["issues"] == []
    assert r["entry"]["citations"] == [{"text": "Décret exécutif n° 90-001", "article": "Art. 5"}]
    assert r["entry"]["passages"] == ["fr-T1-a5"] and "[S1](https://" in r["entry"]["answer"]
    for h in ("## Réponse", "## Question juridique", "## Règles applicables", "## État actuel des textes",
              "## Avertissement"):
        assert h in r["answer"], h
    assert "modifié par Décret fictif n° 90-009" in r["answer"]            # the status comes from the database
    assert r["artifacts"]["calls"]["used"] == 5 <= r["artifacts"]["calls"]["limit"] == 8
    assert set(r["entry"]) == ENTRY_KEYS


def test_ask_searches_the_plan_queries_and_named_references(monkeypatch, rt):
    scripted(monkeypatch, {"ask_plan": '{"queries": ["délai de dépôt du dossier"], "refs": ["article 5 du décret 90-001"]}'})
    run(graph.run_workflow({"id": "q2", "question": "Quel est le délai ?"}, rt=rt))
    assert rt.context.queries == ["Quel est le délai ?", "délai de dépôt du dossier", "article 5 du décret 90-001"]


def test_ask_repairs_claims_one_by_one(monkeypatch, rt):
    answer = json.dumps({"issue": "À qui adresser la demande ?",
                         "rules": [{"text": "Le texte fictif prévoit une copie", "tags": ["S9"]}],
                         "conclusion": {"text": "La demande va au ministère.", "tags": ["S2"]}})
    fixes = json.dumps({"fixes": [
        {"claim": "1", "action": "rewrite", "text": "La demande est adressée à l'agence fictive ; l'article 7 est abrogé.",
         "tags": ["S2-R"]},
        {"claim": "2", "action": "drop"}]})
    seen = scripted(monkeypatch, {"answer": answer, "repair": fixes})
    r = run(graph.run_workflow({"id": "q3", "question": "À qui adresser la demande ?"}, rt=rt))
    assert seen.count("repair") == 1 and not r["refused"]
    assert "[S2-R]" in r["answer"] and "[S9]" not in r["answer"] and "ministère" not in r["answer"]
    assert r["artifacts"]["claims"]["repair"] == {"1": "rewritten", "2": "dropped"}
    assert {"text": "Décret exécutif n° 95-007", "article": "Art. 2"} in r["entry"]["citations"]


def test_ask_drops_an_unsupported_claim_the_repair_does_not_fix(monkeypatch, rt):
    answer = json.dumps({"rules": [{"text": "Le délai de dépôt est de quarante-cinq jours", "tags": ["S1"]},
                                   {"text": "Le dépôt se fait en ligne", "tags": ["S1"]}],
                         "conclusion": {"text": "Le délai est de quarante-cinq jours.", "tags": ["S1"]}})
    verify = json.dumps({"verdicts": [{"claim": "1", "verdict": "supported"}, {"claim": "2", "verdict": "supported"},
                                      {"claim": "3", "verdict": "unsupported", "reason": "rien sur le dépôt en ligne"}]})
    scripted(monkeypatch, {"answer": answer, "verify": verify})
    r = run(graph.run_workflow({"id": "q4", "question": "Quel est le délai ?"}, rt=rt))
    assert not r["refused"] and "en ligne" not in r["answer"] and "quarante-cinq" in r["answer"]
    assert r["artifacts"]["claims"]["repair"] == {"3": "dropped (not repaired)"}


def test_ask_refuses_when_every_claim_is_dropped(monkeypatch, rt):
    answer = json.dumps({"conclusion": {"text": "Une règle inventée.", "tags": ["S9"]}})
    scripted(monkeypatch, {"answer": answer, "repair": '{"fixes": [{"claim": "1", "action": "drop"}]}'})
    r = run(graph.run_workflow({"id": "q5", "question": "Quel est le délai ?"}, rt=rt))
    assert r["refused"] and "pas de source, pas de réponse" in r["answer"]
    assert r["entry"]["citations"] == [] and r["entry"]["passages"] == []


def test_ask_corrects_once_then_answers(monkeypatch, rt):
    rt.context.results = {"requête reformulée": ("D",)}                    # the new query finds a new article
    seen = scripted(monkeypatch, {"grade": ['{"verdict": "incorrect", "missing": ["le délai"]}',
                                            '{"verdict": "correct", "relevant": ["S1"]}']})
    r = run(graph.run_workflow({"id": "q6", "question": "Quel est le délai ?"}, rt=rt))
    assert seen == ["guard", "plan", "grade", "correct", "grade", "answer", "verify"]
    assert rt.context.queries[-1] == "requête reformulée" and not r["refused"]


def test_ask_refuses_when_the_evidence_stays_incorrect(monkeypatch, rt):
    """T09 + T18: no source answers -> one correction round only, then «pas de source, pas de réponse»."""
    rt.context.results = {"requête reformulée": ("D",)}
    seen = scripted(monkeypatch, {"grade": '{"verdict": "incorrect", "missing": ["tout"]}'})
    r = run(graph.run_workflow({"id": "q7", "question": "Quel est le délai ?"}, rt=rt))
    assert seen == ["guard", "plan", "grade", "correct", "grade"]          # never a second correction, no answer
    assert r["refused"] and "Aucun texte du Journal officiel" in r["answer"]
    assert r["entry"]["citations"] == [] and r["artifacts"]["calls"]["used"] <= 8


def test_ask_does_not_grade_the_same_evidence_twice(monkeypatch, rt):
    seen = scripted(monkeypatch, {"grade": '{"verdict": "incorrect"}'})   # the new query finds nothing new
    r = run(graph.run_workflow({"id": "q7b", "question": "Quel est le délai ?"}, rt=rt))
    assert seen == ["guard", "plan", "grade", "correct"] and r["refused"]
    assert any(s["step"] == "grade_again" and s["status"] == "skipped" for s in r["steps"])


def test_ask_call_budget_holds(monkeypatch, rt):
    """T18: with a budget of 3 calls the answer still gets one; optional steps are skipped and recorded."""
    monkeypatch.setenv("ASK_MAX_CALLS", "3")
    seen = scripted(monkeypatch)
    r = run(graph.run_workflow({"id": "q8", "question": "Quel est le délai ?"}, rt=rt))
    assert len(seen) <= 3 and "answer" in seen and r["artifacts"]["calls"]["used"] <= 3
    assert any(s["step"] == "plan" and s["status"] == "skipped" for s in r["steps"])
    assert not r["refused"] and "[S1]" in r["answer"]


def test_ask_out_of_scope_is_refused_before_retrieval(monkeypatch, rt):
    scripted(monkeypatch)
    r = run(graph.run_workflow({"id": "q4", "question": "Quelle est la recette du couscous royal ?"}, rt=rt))
    assert r["refused"] and r["entry"]["citations"] == [] and r["entry"]["passages"] == []
    assert "retrieve" not in flow(r) and rt.context.queries == []
    assert "droit algérien" in r["answer"]


def test_ask_without_llm_answers_from_the_sources(monkeypatch, rt):
    monkeypatch.setattr(llm, "_chat", lambda *a: (_ for _ in ()).throw(AssertionError("no model call")))
    r = run(graph.run_workflow({"id": "q5", "question": "délai ?"}, rt=rt, use_llm=False))
    assert r["llm"]["fallback"] and "Textes les plus proches" in r["answer"] and not r["refused"]


def test_ask_survives_a_dead_model(monkeypatch, rt):
    async def _chat(p, m):
        raise ProviderError("down")

    monkeypatch.setattr(llm, "_chat", _chat)
    r = run(graph.run_workflow({"id": "q6", "question": "délai ?"}, rt=rt))
    assert r["llm"]["fallback"] and r["entry"]["citations"] and "guard" in flow(r)


def test_out_of_time_still_answers_from_the_sources(monkeypatch, rt):
    """No time for the model: the sources found are still used (fallback answer), not a refusal."""
    monkeypatch.setenv("AGENT_TIME_BUDGET", "0.001")
    scripted(monkeypatch)
    r = run(graph.run_workflow({"id": "q7", "question": "délai ?"}, rt=rt))
    assert set(r["entry"]) == ENTRY_KEYS and not r["refused"]
    assert r["llm"]["fallback"] and r["entry"]["citations"]
    assert r["budget"]["remaining_s"] == 0


def test_slow_retrieval_on_a_cpu_still_gives_a_grounded_answer(monkeypatch, tmp_path):
    """Real-index lesson (CPU laptop): a search slower than the whole budget was cut, the answer refused, and
    finalize then waited ~16 min for the abandoned search. Now the search is kept and nothing waits."""
    import time

    class SlowSearch(RetrievingBuilder):
        def retrieve(self, question, n=None, lang=None):
            time.sleep(0.4)
            return super().retrieve(question, n, lang)

    monkeypatch.setenv("AGENT_TIME_BUDGET", "0.2")
    scripted(monkeypatch)
    rt = Runtime(settings=Settings(out_dir=tmp_path / "out"), context=SlowSearch())
    t0 = time.monotonic()
    r = run(graph.run_workflow({"id": "q8", "question": "délai ?"}, rt=rt))
    assert time.monotonic() - t0 < 2.0
    assert not r["refused"] and r["entry"]["citations"]                 # sources kept, fallback answer


def test_no_sources_gives_a_clear_refusal(monkeypatch, rt):
    scripted(monkeypatch)
    rt.context.results = {"rien": ()}
    r = run(graph.run_workflow({"id": "q9", "question": "rien"}, rt=rt, use_llm=False))
    assert r["refused"] and "Aucun texte du Journal officiel" in r["answer"] and r["entry"]["citations"] == []


def test_finalize_without_sources_never_waits_for_the_rag_lock(rt):
    """Finalize alone (no retrieval in this test): with the rag lock held elsewhere, a source-less finalize must
    return at once. (Retrieval itself needs the lock, so it is not part of this test.)"""
    import threading

    from agentic.shared import finalize
    from agentic.shared.writer import Written
    from agentic.state import WorkflowState
    st = WorkflowState("question", "rien", lang="fr", task_id="q10")
    assert rt._lock.acquire(timeout=1)
    try:
        box = {}
        th = threading.Thread(target=lambda: box.setdefault("r", asyncio.run(finalize(st, rt, Written()))))
        th.start()
        th.join(timeout=2)
        assert not th.is_alive(), "finalize waited for the rag lock although there were no sources"
    finally:
        rt._lock.release()
        th.join(timeout=5)
    assert box["r"]["refused"] and box["r"]["entry"]["citations"] == []


# ---------------------------------------------------------------- Check
FINDINGS = json.dumps({"summary": "عقد امتياز تجريبي", "recommendations": ["مراجعة المدة"], "findings": [
    {"clause_id": "c2", "clause_text": "يلتزم صاحب الامتياز بإيداع الملف لدى الوزارة الوهمية", "label": "non_compliant",
     "tags": ["S2"], "requirement": "الطلب يوجه إلى الوكالة", "explanation": "الجهة تغيرت"},
    {"clause_id": "c3", "clause_text": "مدة الامتياز تسع وتسعون سنة", "label": "non_compliant", "tags": [],
     "requirement": "?", "explanation": "لا مصدر"},
    {"clause_id": "c4", "clause_text": "إتاوة كبيرة جدا", "label": "compliant", "tags": ["S1", "S9"]},
]}, ensure_ascii=False)


def test_clauses_are_split_by_code():
    clauses, truncated = split_clauses(DOC)
    assert [c.text[:8] for c in clauses] == ["عقد امتي", "المادة 1", "المادة 2", "المادة 3"] and not truncated
    paras, _ = split_clauses("Premier paragraphe.\n\nDeuxième paragraphe\nsuite.")
    assert [c.id for c in paras] == ["c1", "c2"] and "suite" in paras[1].text
    many, cut = split_clauses("\n".join(f"Article {i} : x" for i in range(30)), max_clauses=5)
    assert len(many) == 5 and cut


def test_check_clause_by_clause(monkeypatch, rt, doc):
    seen = scripted(monkeypatch, {"analyze": FINDINGS})
    r = run(graph.run_workflow({"id": "d1", "document": "files/d01.txt",
                                "instruction": "تحقق من مطابقة هذا العقد"}, doc, rt=rt))
    assert seen[:3] == ["guard", "plan", "analyze"]
    assert flow(r)[:4] == ["tool:read_document", "guard", "split_clauses", "plan"]
    f = {x["clause_id"]: x for x in r["artifacts"]["findings"]}
    assert f["c2"]["label"] == "non_compliant" and f["c2"]["tags"] == ["S2"]
    assert f["c3"]["label"] == "to_verify"                                # non_compliant without a source
    assert f["c4"]["tags"] == ["S1"] and f["c4"]["clause_text"].startswith("المادة 3")   # S9 dropped, paraphrase replaced
    assert "## الملاحظات" in r["answer"] and "غير مطابق" in r["answer"] and "يتطلب التحقق" in r["answer"]
    assert r["lang"] == "ar" and not r["refused"] and r["entry"]["citations"]
    assert "إتاوة رمزية" not in json.dumps(r["steps"], ensure_ascii=False)   # the document is never traced
    assert (doc / "files" / "d01.txt").read_text(encoding="utf-8") == DOC   # the original is untouched


# c2 (المادة 1) violates S2 and gets a correction; one clause the law requires is missing (S1); c3 has no source
FIXES = json.dumps({"summary": "عقد امتياز تجريبي", "recommendations": [], "findings": [
    {"clause_id": "c2", "clause_text": "يلتزم صاحب الامتياز بإيداع الملف لدى الوزارة الوهمية", "label": "non_compliant",
     "tags": ["S2"], "requirement": "الطلب يوجه إلى الوكالة", "suggestion": "يودع الملف لدى الوكالة"},
    {"clause_id": "", "label": "missing", "tags": ["S1"], "requirement": "أجل الإيداع",
     "suggestion": "يودع الملف في أجل خمسة وأربعين يوما"},
    {"clause_id": "c3", "clause_text": "مدة الامتياز تسع وتسعون سنة", "label": "to_verify", "tags": [],
     "explanation": "لا مصدر يحدد المدة"},
]}, ensure_ascii=False)
REVISED_OK = json.dumps({"title": "عقد امتياز", "changes": ["المادة 1 معدلة", "المادة 2 مضافة"], "markdown":
    "# عقد امتياز (نص تجريبي)\n"
    "المادة 1 : يلتزم صاحب الامتياز بإيداع الملف لدى الوكالة [S2].\n"
    "المادة 2 : يودع الملف في أجل خمسة وأربعين يوما [S1].\n"
    "المادة 3 : مدة الامتياز تسع وتسعون سنة.\n"
    "المادة 4 : يدفع المستفيد إتاوة رمزية [S9].\n"}, ensure_ascii=False)


def test_check_writes_one_corrected_version(monkeypatch, rt, doc):
    seen = scripted(monkeypatch, {"analyze": FIXES, "revise": REVISED_OK})
    r = run(graph.run_workflow({"id": "d4", "document": "files/d01.txt",
                                "instruction": "تحقق من مطابقة هذا العقد"}, doc, rt=rt))
    assert seen[:4] == ["guard", "plan", "analyze", "revise"]
    rev = r["artifacts"]["revision"]
    assert rev["refined"] and rev["applied"] == 2 and rev["changes"]
    assert any("S9" in n for n in rev["notes"])                            # unknown tag removed, not fatal
    assert "## الوثيقة المصححة المقترحة" in r["answer"] and "لدى الوكالة" in r["answer"]
    assert "[S9]" not in r["answer"] and r["answer"].index("الوثيقة المصححة") < r["answer"].index("## تنبيه")
    files = r["artifacts"]["files"]
    assert len(files) == 1 and files[0]["filename"].startswith("corrected-d4") and Path(files[0]["path"]).is_file()
    assert (doc / "files" / "d01.txt").read_text(encoding="utf-8") == DOC   # the original is untouched


def test_check_rejects_a_version_that_changes_an_uncorrected_article(monkeypatch, rt, doc):
    bad = json.dumps({"title": "x", "markdown": "المادة 1 : الإيداع لدى الوكالة [S2].\n"
                      "المادة 2 : مدة الامتياز عشر سنوات.\nالمادة 3 : يدفع المستفيد إتاوة رمزية."}, ensure_ascii=False)
    scripted(monkeypatch, {"analyze": FIXES, "revise": bad})
    r = run(graph.run_workflow({"id": "d5", "document": "files/d01.txt", "instruction": "تحقق"}, doc, rt=rt))
    rev = r["artifacts"]["revision"]
    assert not rev["refined"] and any("c3" in n for n in rev["notes"])     # c3 (99 years) was altered
    assert "تعديل مقترح" in r["answer"] and "بنود مقترح إضافتها" in r["answer"]   # the code-combined version
    assert "تسع وتسعون سنة" in r["answer"] and r["artifacts"]["files"]


def test_check_without_violations_makes_no_corrected_version(monkeypatch, rt, doc):
    seen = scripted(monkeypatch, {"analyze": json.dumps({"summary": "s", "findings": [
        {"clause_id": "c4", "clause_text": "يدفع المستفيد إتاوة رمزية", "label": "compliant", "tags": ["S1"]}]})})
    r = run(graph.run_workflow({"id": "d6", "document": "files/d01.txt", "instruction": "تحقق"}, doc, rt=rt))
    assert "revise" not in seen and "revision" not in r["artifacts"] and "files" not in r["artifacts"]
    assert any(s["step"] == "revise" and s["status"] == "skipped" for s in r["steps"])


def test_combine_puts_every_correction_in_one_document():
    from agentic.check.revise import combine, preserved
    from agentic.schemas import Finding
    clauses, _ = split_clauses(DOC)
    findings = [Finding.model_validate(f) for f in json.loads(FIXES)["findings"]]
    text, applied = combine(clauses, findings, "ar")
    assert applied == 2 and text.index("المادة 1") < text.index("تعديل مقترح") < text.index("المادة 2")
    assert "بنود مقترح إضافتها" in text and "[S1]" in text and "يتطلب التحقق" in text
    model_view, _ = combine(clauses, findings, "ar", for_model=True)
    assert "PROPOSED CORRECTION (c2)" in model_view and "CLAUSES TO ADD" in model_view
    assert preserved(clauses, findings, text) == ([], [])                   # nothing lost in the combined version


def test_check_missing_document_gives_an_error_entry(monkeypatch, rt, doc):
    scripted(monkeypatch)
    r = run(graph.run_workflow({"id": "d2", "document": "files/none.pdf", "instruction": "x"}, doc, rt=rt))
    assert r["refused"] and r["answer"].startswith("Error:") and r["entry"]["citations"] == []


def test_check_falls_back_when_the_analysis_fails(monkeypatch, rt, doc):
    scripted(monkeypatch, {"analyze": "not json at all"})
    r = run(graph.run_workflow({"id": "d3", "document": "files/d01.txt", "instruction": "vérifier"}, doc, rt=rt))
    assert r["llm"]["fallback"] and r["entry"]["citations"]


# ---------------------------------------------------------------- Draft
import pytest

@pytest.mark.skip(reason="Draft routes to tool_route now; see test_draft_end_to_end.py")
def test_draft_writes_a_grounded_draft_and_a_docx(monkeypatch, rt):
    seen = scripted(monkeypatch, {"draft": "## Projet\nObjet : demande [S2-R].\n## Fondement juridique\n1. Délai [S1]."})
    r = run(graph.run_workflow({"id": "b1", "brief": "Une PME demande un terrain.",
                                "instruction": "Rédigez une demande d'octroi."}, rt=rt))
    assert seen[:4] == ["guard", "plan", "outline", "draft"]
    assert r["artifacts"]["outline"]["title"] == "Demande d'octroi"
    files = r["artifacts"]["files"]
    assert len(files) == 1 and Path(files[0]["path"]).is_file() and files[0]["path"].endswith(".docx")
    assert Path(files[0]["path"]).resolve().is_relative_to((rt.cfg.out_dir / "documents").resolve())
    assert {"text": "Décret exécutif n° 95-007", "article": "Art. 2"} in r["entry"]["citations"]


def test_draft_without_llm_makes_no_file(monkeypatch, rt):
    r = run(graph.run_workflow({"id": "b2", "brief": "x", "instruction": "Rédigez"}, rt=rt, use_llm=False))
    assert r["llm"]["fallback"] and "files" not in r["artifacts"]


# ---------------------------------------------------------------- mock mode, Pipeline, original APIs
def test_every_feature_runs_in_mock_mode(monkeypatch, rt, doc, tmp_path):
    monkeypatch.setenv("MODEL", "mock")
    p = Pipeline(rt.cfg, runtime=rt)
    tasks = [{"id": "q01", "question": "ما هي مهام الوكالة؟"},
             {"id": "d01", "document": "files/d01.txt", "instruction": "تحقق من مطابقة هذا العقد"},
             {"id": "b01", "brief": "PME, terrain", "instruction": "Rédigez une demande."}]
    answers = []
    for t in tasks:
        entry, full = p.solve(t, base_dir=doc)
        answers.append(entry)
        assert set(entry) == {"id"} | ENTRY_KEYS and Path(full["saved_to"]).is_file()
        assert "prompt" not in json.dumps(full["steps"])
    json.dumps(answers, ensure_ascii=False)                              # answers.json is serialisable
    assert [a["id"] for a in answers] == ["q01", "d01", "b01"]


def test_pipeline_keeps_the_result_keys_run_py_uses(monkeypatch, rt):
    scripted(monkeypatch)
    p = Pipeline(rt.cfg, runtime=rt)
    r = p.ask("délai ?", save=False)
    for k in ("final_markdown", "reasoning", "entry", "steps", "timing", "refused", "citations", "check", "prompt"):
        assert k in r, k
    assert r["timing"]["total"] >= r["timing"]["retrieval_context"] >= 0
    assert r["prompt"] and "prompt" not in r["artifacts"]
    assert p.context is rt.context and p.searcher is rt.context.S          # one retriever, shared


def test_batch_tasks_get_the_batch_budget(monkeypatch, rt):
    monkeypatch.setenv("AGENT_TASK_BUDGET", "123")
    monkeypatch.setenv("MODEL", "mock")
    p = Pipeline(rt.cfg, runtime=rt)
    _, full = p.solve({"id": "q", "question": "délai ?"}, save=False)
    assert full["budget"]["total_s"] == 123
    assert p.ask("délai ?", save=False)["budget"]["total_s"] == 55       # interactive request: under 1 minute


def test_pipeline_solve_reports_a_bad_task(rt):
    p = Pipeline(rt.cfg, runtime=rt)
    entry, full = p.solve({"id": "x"})
    assert entry["refused"] and entry["answer"].startswith("Error: ValueError")


def test_original_feature_entry_points_still_work(monkeypatch, rt, doc):
    from agentic import ask, check, draft
    from agentic.runtime import set_runtime
    scripted(monkeypatch, {"analyze": FINDINGS, "draft": "D [S1]."})
    old = set_runtime(rt)
    try:
        steps = []
        out = run(ask.run("délai ?", steps, task_id="q"))
        assert isinstance(out, TaskOutput) and out.id == "q" and steps
        assert isinstance(run(check.run(doc / "files" / "d01.txt", "vérifier", task_id="d")), TaskOutput)
        assert isinstance(run(draft.run("brief", "Rédigez", task_id="b")), TaskOutput)
        assert isinstance(run(graph.run_task({"id": "t", "question": "délai ?"})), TaskOutput)
    finally:
        set_runtime(old)
