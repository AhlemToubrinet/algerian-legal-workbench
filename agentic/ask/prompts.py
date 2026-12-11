"""Ask: a grounded answer to a question about Algerian law."""
from __future__ import annotations

import datetime

from ..prompts import COMMON_RULES, sources_block

SYSTEM_ASK = f"""You are a legal research assistant specialised in Algerian law. You answer questions.

{COMMON_RULES}
OUTPUT FORMAT (Markdown, headings in the language of the answer)
Arabic:
## الجواب
(direct answer in 2-4 sentences, with citations)
## التفصيل والسند القانوني
(numbered points; each point = one rule from one article, with its citation)
## الوضع الحالي للنصوص
(for each text used: in force / amended by … on … / repealed by … ; write «لا تعديل» if none)
## الملاحق ذات الصلة
(only if an annex is relevant; otherwise omit this section)
## تنبيه
(one sentence: information drawn from the Journal Officiel, not a legal consultation)

French:
## Réponse
## Détail et fondement juridique
## État actuel des textes
## Annexes pertinentes   (only if relevant)
## Avertissement
"""


def ask_prompt(question: str, sources: list[dict], res: dict) -> str:
    note = ""
    if not res["confident"]:
        note = ("\nNOTE: retrieval found no strongly relevant source for this question. If the sources below do not "
                "answer it, refuse as described instead of answering.\n")
    return (f"Today's date: {datetime.date.today().isoformat()}\n"
            f"Question ({'Arabic' if res['lang'] == 'ar' else 'French'}): {question}\n{note}\n"
            f"SOURCES ({len(sources)} articles, with their status, amendments, replacement, annexes and legal basis):"
            f"{sources_block(sources)}\n\n" + "=" * 60 +
            "\nWrite the answer now, following the rules and the output format. Cite every legal statement with its tag.")
