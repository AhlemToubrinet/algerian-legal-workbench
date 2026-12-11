"""Ask code steps (no model): order the evidence, validate claims, apply repairs, render the answer.

    order_evidence(sources, relevant)      best first and second best last («lost in the middle»)
    validate(claim, pool)                  the exact checks of a claim: its tags exist, its quotes are verbatim,
                                           a repealed article is not cited as the law in force
    apply_fixes(claims, fixes, pool)       rewrites kept only if they pass validate(); everything else dropped
    render(answer, pool, lang)             IRAC markdown with [Sx] tags; the status of every cited text comes
                                           from the database (pool.applicable), never from the model
"""
from __future__ import annotations

import re

from rag.labels import T

from ..schemas import Claim
from ..sources import SourcePool
from ..verify import citations
from .schemas import AskAnswer, ClaimFix

GRADE_SOURCE_CHARS = 900          # wording shown to the grader per source
TAG_IN_TEXT = re.compile(r"\s*\[(S\d+(?:-R)?)\]")

HEADINGS = {
    "ar": {"answer": "## الجواب", "issue": "## المسألة القانونية", "rules": "## القواعد القانونية المطبقة",
           "application": "## التطبيق على السؤال", "status": "## الوضع الحالي للنصوص", "notice": "## تنبيه",
           "notice_text": "المعلومات الواردة مستمدة من الجريدة الرسمية للجمهورية الجزائرية (joradp.dz)، "
                          "ولا تشكل استشارة قانونية.",
           "no_conclusion": "لم يمكن التحقق من جواب مباشر؛ هذه هي القواعد التي تثبتها المصادر:",
           "replaced_by": "حلّ محلها", "amended_by": "معدّلة بموجب", "no_change": "لا تعديل",
           "unverified": "لم يمكن التحقق من أي عنصر من عناصر الجواب في نصوص الجريدة الرسمية المسترجعة؛ "
                         "لذلك لا يُقدَّم جواب (لا جواب بدون مصدر)."},
    "fr": {"answer": "## Réponse", "issue": "## Question juridique", "rules": "## Règles applicables",
           "application": "## Application à la question", "status": "## État actuel des textes",
           "notice": "## Avertissement",
           "notice_text": "Ces informations sont tirées du Journal officiel de la République algérienne (joradp.dz) "
                          "et ne constituent pas une consultation juridique.",
           "no_conclusion": "Aucune réponse directe n'a pu être vérifiée ; voici les règles établies par les sources :",
           "replaced_by": "remplacé par", "amended_by": "modifié par", "no_change": "non modifié",
           "unverified": "Aucun élément de la réponse n'a pu être vérifié dans les textes du Journal officiel "
                         "retrouvés ; aucune réponse n'est donc donnée (pas de source, pas de réponse)."},
}


# ---------------------------------------------------------------- expand + order
def order_evidence(sources: list[dict], relevant: list[str] | None = None) -> list[dict]:
    """Rank the sources (graded relevant first, then retrieval probability), then place the best first and the
    second best last, alternating inward: a model reads the start and the end of a long prompt best."""
    rank = {t: i for i, t in enumerate(t.removesuffix("-R") for t in relevant or [])}
    ranked = sorted(sources, key=lambda s: (rank.get(s["tag"], len(rank)), -(s["ev"].get("prob") or 0)))
    front, back = ranked[0::2], ranked[1::2]
    return front + back[::-1]


def grade_texts(pool: SourcePool, limit: int = GRADE_SOURCE_CHARS) -> list[tuple[str, str, str, str]]:
    """(tag, citation, state, applicable wording) per source, for the grader: short, and the law in force."""
    out = []
    for s in pool.sources:
        a = pool.applicable(s["tag"])
        if a is None:
            continue
        txt = a.text or s["ev"].get("quote", "")
        state = a.state + (f": {a.note}" if a.historical or a.state == "amended" else "")
        out.append((s["tag"], s["ev"]["citation"], state, txt[:limit]))
    return out


# ---------------------------------------------------------------- validate (exact checks)
ELLIPSIS = re.compile(r"\s*(?:…|\.\.\.|\[\s*…\s*\]|\(\s*…\s*\)|\[\.\.\.\])\s*")


def _in_order(pieces: list[str], text: str) -> bool:
    pos = 0
    for p in pieces:
        i = text.find(p, pos)
        if i < 0:
            return False
        pos = i + len(p)
    return True


def _quotable(pool: SourcePool, tag: str) -> list[str]:
    """What a quote citing `tag` may come from: the wordings of the article (published, amended, replacement)
    and the whole source block the model was shown under that tag (amending articles, annexes, visas…)."""
    e = pool.get(tag)
    return pool.source_texts(tag) + ([e["block"]] if e and e.get("block") else [])


def clean_claim(c: Claim) -> Claim:
    """Tags the model wrote inside the text move to `tags` (the text never carries them)."""
    inline = TAG_IN_TEXT.findall(c.text)
    if not inline:
        return c
    return c.model_copy(update={"text": TAG_IN_TEXT.sub("", c.text).strip(),
                                "tags": list(dict.fromkeys(c.tags + inline))})


