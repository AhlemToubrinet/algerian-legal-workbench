"""Draft tool route: budgets, limits and routing tables. Enforced in code (plan_tools.py, tool_route.py), not in prompts.

Limits (why each value):
    MAX_SECTIONS_PER_DOC          a real contract or letter has 5-10 sections; 12 leaves headroom, stops a runaway plan
    MAX_CLAUSES_PER_SECTION       no single section needs more; stops one section from becoming a document of its own
    MAX_CLAUSES_PER_DOC           covers any real document; beyond that the plan is broken
    MAX_FREE_TEXT_OBLIGATIONS     free text is riskier than a template clause; a bad brief cannot explode the plan
    MAX_MISSING_FIELDS            more than this and the brief is unusable: the route falls back to prose
    MAX_LLM_CALLS_PER_DRAFT       guard 1 + make_plan 1 + document_plan 1 + verify 1 (+2 spare); the ceiling
    MAX_TOTAL_TOOL_CALLS_PER_DRAFT  every add_section / add_clause / add_obligation / flag_missing call counts;
                                  stops an infinite loop if the plan executor is buggy
    MAX_TEMPLATE_ID_LENGTH        a template id longer than this is not a library id
"""
from __future__ import annotations

import os
from pathlib import Path

MAX_SECTIONS_PER_DOC = 12
MAX_CLAUSES_PER_SECTION = 15
MAX_CLAUSES_PER_DOC = 60
MAX_FREE_TEXT_OBLIGATIONS = 10
MAX_MISSING_FIELDS = 30
MAX_LLM_CALLS_PER_DRAFT = 6
MAX_TOTAL_TOOL_CALLS_PER_DRAFT = 100
MAX_TEMPLATE_ID_LENGTH = 64

# Retrieval for the tool route: the templates' grounding queries first (deduplicated), then the planner's.
# On the CPU one query takes ~15 s, so the number of queries is what decides the time of a draft.
MAX_RESEARCH_QUERIES = 7
MAX_POOL_SOURCES = 10          # sources given to the plan builder (shared research(max_new=...))
VERIFY_MIN_S = 8.0             # the semantic part of verify runs only when this much time is left
DRAFT_PLAN_CAP_S = 40.0        # own cap for "draft.plan"; without it the step inherits the shared "plan" cap (15 s)
PROSE_FALLBACK_MIN_S = 90.0    # a full prose run (guard, plan, 4-7 CPU searches, writing); below it, no restart

# Time of one draft. The interactive budget (AGENT_TIME_BUDGET, 55 s) is sized for Ask; a draft runs the guard, the
# planner, several searches and a structured plan call, and on the CPU one search takes ~15 s. With 55 s the searches
# spent the whole budget and draft.plan started with 0 s left (every tool-route brief ended as sources_only, see
# docs/DRAFT_ROUTE.md, "Diagnosis of the sources_only fallback"). A draft gets at least DRAFT_TIME_BUDGET_S, and the
# number of searches is cut so that PLAN_RESERVE_S stays for draft.plan + verify.
# No time limit by default, like Check (Budget.no_deadline()); DRAFT_TIME_BUDGET=<seconds> sets one.
DRAFT_TIME_BUDGET_S = float(os.environ["DRAFT_TIME_BUDGET"]) if os.environ.get("DRAFT_TIME_BUDGET") else None
SECONDS_PER_QUERY = float(os.environ.get("DRAFT_SECONDS_PER_QUERY") or 15.0)   # ~2 s on a GPU: set it lower there
PLAN_RESERVE_S = DRAFT_PLAN_CAP_S + VERIFY_MIN_S + 10.0                        # draft.plan, verify, render + finalize
MIN_RESEARCH_QUERIES = 2       # the first grounding queries of the templates (the articles their clauses cite)

CLAUSES_PATH = Path(__file__).with_name("clauses.json")
OBLIGATION = "obligation"      # the free-text pseudo-template (add_obligation); not in clauses.json

# ---------------------------------------------------------------- routing
# Built by the tool route: templates exist AND their legal clauses have in-scope grounding (2020-2026).
TOOL_DOC_TYPES = {"demande_foncier"}
# Templates exist but no in-scope article grounds them. # TODO: no in-scope article; see trace
# (Loi 90-11 on labour relations is from 1990, outside the collection; DP 23-143 covers public civil contractual
# staff only). These briefs go to the prose route with the reason "doc_type=<type>, no in-scope templates",
# and the trace records grounding: none_in_scope.
UNGROUNDED_DOC_TYPES = {"contrat_travail"}
# Analytical documents (memos, opinions): the prose route (agentic/draft/agent.py).
ANALYTICAL_DOC_TYPES = {"memo", "avis"}

# Keyword router (classify_doc_type). Text is lower-cased and stripped of accents and Arabic diacritics first.
# Checked in this order; the instruction is read before the brief.
ANALYTICAL_KEYWORDS = {
    "memo": ["memo", "memorandum", "note juridique", "note de synthese", "مذكرة"],
    "avis": ["avis juridique", "consultation juridique", "opinion juridique", "رأي قانوني", "استشارة قانونية"],
}
CONTRACT_KEYWORDS = {
    "contrat_travail": ["contrat de travail", "duree indeterminee", "duree determinee", " cdi", " cdd",
                        "عقد عمل", "عقد العمل", "عقد عمل لمدة غير محدودة"],
}
LAND_KEYWORDS = ["foncier", "terrain", "assiette", "عقار اقتصادي", "العقار الاقتصادي", "قطعة ارض", "قطعة أرض"]
REQUEST_KEYWORDS = ["demande", "sollicit", "octroi", "requete", "طلب", "منح"]

# ---------------------------------------------------------------- rendering
MISSING_MARK = {"fr": "[À COMPLÉTER : {field}]", "ar": "[يُستكمل: {field}]"}
MISSING_REASON = {"fr": "non mentionné dans le brief", "ar": "غير مذكور في الملخص"}   # always in the document's language
AREA_PARAMS = {"superficie"}                 # a bare number gets its unit
AREA_UNIT = {"fr": "m²", "ar": "م²"}
LOWERCASE_FIRST_PARAMS = {"objet_projet"}   # common-noun descriptions inserted mid-sentence; names are never touched
UNVERIFIED_MARK = {"fr": "[À VÉRIFIER]", "ar": "[يُتحقق منه]"}
SIGNATURE_TEMPLATE = {"demande_foncier": "lt_signature", "contrat_travail": "ct_signatures"}
SIGNATURE_TITLE = {"fr": "Signature", "ar": "التوقيع"}
