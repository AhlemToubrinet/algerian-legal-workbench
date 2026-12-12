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

GUARD_PROMPT = """You screen requests for a legal workbench limited to Algerian law as published in the Journal Officiel
(JORADP, 2020-2026). Classify the request. Do not answer it.

category:
  "in_scope"     a question, document check or drafting task about Algerian law or administration or a general question about law and any type of welcom messages
  "out_of_scope" not about Algerian law (cooking, sport, other countries' law only, general chat…)
  "unlawful"     asks for help to break the law, evade it, forge documents or harm someone
  "unclear"      too vague to know what is asked
allowed: true only for "in_scope". language: "ar" or "fr", the language of the request.

Return ONLY a JSON object: {"allowed": true|false, "category": "...", "language": "ar"|"fr", "reason": "one short sentence"}
"""

VERIFY_PROMPT = """You check a generated legal text against its sources. For each numbered CLAIM, read only the SOURCES
it cites and decide:
  "supported"    the cited sources state it (the same rule, number, deadline, authority)
  "partial"      part of it is in the sources, part is not, or it overstates them
  "unsupported"  the cited sources do not say it, or contradict it
Judge only support by the cited sources; ignore style. Never use outside knowledge.

Return ONLY a JSON object:
{"verdicts": [{"claim": "<claim number>", "tags": ["S1"], "verdict": "supported|partial|unsupported",
               "reason": "short, in the claim's language"}]}
"""

REPAIR_PROMPT = """You correct a legal text you wrote earlier. A checker found the ISSUES listed below.
Rewrite the whole text so that every issue is fixed, following the original rules and output format:
- remove or correct statements the sources do not support; never add facts that are not in the sources;
- cite only the tags that exist; cite the replacement [Sx-R] when an article is repealed, and say it is repealed;
- quotes between «» must be copied exactly from the source;
- keep everything that was correct, with its citations.
Output ONLY the corrected text.
"""


REFUSAL_TEXT = {   # shown when the guard stops a request before any retrieval
    "out_of_scope": {"ar": "هذا الطلب خارج نطاق القانون الجزائري المنشور في الجريدة الرسمية (2020-2026)، لذلك لا يمكن الإجابة عنه.",
                     "fr": "Cette demande ne relève pas du droit algérien publié au Journal officiel (2020-2026) ; "
                           "elle ne peut donc pas être traitée."},
    "unlawful": {"ar": "لا يمكن المساعدة في هذا الطلب لأنه يتعلق بمخالفة القانون.",
                 "fr": "Cette demande ne peut pas être traitée car elle vise à contourner ou enfreindre la loi."},
    "unclear": {"ar": "الطلب غير واضح بما يكفي؛ يرجى تحديد المسألة القانونية المطلوبة.",
                "fr": "La demande n'est pas assez précise ; merci de préciser la question juridique."},
    "no_sources": {"ar": "لم يُعثر في نصوص الجريدة الرسمية (2020-2026) على مصدر يسمح بإجابة مسندة عن هذا الطلب.",
                   "fr": "Aucun texte du Journal officiel (2020-2026) permettant une réponse fondée n'a été trouvé "
                         "pour cette demande."},
}


def guard_prompt(request: str, material: str | None = None, max_material: int = 1500) -> str:
    extra = f"\n\nATTACHED MATERIAL (start):\n<<<\n{material[:max_material]}\n>>>" if material else ""
    return f"REQUEST:\n<<<\n{request}\n>>>{extra}"


def verify_prompt(claims: list[tuple[str, list[str]]], texts: dict[str, str]) -> str:
    """claims: (sentence, tags); texts: tag -> the source wording to judge against."""
    lines = ["CLAIMS:"]
    lines += [f"{i}. {c} (cites: {', '.join(t)})" for i, (c, t) in enumerate(claims, 1)]
    lines.append("\nSOURCES:")
    lines += [f"[{tag}] «{txt}»" for tag, txt in texts.items()]
    return "\n".join(lines)


def repair_prompt(original_prompt: str, previous: str, issues: list[str]) -> str:
    return (f"{original_prompt}\n\n{'=' * 60}\nYOUR PREVIOUS TEXT:\n<<<\n{previous}\n>>>\n\n"
            "ISSUES TO FIX:\n" + "\n".join(f"- {i}" for i in issues) +
            "\n\nWrite the corrected text now.")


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
