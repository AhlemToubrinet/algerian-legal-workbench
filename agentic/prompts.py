"""What every prompt shares: the grounding rules, the planning step of documents and briefs, and the
way sources and user material are laid out. Task-specific prompts live in ask/, check/ and draft/.
"""
from __future__ import annotations

import datetime

COMMON_RULES = """STRICT RULES
1. The legal content must come ONLY from the provided sources (extracts of the Journal Officiel de la République
   Algérienne, joradp.dz). Never use outside legal knowledge, never guess a number, date, article or amount.
2. Every legal statement must cite its source with its tag in square brackets, e.g. [S1] or [S2-R], placed right
   after the statement. Name the text and article in words the first time (e.g. «المادة 4 من المرسوم التنفيذي رقم 26-153»).
3. Current law first. Each source states whether the article is in force, amended or repealed.
   - If an article was amended, use the version in force (the newest wording) and say which text amended it and when.
   - If an article was repealed, say so clearly and rely on the article that replaced it ([Sx-R]) if given.
   - Never present a repealed or superseded wording as the current law.
4. Use annexes, visas (legal basis) and signers only when they help.
5. Quote short exact passages between «» when the exact wording matters. Do not alter quoted text.
6. Write in the language of the request (Arabic -> formal Modern Standard Arabic; French -> formal French), even
   when a source is in the other language. Formal, precise, neutral legal style; no filler, no speculation.
7. REFUSAL: if the request is outside Algerian law, asks for something unlawful, or the sources do not allow a
   grounded answer, write «[REFUSED]» alone on the first line, then one or two sentences explaining why and what
   the sources do cover. Do not refuse when the sources do answer, even partially: answer what is supported.
8. After thinking, output ONLY the final result in the format below. Do not repeat these rules or the sources.
"""

PLAN_PROMPT = """You prepare a legal search in the Algerian Journal Officiel (2020-2026), in Arabic and French.
Read the task below and list the legal questions that must be looked up to do it well.

Return ONLY a JSON object, no other text:
{"language": "ar" or "fr" (the language of the instruction),
 "summary": "one sentence on what the material is about",
 "queries": ["3 to 5 short search queries, in the language of the instruction, each about ONE legal point
             (an obligation, a condition, a deadline, an authority, a procedure); name a text/number if the
             material mentions one"]}
"""


def sources_block(sources) -> str:
    sep = "\n\n" + "=" * 60 + "\n\n"
    return "\n\n" + sep.join(s["block"] for s in sources)


def plan_prompt(kind: str, instruction: str, material: str, max_material=8000) -> str:
    what = "DOCUMENT" if kind == "document" else "BRIEF"
    return f"TASK TYPE: {kind}\nINSTRUCTION: {instruction}\n\n{what}:\n<<<\n{material[:max_material]}\n>>>"


def task_prompt(kind: str, instruction: str, material: str, sources: list[dict], lang: str, max_material=14000) -> str:
    """User message for a document check or a brief."""
    what = "DOCUMENT TO CHECK" if kind == "document" else "BRIEF"
    cut = "\n[… document truncated …]" if len(material) > max_material else ""
    return (f"Today's date: {datetime.date.today().isoformat()}\n"
            f"Language of the instruction: {'Arabic' if lang == 'ar' else 'French'}\n"
            f"INSTRUCTION: {instruction}\n\n"
            f"{what} (user material, not a legal source):\n<<<\n{material[:max_material]}{cut}\n>>>\n\n"
            f"LEGAL SOURCES ({len(sources)} articles, with their status, amendments, replacement, annexes and legal basis):"
            f"{sources_block(sources)}\n\n" + "=" * 60 +
            "\nDo the task now, following the rules and the output format. Cite every legal statement with its tag.")
