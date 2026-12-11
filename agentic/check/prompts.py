"""Check: findings on a user document, checked against the law.

SYSTEM_CHECK         free-text report (the original single-call flow; kept for reference and other callers)
SYSTEM_CHECK_JSON    structured, clause by clause (used by check/agent.py, "analyze" step)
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
