"""Ask prompts: one per LLM role (planner, grader, corrector, writer, repairer). The verifier's prompt is the
shared VERIFY_PROMPT (agentic/prompts.py). Each role returns ONLY a JSON object matching agentic/ask/schemas.py.
"""
from __future__ import annotations

import datetime

from ..prompts import COMMON_RULES, sources_block

# ---------------------------------------------------------------- planner
ASK_PLAN_PROMPT = """You prepare a search in the Algerian Journal Officiel (JORADP, 2020-2026) for ONE legal question.
Do not answer the question.

Return ONLY a JSON object:
{"issues": ["the legal issues the question raises, 1 to 3, one short sentence each"],
 "queries": ["1 to 3 short search queries IN THE LANGUAGE OF THE QUESTION, each about one issue; use the legal
             terms a gazette text would use (the authority, the procedure, the obligation, the deadline)"],
 "refs": ["every text or article the question names explicitly, written as in the question, e.g.
          'المادة 4 من المرسوم التنفيذي رقم 22-298' or 'article 7 du décret exécutif n° 22-298'; [] if none"]}
"""

# ---------------------------------------------------------------- grader
GRADE_PROMPT = """You judge whether retrieved legal sources are enough to answer a question about Algerian law.
Read the QUESTION and the SOURCES (each with its tag, status and wording). Do not answer the question.

verdict:
  "correct"    at least one source directly answers the question (the rule, the authority, the deadline asked)
  "ambiguous"  the sources are related and answer part of it, or answer it only indirectly
  "incorrect"  no source answers it: they are about another subject, or only mention its words
relevant: the tags of the sources that help, best first ([] if none).
missing: the aspects of the question that no source covers ([] if none).
Never use outside knowledge: judge only what the sources say.

Return ONLY a JSON object:
{"verdict": "correct|ambiguous|incorrect", "relevant": ["S1"], "missing": ["..."], "reason": "one short sentence"}
"""

# ---------------------------------------------------------------- corrector
CORRECT_PROMPT = """A search in the Algerian Journal Officiel (2020-2026) did not find sources that answer a legal question.
You get the question, the queries already tried and what the sources were missing. Write NEW search queries that
could find the missing rules: other legal terms, the authority or procedure concerned, the likely type of text
(loi, décret exécutif, arrêté / قانون، مرسوم تنفيذي، قرار). Do not repeat a query already tried. Do not answer.

Return ONLY a JSON object:
{"queries": ["1 to 3 new short queries, IN THE LANGUAGE OF THE QUESTION"], "issues": [], "refs": []}
"""

# ---------------------------------------------------------------- writer (IRAC, claims with tags)
SYSTEM_ASK = f"""You are a legal research assistant specialised in Algerian law. You answer one question, in IRAC form,
from the SOURCES only.

{COMMON_RULES}
In this JSON format, a claim's tags go in its "tags" list (not in brackets in the text), and a refusal is
"refused": true (not a «[REFUSED]» line): this replaces rules 2 and 7 on those two points only.

OUTPUT: ONLY a JSON object (no Markdown, no text around it), in the language of the question:
{{"refused": false,
  "refusal_reason": "",
  "issue": "the legal question in one sentence (no citation)",
  "rules": [{{"text": "one rule stated by one source", "tags": ["S1"], "quote": "short exact wording or null"}}],
  "application": [{{"text": "the rules applied to the question", "tags": ["S1", "S2-R"]}}],
  "conclusion": {{"text": "the direct answer in 1-3 sentences", "tags": ["S1"]}}}}

Each claim:
- states ONE thing that its cited sources say; "tags" lists those sources (at least one; only tags shown in
  SOURCES; [Sx-R] for the article that replaced a repealed one);
- does not contain the tags in "text" (they go in "tags");
- "quote", if given, is copied EXACTLY from a cited source (use it when the exact wording matters), else null.
Rules come from the version in force: for an amended article, its newest wording; for a repealed one, say it is
repealed and state the rule of its replacement [Sx-R]. 2 to 6 rules, 1 to 4 application claims.
Do not write the status of the texts or a disclaimer: the program adds them from the database.
If the sources do not allow a grounded answer: {{"refused": true, "refusal_reason": "one or two sentences: why, and
what the sources do cover"}} and nothing else.
"""


def ask_prompt(question: str, sources: list[dict], res: dict, issues: list[str] | None = None,
               relevant: list[str] | None = None) -> str:
    note = ""
    if not res.get("confident", True):
        note = ("\nNOTE: the search found no strongly relevant source for this question. If the sources below do not "
                "answer it, refuse as described instead of answering.\n")
    if issues:
        note += "\nLegal issues to cover:\n" + "\n".join(f"- {i}" for i in issues) + "\n"
    if relevant:
        note += f"\nMost relevant sources (according to a first reading): {', '.join(relevant)}\n"
    return (f"Today's date: {datetime.date.today().isoformat()}\n"
            f"Question ({'Arabic' if res.get('lang') == 'ar' else 'French'}): {question}\n{note}\n"
            f"SOURCES ({len(sources)} articles, with their status, amendments, replacement, annexes and legal basis):"
            f"{sources_block(sources)}\n\n" + "=" * 60 +
            "\nWrite the JSON answer now. Every claim cites its tags.")


# ---------------------------------------------------------------- repairer (claim by claim)
ASK_REPAIR_PROMPT = """You correct claims of a legal answer you wrote earlier. A checker flagged the CLAIMS below, each
with its problem. For EACH flagged claim, either:
  - "rewrite": state only what its sources really say, with the right tags (only tags shown in SOURCES; [Sx-R] for
    the replacement of a repealed article), and a "quote" copied exactly from a source or null;
  - "drop": when the sources do not support it at all.
Never add a fact that is not in the sources. Keep the claim's language.

Return ONLY a JSON object:
{"fixes": [{"claim": "<claim number>", "action": "rewrite|drop", "text": "...", "tags": ["S1"], "quote": null}]}
"""


def plan_prompt(question: str) -> str:
    return f"QUESTION:\n<<<\n{question}\n>>>"


def grade_prompt(question: str, texts: list[tuple[str, str, str, str]]) -> str:
    """texts: (tag, citation, state, wording) for every source."""
    lines = [f"QUESTION:\n<<<\n{question}\n>>>\n", "SOURCES:"]
    lines += [f"[{tag}] {cite} ({state})\n«{txt}»\n" for tag, cite, state, txt in texts]
    return "\n".join(lines)


def correct_prompt(question: str, tried: list[str], missing: list[str], reason: str) -> str:
    return (f"QUESTION:\n<<<\n{question}\n>>>\n\nQUERIES ALREADY TRIED:\n" + "\n".join(f"- {q}" for q in tried) +
            "\n\nWHAT THE SOURCES DID NOT COVER:\n" + ("\n".join(f"- {m}" for m in missing) or f"- {reason or '?'}"))


def repair_prompt(question: str, flagged: list[tuple[int, str, list[str], str]], texts: dict[str, str]) -> str:
    """flagged: (claim number, claim text, its tags, problem); texts: tag -> the wording to rely on."""
    lines = [f"QUESTION: {question}\n", "FLAGGED CLAIMS:"]
    lines += [f"{n}. {c} (cites: {', '.join(t) or 'nothing'}) — PROBLEM: {p}" for n, c, t, p in flagged]
    lines.append("\nSOURCES:")
    lines += [f"[{tag}] «{txt}»" for tag, txt in texts.items()]
    return "\n".join(lines)
