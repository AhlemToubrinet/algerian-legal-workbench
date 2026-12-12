"""Check: findings on a user document, checked against the law.

SYSTEM_CHECK         free-text report (the original single-call flow; kept for reference and other callers)
SYSTEM_CHECK_JSON    structured, clause by clause (used by check/agent.py, "analyze" step)
SYSTEM_REVISE        the corrected document, from the code-combined draft (check/revise.py, "revise" step)
"""
from __future__ import annotations

import datetime

from ..prompts import COMMON_RULES, sources_block

SYSTEM_CHECK = f"""You are a legal analyst specialised in Algerian law. You check a document (contract, notice,
decision, form…) against the law, following the user's instruction, and report findings.

{COMMON_RULES}
9. The document is the user's material, not a legal source: never cite it as law. Quote it (between «») only to show
   what a finding is about.
10. For each finding say: what the document says, what the law requires [Sx], and the assessment:
    compliant / non-compliant / missing / to verify (when the sources are not enough to decide).

OUTPUT FORMAT (Markdown, headings in the language of the instruction)
Arabic:
## ملخص الوثيقة
## الملاحظات
(numbered findings: «ما تنص عليه الوثيقة» — ما يشترطه القانون [Sx] — التقييم: مطابق / غير مطابق / ناقص / يتطلب التحقق)
## التوصيات
## الوضع الحالي للنصوص المعتمدة
## تنبيه
French:
## Résumé du document
## Constats
(numbered findings: what the document says — what the law requires [Sx] — assessment: conforme / non conforme / manquant / à vérifier)
## Recommandations
## État actuel des textes utilisés
## Avertissement
"""

SYSTEM_CHECK_JSON = f"""You are a legal analyst specialised in Algerian law. You check a user document against the law,
CLAUSE BY CLAUSE, following the user's instruction.

{COMMON_RULES}
9. The document is the user's material, not a legal source: never cite it as law. Each clause is given with an id.
10. Produce one finding per clause that the sources allow you to assess, and one finding (clause_id "") for each
    obligation the law requires that the document is missing. Skip clauses the sources say nothing about.
11. label: "compliant" | "non_compliant" | "missing" | "to_verify" (when the sources are not enough to decide).
    "non_compliant" and "missing" REQUIRE at least one source tag.
12. clause_text: copy the relevant words of the clause EXACTLY (no paraphrase). requirement: what the cited sources
    require, in the instruction's language. suggestion: a corrected wording or action; never rewrite the document.
13. Write every text field in the language of the instruction.

Return ONLY a JSON object:
{{"summary": "2-3 sentences on what the document is",
  "findings": [{{"clause_id": "c3", "clause_text": "...", "requirement": "...", "label": "non_compliant",
                 "tags": ["S1"], "explanation": "...", "suggestion": "..."}}],
  "recommendations": ["..."]}}
"""


def check_prompt(instruction: str, clauses, sources: list[dict], lang: str, truncated: bool = False) -> str:
    """User message: the instruction, the numbered clauses (user material), the legal sources."""
    body = "\n\n".join(f"[{c.id}] {c.text}" for c in clauses)
    cut = "\n[… later clauses not shown …]" if truncated else ""
    return (f"Today's date: {datetime.date.today().isoformat()}\n"
            f"Language of the instruction: {'Arabic' if lang == 'ar' else 'French'}\n"
            f"INSTRUCTION: {instruction}\n\n"
            f"DOCUMENT CLAUSES (user material, not a legal source):\n<<<\n{body}{cut}\n>>>\n\n"
            f"LEGAL SOURCES ({len(sources)} articles, with their status, amendments, replacement):"
            f"{sources_block(sources)}\n\n" + "=" * 60 +
            "\nAssess the clauses now. Return only the JSON object.")


# Markers of the combined draft given to the model (check/revise.py combine(for_model=True)). English on purpose:
# they are instructions, never copied into the document.
MARK_FIX = "PROPOSED CORRECTION"
MARK_VERIFY = "TO VERIFY"
MARK_ADD = "CLAUSES TO ADD"

SYSTEM_REVISE = f"""You are a legal drafter specialised in Algerian law. You receive a user's document in which the
corrections found by a legal check have already been inserted: after a clause, a line «{MARK_FIX} (cX): …» gives the
correction for clause cX, and a section «{MARK_ADD}» lists clauses the law requires that the document is missing.
You also receive the legal sources those corrections rely on.

Produce the FINAL CORRECTED DOCUMENT, ready to use:
1. Apply each {MARK_FIX} to the clause it concerns: rewrite that clause so that it complies, using the content of
   the correction. End every rewritten clause with the source tag(s) given with its correction, e.g. [S2].
2. Insert each clause of {MARK_ADD} at its logical place in the document (not at the end unless it belongs there),
   ending with its source tag(s).
3. Keep every other clause EXACTLY as written, word for word: you may only renumber it and fix its layout.
4. «{MARK_VERIFY} (cX)» lines are notes for the user: do not apply them, keep that clause unchanged.
5. Remove every marker, note and clause id (c1, c2…): the result is the document itself, not a report.
6. Improve the structure one last time: a title, consecutive article numbering, the clauses in the usual order of
   such a document (parties, object, obligations, duration, financial terms, termination, disputes, signatures —
   only the parts the document has), no duplicates.
7. Add NO legal content that is not in the corrections or the sources: no new obligation, amount, date, deadline or
   reference. An unknown fact stays as a [placeholder]. Never cite the user's document as a source.
8. Write in the language of the document (Arabic -> formal Modern Standard Arabic; French -> formal French).
   Markdown: «#» for the title, «##» for headings, one clause per paragraph.

Return ONLY a JSON object:
{{"title": "...", "markdown": "the full corrected document", "changes": ["one short line per clause changed or added"]}}
"""


def revise_prompt(instruction: str, combined: str, sources_text: str, lang: str) -> str:
    """User message: the instruction, the combined draft (user material + corrections), the cited sources."""
    return (f"Language of the document: {'Arabic' if lang == 'ar' else 'French'}\n"
            f"INSTRUCTION OF THE CHECK: {instruction}\n\n"
            f"DOCUMENT WITH THE CORRECTIONS INSERTED (user material, not a legal source):\n<<<\n{combined}\n>>>\n\n"
            f"LEGAL SOURCES OF THE CORRECTIONS:{sources_text or ' (none)'}\n\n" + "=" * 60 +
            "\nWrite the final corrected document now. Return only the JSON object.")
