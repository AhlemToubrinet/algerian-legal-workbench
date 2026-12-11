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


def fallback_answer(sources, lang: str) -> str:
    """When the LLM is unavailable or out of time: the closest texts with their status, quoted."""
    t = T[lang]
    lines = [t["fallback_title"], "", t["fallback_note"], ""]
    for tag, ev, cv in rows(sources):
        lines.append(f"- **[{tag}] {ev['citation']}** ({t[cv['state']]}): «{ev['quote'][:400]}»")
    return "\n".join(lines)
