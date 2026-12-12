"""Check workflow: document + instruction -> clause-by-clause compliance report. Owner: Member 3.

    read (tool read_document) -> guard -> split clauses (code) -> plan legal questions -> research
      -> analyze clauses ("analyze", strong model, structured: CheckReport of Findings)
      -> validate findings (code)
      -> revise (check/revise.py): combine every correction and proposition into one document (code), refine its
         structure once ("revise", strong model), validate it (code)
      -> render the report (findings + the corrected version) -> verify -> finalize
      -> create_docx of the corrected version (backend tool: the file is written by code, not by the model)

Baseline composition, to be improved by the Check owner (e.g. one "analyze" call per clause in parallel,
requirement extraction per clause, a second research round for "to_verify" findings). Rules kept here:
- the original document is only read, never modified: the corrected version is a NEW text and a NEW .docx;
- a finding labelled non_compliant / missing without a valid source tag becomes to_verify;
- clause_text must be the document's own words: a paraphrase is replaced by the clause text itself;
- without the model (use_llm=False), the answer is the closest sources, quoted (as before).
"""
from __future__ import annotations

from pathlib import Path

from rag.retriever import detect_lang

from ..runtime import Runtime
from ..schemas import Finding
from ..shared import finalize, guard, make_plan, refuse, research, verify, write_structured
from ..shared.writer import Written
from ..state import WorkflowState
from ..tools import ToolCall, ToolContext, execute
from ..verify.citations import normalize_text
from .clauses import split_clauses
from .prompts import SYSTEM_CHECK_JSON, check_prompt
from .revise import Revision, embed, revise_document
from .schemas import CheckReport, Clause

VERIFY_MIN_S = 8.0
LABELS = {"ar": {"compliant": "مطابق", "non_compliant": "غير مطابق", "missing": "ناقص", "to_verify": "يتطلب التحقق"},
          "fr": {"compliant": "conforme", "non_compliant": "non conforme", "missing": "manquant",
                 "to_verify": "à vérifier"}}
HEAD = {"ar": {"summary": "## ملخص الوثيقة", "findings": "## الملاحظات", "reco": "## التوصيات", "warn": "## تنبيه",
               "assess": "التقييم", "suggest": "المقترح", "missing_clause": "(بند غير موجود في الوثيقة)",
               "none": "لا توجد ملاحظات يمكن إثباتها من المصادر المسترجعة.",
               "disclaimer": "هذه الملاحظات مستخلصة من نصوص الجريدة الرسمية ولا تشكل استشارة قانونية."},
        "fr": {"summary": "## Résumé du document", "findings": "## Constats", "reco": "## Recommandations",
               "warn": "## Avertissement", "assess": "Évaluation", "suggest": "Proposition",
               "missing_clause": "(clause absente du document)",
               "none": "Aucun constat ne peut être établi à partir des sources trouvées.",
               "disclaimer": "Ces constats sont tirés du Journal officiel et ne constituent pas une consultation juridique."}}


async def read_material(state: WorkflowState, rt: Runtime) -> str:
    """The document's text through the read_document tool, reading only inside the task's folder."""
    path = Path(state.material_name or "")
    ctx = ToolContext(out_dir=rt.cfg.out_dir, read_roots=(path.parent,))
    res = await execute(ToolCall(tool="read_document", arguments={"path": path.name}), ctx,
                        allowed=["read_document"], budget=state.budget, trace=state.trace)
    if not res.ok:
        raise ValueError(f"cannot read the document: {res.error}")
    return res.output["text"]


def validate_findings(findings: list[Finding], clauses: list[Clause], pool, document: str) -> tuple[list[Finding], list[str]]:
    """Code checks on the model's findings. Returns (findings, notes on what was corrected)."""
    by_id = {c.id: c for c in clauses}
    doc = normalize_text(document)
    out, notes = [], []
    for f in findings:
        upd: dict = {}
        tags = [t for t in f.tags if t in pool]
        if tags != f.tags:
            upd["tags"] = tags
            notes.append(f"{f.clause_id or 'missing'}: dropped unknown tags {sorted(set(f.tags) - set(tags))}")
        if f.label in ("non_compliant", "missing") and not tags:
            upd["label"] = "to_verify"
            notes.append(f"{f.clause_id or 'missing'}: {f.label} without a valid source -> to_verify")
        if f.clause_id and f.clause_id not in by_id:
            upd["clause_id"] = ""
            notes.append(f"{f.clause_id}: unknown clause id")
        cid = upd.get("clause_id", f.clause_id)
        if f.clause_text and normalize_text(f.clause_text) not in doc:
            upd["clause_text"] = by_id[cid].text[:300] if cid in by_id else ""
            notes.append(f"{cid or 'missing'}: clause_text was not verbatim -> replaced by the clause")
        if not f.clause_text and cid in by_id:
            upd["clause_text"] = by_id[cid].text[:300]
        out.append(f.model_copy(update=upd) if upd else f)
    return out, notes


