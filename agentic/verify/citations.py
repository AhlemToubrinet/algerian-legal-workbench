"""After the model: check its citations, turn them into page links, add the source table.

The table and the links are produced here, from the database, never by the model, so a
citation link can never be invented.
"""
from __future__ import annotations

import re

from rag.labels import T

TAG_RX = re.compile(r"\[(S\d+(?:-R)?)\]")


def valid_tags(sources) -> dict[str, str]:
    tags = {s["tag"]: s["ev"]["page_url"] for s in sources}
    for s in sources:
        if s["cv"]["replacement"]:
            tags[f"{s['tag']}-R"] = s["cv"]["replacement"]["ev"]["page_url"]
    return tags


def check(answer: str, sources) -> dict:
    links = valid_tags(sources)
    cited = TAG_RX.findall(answer)
    return {"cited": sorted(set(cited), key=cited.index), "unknown": sorted(set(cited) - set(links)),
            "uncited_answer": not cited, "links": links}


def link(answer: str, links: dict) -> str:
    """[S1] -> [S1](page link): one click to the gazette page."""
    return re.sub(r"\[(S\d+(?:-R)?)\](?!\()",
                  lambda m: f"[{m.group(1)}]({links[m.group(1)]})" if links.get(m.group(1)) else m.group(0), answer)


def rows(sources):
    """(tag, evidence, current-version) for every source and its replacement."""
    for s in sources:
        yield s["tag"], s["ev"], s["cv"]
        if s["cv"]["replacement"]:
            yield f"{s['tag']}-R", s["cv"]["replacement"]["ev"], s["cv"]["replacement"]["cv"]


def table(sources, chk: dict, lang: str) -> str:
    t = T[lang]
    out = [t["table_head"]]
    for tag, ev, cv in rows(sources):
        used = "✔ " if tag in chk["cited"] else ""
        out.append(f"| {used}{tag} | {ev['citation']} | {t[cv['state']]} | [{t['link']}]({ev['page_url']}) |")
    return "\n".join(out)


def citation_list(sources, chk: dict) -> list[dict]:
    """Machine-readable citations (for answers.json)."""
    out = []
    for tag, ev, cv in rows(sources):
        out.append({"tag": tag, "used": tag in chk["cited"], "citation": ev["citation"], "text_id": ev["text_id"],
                    "part_id": ev["part_id"], "article_no": ev.get("article_no"), "status": cv["state"],
                    "page_url": ev["page_url"], "quote": ev["quote"][:1500]})
    return out


# ---------------------------------------------------------------- deterministic claim checks (no model)
# Used by agentic/shared/verifier.py. `pool` is an agentic.sources.SourcePool (valid_tags, source_texts,
# applicable); these checks only read it.
QUOTE_RX = re.compile(r"«\s*(.+?)\s*»", re.S)
# a sentence ends at a line break, or at . ! ? ؟ ؛ followed by a letter or « (not a digit: «Art. 5», «n° 22-298»
# stay whole; not «[»: «… droit. [S1]» keeps its tag)
SENTENCE_RX = re.compile(r"(?<=[.!?؟؛])\s+(?=[^\W\d_]|«)|\n+")
REPEAL_WORDS = re.compile(r"(abrog|repeal|ملغا|ملغى|ألغ|إلغاء|لم تعد سارية|n'est plus en vigueur)", re.I)
MIN_QUOTE_CHARS = 12         # shorter «…» are labels or single words, not quotations worth checking


def _norm(s: str) -> str:
    """Whitespace, quote marks and tatweel/diacritics folded, so line breaks in the source do not fail a quote."""
    s = re.sub(r"[ً-ْـ]", "", s or "")
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip().lower()


TRAILING_TAGS_RX = re.compile(r"([.!?؟؛])((?:\s*\[S\d+(?:-R)?\])+)")


normalize_text = _norm      # public name, for feature code comparing texts the same way


def sentences(answer: str) -> list[str]:
    """Sentences of a generated text. Tags written after the full stop («… droit. [S1] Ensuite») are moved
    before it, so they stay with the sentence they support."""
    text = TRAILING_TAGS_RX.sub(lambda m: m.group(2) + m.group(1), answer or "")
    return [s.strip() for s in SENTENCE_RX.split(text) if s and s.strip()]


def cited_sentences(answer: str) -> list[tuple[str, list[str]]]:
    """(sentence, its tags) for every sentence that cites at least one source."""
    out = []
    for s in sentences(answer):
        tags = list(dict.fromkeys(TAG_RX.findall(s)))
        if tags:
            out.append((s, tags))
    return out


def quote_issues(answer: str, pool, material: str | None = None) -> list[dict]:
    """A «quote» in a sentence that cites sources must appear verbatim in one of those sources (any legitimate
    wording: published, amended, replacement), or in the user's own material (a quoted contract clause)."""
    issues = []
    mat = _norm(material) if material else ""
    for sent, tags in cited_sentences(answer):
        for q in QUOTE_RX.findall(sent):
            nq = _norm(q).strip(" .…")
            if len(nq) < MIN_QUOTE_CHARS or (mat and nq in mat):
                continue
            if not any(nq in _norm(t) for tag in tags for t in pool.source_texts(tag)):
                issues.append({"kind": "quote_mismatch", "tag": tags[0],
                               "detail": f"«{q[:120]}» is not verbatim in {', '.join(tags)}"})
    return issues


def repealed_issues(answer: str, pool) -> list[dict]:
    """A sentence citing a repealed article (Sx) as if it were the law: no mention of the repeal and no citation
    of its replacement (Sx-R)."""
    issues = []
    for sent, tags in cited_sentences(answer):
        for tag in tags:
            if tag.endswith("-R"):
                continue
            a = pool.applicable(tag)
            if a is None or not a.historical:
                continue
            if f"{tag}-R" in tags or REPEAL_WORDS.search(sent):
                continue
            issues.append({"kind": "repealed_as_current", "tag": tag,
                           "detail": a.note + (f"; cite [{a.tag}] for the law in force" if a.tag != tag else "")})
    return issues


def tag_issues(answer: str, pool, refused: bool = False) -> list[dict]:
    """Unknown tags, and a non-refused answer with no citation at all."""
    chk = check(answer, pool.sources)
    issues = [{"kind": "unknown_tag", "tag": t, "detail": f"[{t}] is not one of the sources"} for t in chk["unknown"]]
    if chk["uncited_answer"] and not refused and pool.sources:
        issues.append({"kind": "no_citation", "tag": None, "detail": "the answer cites no source"})
    return issues


def fallback_answer(sources, lang: str) -> str:
    """When the LLM is unavailable or out of time: the closest texts with their status, quoted."""
    t = T[lang]
    lines = [t["fallback_title"], "", t["fallback_note"], ""]
    for tag, ev, cv in rows(sources):
        lines.append(f"- **[{tag}] {ev['citation']}** ({t[cv['state']]}): «{ev['quote'][:400]}»")
    return "\n".join(lines)
