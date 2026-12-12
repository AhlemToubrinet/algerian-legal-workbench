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
   "missing_reason". Never invent a name, number, amount, date, area, duration or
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

PLAN_SCHEMA = """{"title": "...",
  "sections": [{"title": "...", "clauses": [
      {"template_id": "...", "parameters": [{"name": "...", "value": "..." | null, "missing": false | true,
        "missing_reason": "..."}], "source_tags": ["S1"], "text": ""}]}],
  "assumptions": ["..."]}"""

REVISE_PLAN = f"""You are revising an existing legal document plan for an Algerian legal workbench (Journal Officiel
2020-2026). The plan you receive is the CURRENT version. The user's follow-up instruction comes with it, together
with the CLAUSE LIBRARY and the numbered SOURCES [S1], [S2]… the plan was built from.
You do NOT write the document. Code fills fixed clause templates with the parameters and renders the text.

RULES:
1. Return the ENTIRE updated plan, not a diff. Same schema as the input plan.
2. Change ONLY the sections, clauses, or parameters the instruction requires.
3. Do NOT touch any clause not mentioned in the instruction.
4. If the instruction removes a clause, remove it from the plan.
5. If the instruction adds a clause, use a template from the CLAUSE LIBRARY or template_id "{C.OBLIGATION}" (a
   short "text" restating the cited source) with a source tag from SOURCES. Never cite a tag not in SOURCES.
6. If a parameter value changes, update it and set "missing": false. Never invent a value the instruction or the
   brief does not give.
7. Preserve every existing source_tag and section order unless the instruction explicitly reorders.
8. If the instruction is ambiguous, list the ambiguity in "assumptions" and do NOT change anything else.

OUTPUT: only a JSON object, exactly (PlanOut):
{PLAN_SCHEMA}
"""

INSTRUCTION_LABEL = {"fr": "INSTRUCTION", "ar": "التعليمة"}
CURRENT_PLAN_LABEL = {"fr": "CURRENT PLAN", "ar": "الخطة الحالية"}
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


def revise_plan_prompt(current_plan_json: str, instruction: str, templates: list[dict], sources_block: str,
                       lang: str, max_instruction: int = 4000) -> str:
    """The user message of the "draft.revise" step: the current plan (PlanOut JSON), the follow-up instruction,
    and the same library and sources the plan was built from."""
    lang = lang if lang in ("ar", "fr") else "fr"
    return (f"{CURRENT_PLAN_LABEL[lang]}:\n{current_plan_json}\n\n"
            f"{INSTRUCTION_LABEL[lang]}:\n{(instruction or '').strip()[:max_instruction]}\n\n"
            f"{LIBRARY_LABEL[lang]} (doc type, language {lang}):\n{library_block(templates)}\n\n"
            f"{SOURCES_LABEL[lang]}:{sources_block}\n\n"
            "Return the updated plan matching PlanOut exactly.\n")