def render_report(summary: str, findings: list[Finding], recommendations: list[str], lang: str,
                  revised: str = "") -> str:
    """`revised`: the corrected version's section (check/revise.py embed), placed before the warning."""
    h, lab = HEAD[lang], LABELS[lang]
    lines = [h["summary"], summary.strip() or "-", "", h["findings"]]
    if not findings:
        lines.append(h["none"])
    for i, f in enumerate(findings, 1):
        tags = " ".join(f"[{t}]" for t in f.tags)
        what = f"«{f.clause_text.strip()}»" if f.clause_text.strip() else h["missing_clause"]
        cid = f"**[{f.clause_id}]** " if f.clause_id else ""
        lines.append(f"{i}. {cid}{what} — {f.requirement.strip()} {tags} — {h['assess']}: **{lab[f.label]}**.")
        if f.explanation.strip():
            lines.append(f"   {f.explanation.strip()}")
        if f.suggestion.strip():
            lines.append(f"   {h['suggest']}: {f.suggestion.strip()}")
    if recommendations:
        lines += ["", h["reco"]] + [f"- {r.strip()}" for r in recommendations if r.strip()]
    if revised:
        lines += ["", revised]
    lines += ["", h["warn"], h["disclaimer"]]
    return "\n".join(lines)


async def run(state: WorkflowState, rt: Runtime, *, use_llm: bool = True) -> dict:
    """The workflow (_run), plus result["view"]: the check as the web interface expects it (check/view.py)."""
    from . import view
    result = await _run(state, rt, use_llm=use_llm)
    a = state.artifacts
    result["view"] = view.build(
        state.pool, state.lang or result.get("lang") or "fr", bool(result.get("refused")),
        a.get("clauses") or [], a.get("findings") or [], summary=a.get("summary", ""),
        recommendations=a.get("recommendations"), revision=a.get("revision"), files=a.get("files"),
        fallback="findings" not in a, message=result.get("answer", "") if result.get("refused") else "")
    return result


async def _run(state: WorkflowState, rt: Runtime, *, use_llm: bool = True) -> dict:
    b, t, cfg = state.budget, state.trace, rt.cfg
    state.material = await read_material(state, rt)
    text, instruction = state.material, state.request

    if use_llm:
        d = await guard(instruction, material=text, budget=b, trace=t)
        state.lang = state.lang or d.language
        if not d.allowed and d.category in ("out_of_scope", "unlawful"):
            return await refuse(state, rt, d)
    state.lang = state.lang if state.lang in ("ar", "fr") else detect_lang(instruction or text[:2000])

    clauses, truncated = split_clauses(text)
    state.artifacts["clauses"] = [c.model_dump() for c in clauses]
    t.event("split_clauses", clauses=len(clauses), truncated=truncated)

    state.plan = await make_plan("document", instruction, text, state.lang, max_queries=cfg.max_queries,
                                 budget=b, trace=t, use_llm=use_llm)
    state.pool = rt.new_pool(state.lang)
    await research(state.plan.queries, state.pool, rt, per_query=cfg.per_query, max_new=cfg.task_sources,
                   budget=b, trace=t)
    if not use_llm or not state.sources:
        return await finalize(state, rt, Written())

    prompt = check_prompt(instruction, clauses, state.sources, state.lang, truncated)
    state.artifacts["prompt"] = prompt
    report = await write_structured("analyze", SYSTEM_CHECK_JSON, prompt, CheckReport, budget=b, trace=t)
    if report is None:
        return await finalize(state, rt, Written(error="analysis failed"))

    findings, notes = validate_findings(report.findings, clauses, state.pool, text)
    state.artifacts["findings"] = [f.model_dump() for f in findings]
    state.artifacts["summary"], state.artifacts["recommendations"] = report.summary, report.recommendations
    t.event("validate_findings", findings=len(findings), corrections=notes)

    revision = await revise_document(clauses, findings, state.pool, text, instruction, state.lang,
                                     use_llm=use_llm, budget=b, trace=t)
    if revision is not None:
        state.artifacts["revision"] = {"refined": revision.refined, "title": revision.title,
                                       "applied": revision.applied, "changes": revision.changes,
                                       "notes": revision.notes, "markdown": revision.markdown}
    md = render_report(report.summary, findings, report.recommendations, state.lang,
                       revised=embed(revision, state.lang) if revision is not None else "")
    state.verification = await verify(md, state.pool, material=text, semantic=b.can_afford(VERIFY_MIN_S),
                                      budget=b, trace=t)
    result = await finalize(state, rt, Written(answer=md))
    if revision is not None and not result["refused"]:
        await save_revision(state, rt, revision)
        result["artifacts"] = state.artifacts
    return result


async def save_revision(state: WorkflowState, rt: Runtime, revision: Revision) -> None:
    """The corrected version as a NEW .docx in outputs/documents/ (the original file is never touched).
    A failure is recorded and never loses the report."""
    res = await execute(ToolCall(tool="create_docx", arguments={
        "title": revision.title, "markdown": revision.markdown, "lang": state.lang,
        "filename": f"corrected-{state.task_id or 'document'}"}),
        ToolContext(out_dir=rt.cfg.out_dir), allowed=["create_docx"], budget=None, trace=state.trace)
    if res.ok:
        state.artifacts.setdefault("files", []).append(res.output)
    else:
        state.add_error("create_docx", res.error or "failed")
