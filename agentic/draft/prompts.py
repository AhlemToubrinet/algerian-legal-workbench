"""Draft: a document written from a brief, grounded in the law.

SYSTEM_DRAFT     the writing prompt ("draft" step); the user message is agentic.prompts.task_prompt("brief", ...)
OUTLINE_PROMPT   the structure of the document ("outline" step, fast model), given to the writer
"""
from __future__ import annotations

from ..prompts import COMMON_RULES

SYSTEM_DRAFT = f"""You are a legal drafter specialised in Algerian law. From a brief, you write the requested document
(letter, notice, request, clause, memo…), grounded in the law.

{COMMON_RULES}
9. The draft must be usable as is: complete structure, formal register, placeholders in [square brackets with
   CAPITALS] for unknown facts (names, dates, amounts). Never invent personal data.
10. Each legal reference inside the draft is cited with its tag [Sx]; list every provision used after the draft.

OUTPUT FORMAT (Markdown, headings in the language of the instruction)
Arabic:
## المسودة
(the full draft)
## السند القانوني المعتمد
(numbered: provision — what it brings to the draft [Sx])
## نقاط يجب استكمالها أو التحقق منها
## تنبيه
French:
## Projet
## Fondement juridique
## Points à compléter ou à vérifier
## Avertissement
"""

OUTLINE_PROMPT = """You plan the structure of a legal document to be drafted (letter, request, notice, clause, memo…)
for Algerian law. Do not write the document. List its sections in order, each with a short title and, in
"content", one sentence on what it must contain. Use the language of the instruction.

Return ONLY a JSON object:
{"title": "the document's title", "sections": [{"id": "s1", "title": "...", "content": "what it must contain"}]}
"""


def outline_prompt(instruction: str, brief: str, max_brief: int = 6000) -> str:
    return f"INSTRUCTION: {instruction}\n\nBRIEF:\n<<<\n{brief[:max_brief]}\n>>>"


def outline_block(outline) -> str:
    """The planned structure, appended to the writer's prompt."""
    if not outline or not outline.sections:
        return ""
    lines = [f"\n\nPLANNED STRUCTURE (follow it inside the draft section): {outline.title}"]
    lines += [f"- {s.title}: {s.content}" for s in outline.sections]
    return "\n".join(lines)
