"""Passages of the source pool as the web interface shows them (Ask and Check views). No model, no database.

short_ref / journal / passage_id / passage / with_replacements: one source tag -> {ref, text, url, journal, state}.
INTERNAL_TAG_RX: the workflow's S1 / S1-R tags, removed before any text reaches the reader.
"""
from __future__ import annotations

import re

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


with_replacements = _with_replacements

INTERNAL_TAG_RX = re.compile(r"\s*\((?:cites?|sources?|المصدر|المصادر)\s*:\s*[^)]*\)|\s*\[S\d+(?:-R)?\]", re.I)
