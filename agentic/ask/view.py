"""The Ask answer as the web interface expects it (docs/api-contract.md, POST /ask). No model, no database.

    {"refused": false, "summary": "...",
     "details": [{"text": "...", "passage_id": "<part id>"}],
     "passages": {"<part id>": {"ref": "Décret exécutif n° 22-298 · Art. 4", "text": "...", "url": "<pdf#page>",
                                "journal": "Journal officiel n° 60 · 2022 · page 7",
                                "state": "in_force|amended|repealed", "tag": "S1"}}}

- summary = the conclusion claim; details = the rules and the application claims, each pointing to the article
  of its first cited source (the interface shows one reference per detail);
- passage ids are the database part ids (stable: GET /passages/{id} can open them later), not the S1 tags,
  which only mean something inside one answer;
- a passage's text is the wording in force (the amended one if amended; for a repealed article, what it said,
  with «abrogé» in its reference, and its replacement is listed too); `url` is the gazette PDF at the page;
- no answer from the model (out of time, model down): the closest sources, with the fallback note as summary;
- a refusal, or nothing to show: {"refused": true}.
"""
from __future__ import annotations

import re
from typing import Any

from rag.labels import T

from ..sources import SourcePool

DATE_RX = re.compile(r"\s+(?:مؤرخ في|du)\s+\d{4}-\d{2}-\d{2}")
ART_SEP_RX = re.compile(r"\s*[،,]\s*(?=(?:المادّ?ة|Art\.?|Article)\b)")


def short_ref(citation: str) -> str:
    """«Décret exécutif n° 22-298 du 2022-09-08, Art. 7» -> «Décret exécutif n° 22-298 · Art. 7».
    The date is kept when the text has no number («Arrêté du 2022-09-28»)."""
    ref = citation or ""
    if re.search(r"(?:رقم|n°)\s*\S", ref):
        ref = DATE_RX.sub("", ref)
    return ART_SEP_RX.sub(" · ", ref).strip()


GAZETTE_RX = re.compile(r"/(\d{4})/[AF]\d{4}0*(\d+)\.pdf(?:#page=(\d+))?", re.I)


def journal(url: str | None, lang: str) -> str | None:
    """«…/jo-francais/2022/F2022060.pdf#page=7» -> «Journal officiel n° 60 · 2022 · page 7» (the proof's caption)."""
    m = GAZETTE_RX.search(url or "")
    if not m:
        return None
    year, issue, page = m.groups()
    if lang == "ar":
        return f"الجريدة الرسمية عدد {issue} · {year}" + (f" · ص {page}" if page else "")
    return f"Journal officiel n° {issue} · {year}" + (f" · page {page}" if page else "")


def passage_id(ev: dict) -> str:
    return str((ev.get("part_id") or "").split(",")[0] or ev.get("chunk_id") or ev.get("citation"))


def passage(pool: SourcePool, tag: str, lang: str) -> tuple[str, dict] | None:
    """(id, {ref, text, url, state, tag}) for one tag of the pool."""
    ev, a = pool.evidence_for(tag), pool.applicable(tag)
    if ev is None or a is None:
        return None
    state = a.state
    if tag.endswith("-R"):
        text = a.text or ev.get("quote", "")
    else:                                   # a repealed article: what it said (its replacement is listed too)
        text = ev.get("quote", "") if a.historical else (a.text or ev.get("quote", ""))
    ref = short_ref(ev.get("citation", ""))
    if state in ("amended", "repealed"):
        ref += f" · {T[lang][state]}"
    url = ev.get("page_url")
    return passage_id(ev), {"ref": ref, "text": text, "url": url, "journal": journal(url, lang), "state": state,
                            "tag": tag}


def _with_replacements(pool: SourcePool, tags: list[str]) -> list[str]:
    out = []
    valid = pool.valid_tags()
    for t in tags:
        for x in (t, f"{t}-R"):
            if x in valid and x not in out and (x == t or not t.endswith("-R")):
                out.append(x)
    return out


def build(pool: SourcePool | None, lang: str, refused: bool, answer: dict | None, fallback: bool) -> dict[str, Any]:
    lang = lang if lang in ("ar", "fr") else "fr"
    if refused or pool is None or not len(pool):
        return {"refused": True}
    passages: dict[str, dict] = {}
    by_tag: dict[str, str] = {}

    def add(tag: str) -> str | None:
        if tag in by_tag:
            return by_tag[tag]
        p = passage(pool, tag, lang)
        if p is None:
            return None
        pid, data = p
        passages.setdefault(pid, data)
        by_tag[tag] = pid
        return pid

    details = []
    if answer and not fallback:
        claims = ([answer["conclusion"]] if answer.get("conclusion") else []) + answer.get("rules", []) + \
            answer.get("application", [])
        cited = [t for c in claims for t in c.get("tags", [])]
        for t in _with_replacements(pool, list(dict.fromkeys(cited))):
            add(t)
        for c in answer.get("rules", []) + answer.get("application", []):
            pid = next((by_tag[t] for t in c.get("tags", []) if t in by_tag), None)
            if pid and c.get("text", "").strip():
                details.append({"text": _claim_text(c), "passage_id": pid})
        conclusion = answer.get("conclusion")
        summary = _claim_text({"text": conclusion.get("text", "")}) if conclusion else ""
        if not details and conclusion:                    # the interface needs one detail with a reference
            pid = next((by_tag[t] for t in conclusion.get("tags", []) if t in by_tag), None)
            if pid:
                details.append({"text": summary, "passage_id": pid})
        if not summary and details:
            from .claims import HEADINGS
            summary = HEADINGS[lang]["no_conclusion"]
    else:                                                 # no answer: the closest sources, honestly labelled
        summary = T[lang]["fallback_note"]
        for s in pool.sources:
            for t in _with_replacements(pool, [s["tag"]]):
                pid = add(t)
                if pid:
                    details.append({"text": passages[pid]["ref"], "passage_id": pid})
    if not details:
        return {"refused": True}
    return {"refused": False, "summary": summary, "details": details, "passages": passages,
            "fallback": bool(fallback or not answer)}


INTERNAL_TAG_RX = re.compile(r"\s*\((?:cites?|sources?|المصدر|المصادر)\s*:\s*[^)]*\)|\s*\[S\d+(?:-R)?\]", re.I)


def _claim_text(c: dict) -> str:
    """The claim as the reader sees it: the answer's tags (S1, S1-R) only mean something inside the workflow."""
    text = INTERNAL_TAG_RX.sub("", c.get("text", "")).strip()
    q = (c.get("quote") or "").strip()
    if q and q not in text:
        text = f"{text.rstrip('.')} : «{q}»"
    return text
