"""Draft tool route: the plan builder's prompt ("draft.plan" step; the gateway gives it the strong model). The model builds a PLAN; it never writes
clause text. Code executes the plan with plan_tools.py and renders it with render.py.

Kept apart from agentic/draft/prompts.py (the prose route's prompts, other owners).
"""
from __future__ import annotations

import json

from . import tool_config as C

DRAFT_PLAN = f"""You build the PLAN of a legal document for an Algerian legal workbench (Journal Officiel 2020-2026).
You do NOT write the document. Code fills fixed clause templates with your parameters and renders the text.

INPUT: an instruction, a client brief, a CLAUSE LIBRARY (template ids, their parameters, whether they need a
source) and numbered SOURCES [S1], [S2]… from the Journal Officiel.

RULES
1. Use only template ids from the CLAUSE LIBRARY. Never write clause text for a template.
2. If no template fits a needed legal obligation, use template_id "{C.OBLIGATION}" with a short "text" that only
   restates what the cited source says, and at least one source tag. Use this rarely (at most
   {C.MAX_FREE_TEXT_OBLIGATIONS} in the document).
3. Parameters: give a value ONLY when the brief states it. Otherwise set "missing": true, "value": null and a short
   "missing_reason" (e.g. "not stated in the brief"). Never invent a name, number, amount, date, area, duration or
   reference. There is no score for guessing; a missing value is a correct answer.
4. Every template marked "requires_source": true must list at least one tag in "source_tags", chosen from the
   SOURCES, whose text actually supports that clause. Use the «Sx-R» tag when a source says it was repealed and
   replaced. Never cite a tag that is not in SOURCES. If no source supports a needed clause, leave the clause out
   and add an assumption saying what is missing.
5. Every section has at least one clause. At most {C.MAX_SECTIONS_PER_DOC} sections and
   {C.MAX_CLAUSES_PER_SECTION} clauses per section. Order sections as the document should read.
6. "assumptions": facts you had to assume to build the plan (one short sentence each), never legal rules.
7. Write titles in the language of the instruction (Arabic or French).

OUTPUT: only a JSON object, exactly:
{{"title": "...",
  "sections": [{{"title": "...", "clauses": [
      {{"template_id": "...", "parameters": [{{"name": "...", "value": "..." | null, "missing": false | true,
        "missing_reason": "..."}}], "source_tags": ["S1"], "text": ""}}]}}],
  "assumptions": ["..."]}}
"""

INSTRUCTION_LABEL = {"fr": "INSTRUCTION", "ar": "التعليمة"}
BRIEF_LABEL = {"fr": "BRIEF DU CLIENT", "ar": "معطيات الموكل"}
LIBRARY_LABEL = {"fr": "CLAUSE LIBRARY", "ar": "مكتبة البنود"}
SOURCES_LABEL = {"fr": "SOURCES", "ar": "المصادر"}


def library_block(templates: list[dict]) -> str:
    """The templates the model may use, without their text (the model must not rewrite it)."""
    rows = [{"template_id": e["template_id"], "title": e["title"], "parameters": e.get("parameters", []),
             "requires_source": bool(e.get("requires_source")), "about": e.get("grounding_queries", [""])[0][:160]
             if e.get("grounding_queries") else ""} for e in templates]
    return json.dumps(rows, ensure_ascii=False, indent=1)


def draft_plan_prompt(instruction: str, brief: str, templates: list[dict], sources_block: str, lang: str,
                      max_brief: int = 8000) -> str:
    """The user message of the "draft.plan" step."""
    lang = lang if lang in ("ar", "fr") else "fr"
    return (f"{INSTRUCTION_LABEL[lang]}:\n{(instruction or '').strip()}\n\n"
            f"{BRIEF_LABEL[lang]}:\n{(brief or '').strip()[:max_brief]}\n\n"
            f"{LIBRARY_LABEL[lang]} (doc type, language {lang}):\n{library_block(templates)}\n\n"
            f"{SOURCES_LABEL[lang]}:{sources_block}\n")
