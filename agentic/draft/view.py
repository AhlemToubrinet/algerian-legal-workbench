"""The draft as the web interface expects it (docs/api-contract.md, POST /draft). No model, no database write.

    {"refused": false, "lang": "fr", "route": "tool|prose_fallback|sources_only", "title": "...",
     "articles": [{"label": "Terrain et mode d'octroi", "text": "... [À COMPLÉTER : zone] ...",
                   "ref": "Loi n° 23-17 · Art. 12", "passage_id": "<part id>"}],
     "passages": {"<part id>": {"ref", "text", "url", "journal", "state", "tag"}},
     "missing": ["[À COMPLÉTER : zone] — non mentionné dans le brief", ...], "warning": "..."}

Both routes write the same layout (render.HEADINGS; the prose route follows SYSTEM_DRAFT), so one parser serves
both: the draft section (## Projet / ## المسودة) is cut into articles at its ### headings (at ## headings when it has
none). An article's text loses the internal tags ([S1], [S2-R]: they only mean something inside one run); its
first resolvable tag becomes its reference, a database part id like the Ask view's. [À COMPLÉTER : x] / [يُستكمل: x]
stay: the interface shows bracketed text as "to complete".
A refusal or a failed run: {"refused": true, "message": "...", "articles": []} (articles is always a list: the
interface reads it without checking).
"""
from __future__ import annotations

import re
from typing import Any

from ..shared.passages import passage
from .render import HEADINGS

_TAG = re.compile(r"\[(S\d+(?:-R)?)\](?:\([^)]*\))?")          # «[S1]» or the linked «[S1](https://…)»
_HEAD = re.compile(r"^(#{2,3})\s+(.*\S)\s*$")
_BOLD_TITLE = re.compile(r"^\*\*(.+?)\*\*\s*$")
# A bold line that names an article («**ARTICLE 1 : Objet**», «**Article 2 - Durée**», «**المادة 3: ...**»): the
# model often writes the articles like this instead of ### headings, so it starts a new article too.
_ARTICLE = re.compile(r"^(?:article|art\.|المادة|مادة)\s*\S+", re.IGNORECASE)
_OTHER_SECTIONS = {h for lang in HEADINGS.values() for k, h in lang.items() if k != "draft"} | {
    "## Sources", "## المصادر"}


def _sections(markdown: str) -> list[tuple[str, list[str]]]:
    """[(## heading, lines under it)] in order; text before the first ## heading goes under ""."""
    out: list[tuple[str, list[str]]] = [("", [])]
    for line in (markdown or "").splitlines():
        m = _HEAD.match(line)
        if m and m.group(1) == "##":
            out.append((f"## {m.group(2)}", []))
        else:
            out[-1][1].append(line)
    return out


def _clean(text: str) -> str:
    text = _TAG.sub("", text)
    text = text.replace("**", "")              # bold markers: the interface shows plain text
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" +([.,،؛])", r"\1", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _blocks(lines: list[str]) -> tuple[str, list[tuple[str, str]]]:
    """(document title, [(label, raw text)]) from the draft section's lines, cut at ### headings."""
    title, blocks, label, buf = "", [], None, []
    for line in lines:
        m = _HEAD.match(line)
        if m and m.group(1) == "###":
            if label is not None or "".join(buf).strip():
                blocks.append((label or "", "\n".join(buf)))
            label, buf = m.group(2), []
            continue
        b = _BOLD_TITLE.match(line.strip())
        if b and _ARTICLE.match(b.group(1).strip()):
            if label is not None or "".join(buf).strip():
                blocks.append((label or "", "\n".join(buf)))
            label, buf = b.group(1).strip().rstrip(":").strip(), []
            continue
        if b and not title and label is None and not "".join(buf).strip():
            title = b.group(1)
            continue
        buf.append(line)
    if label is not None or "".join(buf).strip():
        blocks.append((label or "", "\n".join(buf)))
    return title, blocks


def _items(lines: list[str]) -> list[str]:
    return [_clean(l.lstrip("-*• ").strip()) for l in lines if l.strip().startswith(("-", "*", "•"))]


def build(pool, lang: str, markdown: str, *, refused: bool = False, message: str = "", route: str = "",
          title: str = "") -> dict[str, Any]:
    """The interface's draft view. `markdown`: the draft before finalize linked it (tags still «[Sx]»)."""
    lang = lang if lang in ("ar", "fr") else "fr"
    if refused or not (markdown or "").strip():
        return {"refused": True, "message": _clean(message or markdown or ""), "articles": []}
    sections = _sections(markdown)
    draft_head = HEADINGS[lang]["draft"]
    draft = next((ls for h, ls in sections if h in (HEADINGS["fr"]["draft"], HEADINGS["ar"]["draft"])), None)
    if draft is not None:
        doc_title, blocks = _blocks(draft)
    else:                       # no «## Projet»: every ## section that is not basis / todo / warning is an article
        doc_title, blocks = "", [(h[3:], "\n".join(ls)) for h, ls in sections
                                 if h not in _OTHER_SECTIONS and h != draft_head and "".join(ls).strip()]
    passages: dict[str, dict] = {}
    by_tag: dict[str, str | None] = {}

    def pid_for(tag: str) -> str | None:
        if tag not in by_tag:
            p = passage(pool, tag, lang) if pool is not None else None
            by_tag[tag] = None
            if p is not None:
                passages.setdefault(p[0], p[1])
                by_tag[tag] = p[0]
        return by_tag[tag]

    articles = []
    for label, raw in blocks:
        text = _clean(raw)
        if not text:
            continue
        pid = next((pid_for(t) for t in _TAG.findall(raw) if pid_for(t)), None)
        articles.append({"label": label, "text": text, "ref": passages[pid]["ref"] if pid else "",
                         "passage_id": pid})
    todo = next((ls for h, ls in sections if h in (HEADINGS["fr"]["todo"], HEADINGS["ar"]["todo"])), [])
    warning = next((_clean("\n".join(ls)) for h, ls in sections
                    if h in (HEADINGS["fr"]["warning"], HEADINGS["ar"]["warning"])), "")
    if not articles:
        return {"refused": True, "message": _clean(markdown), "articles": []}
    return {"refused": False, "lang": lang, "route": route, "title": title or doc_title, "articles": articles,
            "passages": passages, "missing": _items(todo), "warning": warning}


def from_state(state, result: dict) -> dict[str, Any]:
    """The view of a finished draft run (tool route, prose fallback or sources only)."""
    route = (state.artifacts.get("draft_route") or {}).get("route", "")
    plan = state.artifacts.get("document_plan") or {}
    markdown = state.artifacts.get("rendered") if route == "tool" else None
    return build(state.pool, result.get("lang") or state.lang or "fr", markdown or result.get("answer", ""),
                 refused=bool(result.get("refused")), message=result.get("answer", ""), route=route,
                 title=plan.get("title", ""))
