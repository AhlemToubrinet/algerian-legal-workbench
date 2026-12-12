"""Draft tool route: DocumentPlan -> markdown. Deterministic; no model.

The layout follows SYSTEM_DRAFT (agentic/draft/prompts.py) so both routes give the same kind of answer:

    ## Projet                                  ## المسودة
    ## Fondement juridique                     ## السند القانوني المعتمد
    ## Points à compléter ou à vérifier        ## نقاط يجب استكمالها أو التحقق منها
    ## Avertissement                           ## تنبيه

- clause text comes from the library template only; parameters fill {param}; a missing parameter renders as
  [À COMPLÉTER : field] / [يُستكمل: field]; {cite} becomes the clause's pool tags «[S1] [S3]»;
- «Fondement juridique» is built here from the cited tags and the pool (SourcePool.applicable), never by a model;
  a repealed article with a replacement is listed under its «Sx-R» tag;
- clauses listed in `unverified` (verify found them unsupported) get [À VÉRIFIER] / [يُتحقق منه] appended;
- the tags stay as «[Sx]»: shared.finalize turns them into gazette page links, citations and passages;
- the rendered text never uses «guillemets» of its own: the verifier reads «…» as a verbatim quote of a source.
"""
from __future__ import annotations

import re
from typing import Iterable, Mapping

from . import tool_config as C
from .plan_tools import PARAM_RX, load_library
from .schemas_tool import ClausePlan, DocumentPlan

HEADINGS = {
    "fr": {"draft": "## Projet", "basis": "## Fondement juridique",
           "todo": "## Points à compléter ou à vérifier", "warning": "## Avertissement"},
    "ar": {"draft": "## المسودة", "basis": "## السند القانوني المعتمد",
           "todo": "## نقاط يجب استكمالها أو التحقق منها", "warning": "## تنبيه"},
}
WARNING = {
    "fr": ("Ce projet a été composé automatiquement à partir de modèles de clauses et des textes du Journal officiel "
           "cités ci-dessus (2020-2026). Il ne constitue pas un avis juridique et doit être relu par un juriste avant "
           "tout usage."),
    "ar": ("أُعدّت هذه المسودة آليا انطلاقا من نماذج بنود ومن نصوص الجريدة الرسمية المذكورة أعلاه (2020-2026). "
           "وهي لا تشكّل رأيا قانونيا، ويجب أن يراجعها مختص قبل أي استعمال."),
}
LABELS = {
    "fr": {"missing": "{mark} — {reason}", "assumption": "Hypothèse : {text}", "note": "{text}",
           "gap": "{title} : aucun article du Journal officiel 2020-2026 ne fonde cette clause ; à vérifier.",
           "unverified": "Clause {title} : non confirmée par la source citée ; à vérifier.",
           "no_basis": "Aucune source citée.", "repealed": " (abrogé ; texte en vigueur : {cite})",
           "preamble_title": "Visas", "definitions": "Définitions"},
    "ar": {"missing": "{mark} — {reason}", "assumption": "افتراض: {text}", "note": "{text}",
           "gap": "{title}: لا توجد مادة من الجريدة الرسمية 2020-2026 تستند إليها هذه الفقرة؛ يجب التحقق منها.",
           "unverified": "الفقرة {title}: لم يؤكدها المصدر المذكور؛ يجب التحقق منها.",
           "no_basis": "لا يوجد مصدر مذكور.", "repealed": " (ملغاة؛ النص الساري: {cite})",
           "preamble_title": "التأشيرات", "definitions": "التعريفات"},
}
_SPACES = re.compile(r"[ \t]+")


def _tags(tags: Iterable[str]) -> str:
    return " ".join(f"[{t}]" for t in tags)


def clause_text(clause: ClausePlan, plan: DocumentPlan, library: Mapping | None = None) -> str:
    """One clause as text: template + parameters + tags (no [À VÉRIFIER] mark)."""
    lang = plan.language
    if clause.template_id == C.OBLIGATION:
        p = clause.param("text")
        body = (p.value if p and p.value else "").strip()
        return f"{body} {_tags(clause.source_passage_ids)}".strip()
    lib = library if library is not None else load_library()
    entry = lib[(clause.template_id, lang)]

    def fill(m: re.Match) -> str:
        name = m.group(1)
        if name == "cite":
            return _tags(clause.source_passage_ids)
        p = clause.param(name)
        if p is None or p.missing or p.value is None:
            return C.MISSING_MARK[lang].format(field=name)
        return str(p.value).strip()

    text = PARAM_RX.sub(fill, entry["text"])
    if clause.source_passage_ids and "{cite}" not in entry["text"]:
        text = f"{text} {_tags(clause.source_passage_ids)}"
    # «… {cite}.» with no tags would leave «… .»: tidy the spaces, keep the line breaks
    lines = [_SPACES.sub(" ", ln).replace(" .", ".").replace(" ،", "،").strip() for ln in text.split("\n")]
    return "\n".join(lines).strip()


