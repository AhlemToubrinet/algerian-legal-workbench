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

from ..shared.passages import (ART_SEP_RX, DATE_RX, GAZETTE_RX, INTERNAL_TAG_RX,  # noqa: F401 (re-exported)
                               _with_replacements, journal, passage, passage_id, short_ref)
from ..sources import SourcePool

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


def _claim_text(c: dict) -> str:
    """The claim as the reader sees it: the answer's tags (S1, S1-R) only mean something inside the workflow."""
    text = INTERNAL_TAG_RX.sub("", c.get("text", "")).strip()
    q = (c.get("quote") or "").strip()
    if q and q not in text:
        text = f"{text.rstrip('.')} : «{q}»"
    return text
