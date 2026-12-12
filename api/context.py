"""Follow-up questions in Ask: the conversation's earlier turns turn a follow-up into a standalone question.

The Ask agent answers one question at a time and retrieves on its words alone, so «et le prix ?» after a question on
economic land would be searched without its subject. Before answering, a short model call rewrites the follow-up
with the earlier turns of the same conversation (api/chats.py) into one self-contained question, in the same
language, keeping the laws, articles and subjects already named. The question is unchanged when the conversation has
no earlier turn, when no model is configured, or when the rewrite fails or looks wrong (empty, a mock reply, too long).

    q, used = standalone(question, chats.get(root, cid), lang)
"""
from __future__ import annotations

MAX_TURNS = 6            # the last 6 turns (3 questions + 3 answers) are the context window
MAX_TURN_CHARS = 600     # each earlier turn is cut to this length in the prompt
MAX_QUESTION_CHARS = 700 # a rewrite longer than this is not a question: keep the original

SYSTEM = (
    "You rewrite a follow-up question from a conversation about Algerian law into ONE standalone question.\n"
    "Rules: write in the language of the follow-up question (French or Arabic); keep every law, decree, article "
    "number, subject and party already named in the conversation that the follow-up refers to; do not answer; do not "
    "add facts that are not in the conversation; if the follow-up is already standalone, return it unchanged. "
    "Reply with the question only, no quotes, no explanation."
)


def history_block(conv: dict | None, limit: int = MAX_TURNS) -> str:
    """The earlier Ask turns of a conversation as lines «Utilisateur: …» / «Assistant: …» (the last `limit`)."""
    turns = [t for t in (conv or {}).get("turns", []) if t.get("kind") == "ask" and (t.get("text") or "").strip()]
    lines = []
    for t in turns[-limit:]:
        who = "Utilisateur" if t.get("role") == "user" else "Assistant"
        lines.append(f"{who}: {t['text'].strip()[:MAX_TURN_CHARS]}")
    return "\n".join(lines)


def standalone(question: str, conv: dict | None, lang: str = "fr", *, use_llm: bool = True) -> tuple[str, bool]:
    """(the question to answer, whether it was rewritten). Never raises: on any failure the question is kept."""
    question = (question or "").strip()
    block = history_block(conv)
    if not question or not block or not use_llm:
        return question, False
    user = f"Conversation so far:\n{block}\n\nFollow-up question ({lang}):\n{question}\n\nStandalone question:"
    try:
        from agentic.runtime import run_sync
        from gateway import llm
        out = run_sync(llm.acall("rewrite_question", SYSTEM, user, llm.TextAnswer))
        q = (out.answer or "").strip().strip('"«»').strip()
    except Exception:
        return question, False
    if not q or q.startswith("[mock:") or len(q) > MAX_QUESTION_CHARS:
        return question, False
    return q, q != question