def clause_texts(plan: DocumentPlan, library: Mapping | None = None) -> dict[str, str]:
    """{clause_id: rendered text}, used to match verify's per-sentence verdicts to clauses."""
    return {c.id: clause_text(c, plan, library) for c in plan.clauses()}


def cited_tags(plan: DocumentPlan) -> list[str]:
    """Every tag the plan cites, in order of first use."""
    out: list[str] = []
    for tag in plan.preamble_sources + [t for c in plan.clauses() for t in c.source_passage_ids]:
        if tag not in out:
            out.append(tag)
    return out


def basis_lines(plan: DocumentPlan, pool) -> list[str]:
    """«Fondement juridique»: one numbered line per cited tag, from the pool (never from a model)."""
    lab, out = LABELS[plan.language], []
    for tag in cited_tags(plan):
        a = pool.applicable(tag) if pool is not None else None
        if a is None:
            continue
        line = f"{len(out) + 1}. {a.citation} [{tag}]"
        if a.historical and a.tag != tag:
            line += lab["repealed"].format(cite=f"[{a.tag}]")
        out.append(line)
    return out


def todo_lines(plan: DocumentPlan, library: Mapping | None = None,
               unverified: Iterable[str] = ()) -> list[str]:
    """«Points à compléter ou à vérifier»: missing fields, template notes, grounding gaps, unverified clauses,
    assumptions. Each line once."""
    lang, lab = plan.language, LABELS[plan.language]
    lib = library if library is not None else load_library()
    out: list[str] = []

    def add(line: str) -> None:
        if line not in out:
            out.append(line)

    for m in plan.missing_fields:
        add(lab["missing"].format(mark=C.MISSING_MARK[lang].format(field=m.field), reason=m.reason))
    used = {c.template_id for c in plan.clauses()}
    for tid in used:
        note = (lib.get((tid, lang)) or {}).get("note")
        if note:
            add(lab["note"].format(text=note))
    for g in plan.grounding_gaps:
        title = (lib.get((g["template_id"], lang)) or {}).get("title", g["template_id"])
        add(lab["gap"].format(title=title))
    titles = {c.id: (lib.get((c.template_id, lang)) or {}).get("title", c.template_id) for c in plan.clauses()}
    for cid in unverified:
        if cid in titles:
            add(lab["unverified"].format(title=titles[cid]))
    for a in plan.assumptions:
        if a.strip():
            add(lab["assumption"].format(text=a.strip()))
    return out


def render(plan: DocumentPlan, pool, lang: str | None = None, *, library: Mapping | None = None,
           unverified: Iterable[str] = ()) -> str:
    """The whole answer as markdown. `unverified`: clause ids to mark [À VÉRIFIER]."""
    lang = lang or plan.language
    h, lab, mark = HEADINGS[lang], LABELS[lang], C.UNVERIFIED_MARK[lang]
    unverified = set(unverified)
    parts = [h["draft"], ""]
    if plan.title:
        parts += [f"**{plan.title}**", ""]
    if plan.preamble:
        parts += [f"### {lab['preamble_title']}", f"{plan.preamble} {_tags(plan.preamble_sources)}".strip(), ""]
    if plan.definitions:
        parts += [f"### {lab['definitions']}"] + [f"- **{k}** : {v}" for k, v in plan.definitions.items()] + [""]
    for s in sorted(plan.sections, key=lambda s: s.position):
        parts += [f"### {s.title}", ""]
        for c in s.clauses:
            text = clause_text(c, plan, library)
            parts += [f"{text} {mark}" if c.id in unverified else text, ""]
    basis = basis_lines(plan, pool)
    parts += [h["basis"], ""] + (basis or [lab["no_basis"]]) + [""]
    todo = todo_lines(plan, library, unverified)
    if todo:
        parts += [h["todo"], ""] + [f"- {t}" for t in todo] + [""]
    parts += [h["warning"], "", WARNING[lang]]
    plan.rendered = "\n".join(parts).strip() + "\n"
    return plan.rendered