def validate(c: Claim, pool: SourcePool) -> list[str]:
    """The problems an exact check finds in one claim ([] = valid)."""
    problems = []
    if not c.tags:
        problems.append("no source cited")
    valid = pool.valid_tags()
    unknown = [t for t in c.tags if t not in valid]
    if unknown:
        problems.append(f"unknown source tag(s) {', '.join(unknown)}")
    known = [t for t in c.tags if t in valid]
    quotes = [q for q in citations.QUOTE_RX.findall(c.text)] + ([c.quote] if c.quote else [])
    seen_texts = [citations.normalize_text(t) for tag in known for t in _quotable(pool, tag)]
    for q in quotes:
        nq = citations.normalize_text(q).strip(" .…\"'")
        if len(nq) < citations.MIN_QUOTE_CHARS:
            continue
        # a quote shortened with «…» is verbatim when each of its pieces is, in order, in one text
        pieces = [p.strip(" .,;:\"'") for p in ELLIPSIS.split(nq)]
        pieces = [p for p in pieces if p]
        if not any(_in_order(pieces, t) for t in seen_texts):
            problems.append(f"quote «{q[:100]}» is not verbatim in {', '.join(known) or 'the cited sources'}")
    for tag in known:
        if tag.endswith("-R"):
            continue
        a = pool.applicable(tag)
        if a is not None and a.historical and f"{tag}-R" not in c.tags and not citations.REPEAL_WORDS.search(c.text):
            problems.append(f"{a.note}: cite [{a.tag}] or say it is repealed")
    return problems


def apply_fixes(claims: list[Claim], fixes: list[ClaimFix], pool: SourcePool, must_fix: set[int],
                may_fix: set[int] = frozenset()) -> tuple[list[Claim | None], dict[int, str]]:
    """claims[i] is claim number i+1. -> (claims with None where dropped, what happened to each flagged number).

    must_fix  (an exact check failed, or the verifier said unsupported): rewritten if the rewrite passes
              validate(), otherwise dropped, also when the repairer did not address it or did not run;
    may_fix   (partially supported): rewritten if the rewrite passes validate(), dropped if the repairer says
              "drop", otherwise kept as it is."""
    by_no = {}
    for f in fixes:
        n = str(f.claim).strip().strip(".")
        if n.isdigit():
            by_no.setdefault(int(n), f)
    out: list[Claim | None] = list(claims)
    what: dict[int, str] = {}
    for n in sorted(set(must_fix) | set(may_fix)):
        must, f = n in must_fix, by_no.get(n)
        if f is None:
            if must:
                out[n - 1], what[n] = None, "dropped (not repaired)"
            else:
                what[n] = "kept (partially supported, not repaired)"
        elif f.action == "rewrite" and f.text.strip():
            new = clean_claim(Claim(text=f.text, tags=f.tags, quote=f.quote))
            problems = validate(new, pool)
            if not problems:
                out[n - 1], what[n] = new, "rewritten"
            elif must:
                out[n - 1], what[n] = None, f"dropped (rewrite still invalid: {problems[0]})"
            else:
                what[n] = f"kept (rewrite invalid: {problems[0]})"
        else:
            out[n - 1], what[n] = None, "dropped"
    return out, what


def rebuild(answer: AskAnswer, claims: list[Claim | None]) -> AskAnswer:
    """The answer with its claims replaced (claims in AskAnswer.claims() order; None = dropped)."""
    it = iter(claims)
    has_conclusion = bool(answer.conclusion and answer.conclusion.text.strip())
    conclusion = next(it) if has_conclusion else None
    rules = [next(it) for c in answer.rules if c.text.strip()]
    application = [next(it) for c in answer.application if c.text.strip()]
    return answer.model_copy(update={"conclusion": conclusion, "rules": [c for c in rules if c],
                                     "application": [c for c in application if c]})


# ---------------------------------------------------------------- render
def _line(c: Claim) -> str:
    text = c.text.strip()
    if c.quote and citations.normalize_text(c.quote) not in citations.normalize_text(text):
        text = f"{text.rstrip('.')} : «{c.quote.strip()}»"
    tags = "".join(f"[{t}]" for t in c.tags)
    return f"{text} {tags}".strip()


def status_lines(pool: SourcePool, tags: list[str], lang: str) -> list[str]:
    """The state of every cited text, from the database (pool.applicable): in force / amended by / repealed."""
    t, h = T[lang], HEADINGS[lang]
    out, seen = [], set()
    for tag in tags:
        base = tag.removesuffix("-R")
        e = pool.get(tag)
        if e is None or (tag, base) in seen:
            continue
        seen.add((tag, base))
        if tag.endswith("-R"):
            r = e["cv"]["replacement"]
            out.append(f"- **{r['ev']['citation']}** [{tag}]: {t[r['cv']['state']]}")
            continue
        cv, ev = e["cv"], e["ev"]
        state = cv.get("state", "in_force")
        line = f"- **{ev['citation']}** [{tag}]: {t[state]}"
        if state == "repealed" and cv.get("replacement"):
            line += f" — {h['replaced_by']} {cv['replacement']['ev']['citation']} [{tag}-R]"
        elif cv.get("current_from"):
            line += f" — {h['amended_by']} {cv['current_from']}"
        else:
            line += f" ({h['no_change']})"
        out.append(line)
    return out


def render(answer: AskAnswer, pool: SourcePool, lang: str) -> str:
    """IRAC markdown. Tags stay as [Sx]: finalize() turns them into page links and adds the source table."""
    h = HEADINGS[lang if lang in HEADINGS else "fr"]
    parts = [h["answer"]]
    if answer.conclusion and answer.conclusion.text.strip():
        parts.append(_line(answer.conclusion))
    else:
        parts.append(h["no_conclusion"])
    if answer.issue.strip():
        parts += ["", h["issue"], answer.issue.strip()]
    if answer.rules:
        parts += ["", h["rules"]] + [f"{i}. {_line(c)}" for i, c in enumerate(answer.rules, 1)]
    if answer.application:
        parts += ["", h["application"]] + [f"{i}. {_line(c)}" for i, c in enumerate(answer.application, 1)]
    cited = list(dict.fromkeys(t for c in answer.claims() for t in c.tags))
    status = status_lines(pool, cited, lang)
    if status:
        parts += ["", h["status"]] + status
    parts += ["", h["notice"], h["notice_text"]]
    return "\n".join(parts)
