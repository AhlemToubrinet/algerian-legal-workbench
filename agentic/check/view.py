"""The Check result as the web interface expects it (docs/api-contract.md, POST /check). No model, no database.

    {"refused": false, "summary": "...", "lang": "fr", "fallback": false,
     "stats": {"clauses": 12, "ok": 3, "bad": 2, "missing": 1, "verify": 2, "neutral": 4},
     "clauses": [{"n": "Article 3", "text": "...", "status": "ok|bad|missing|verify|neutral", "findings": [0]}],
     "findings": [{"type": "illegal|missing|verify|ok", "title": "...", "requirement": "...", "desc": "...",
                   "fix": "...", "fix_text": "...", "quote": "...", "clause_index": 2,
                   "ref": "...", "passage_id": "...", "refs": [{"ref": "...", "passage_id": "..."}]}],
     "passages": {"<part id>": {"ref", "text", "url", "journal", "state", "tag"}},
     "recommendations": ["..."],
     "revision": {"title", "markdown", "refined", "applied", "changes", "notes", "file"} | null}

- clause statuses follow the worst finding on the clause (illegal > missing > to verify > compliant); a clause
  with no finding (title, parties, signatures) is "neutral";
- a finding on a clause that is not in the document (label "missing", no clause id) becomes a dashed clause at
  the end of the document, so every missing point has a place in the document view;
- passage ids are the database part ids, as in Ask (agentic/ask/view.py); the S1 tags never reach the reader;
- `revision.file` is the corrected .docx name in outputs/documents/ (served by GET /files/{name}).
"""
from __future__ import annotations

import re
from typing import Any

from ..shared.passages import INTERNAL_TAG_RX, _with_replacements, passage
from ..sources import SourcePool

TYPE = {"non_compliant": "illegal", "missing": "missing", "to_verify": "verify", "compliant": "ok"}
STATUS = {"illegal": "bad", "missing": "missing", "verify": "verify", "ok": "ok"}
RANK = {"bad": 4, "missing": 3, "verify": 2, "ok": 1, "neutral": 0}
HEADING_RX = re.compile(r"^\s*((?:المادّ?ة|البند|الفقرة|الشرط)\s+\S+|(?:article|art\.?|clause)\s*\S+)\s*[:.\-–]?\s*",
                        re.I)
TITLE = {"fr": {"illegal": "Contraire à la loi", "missing": "Il manque quelque chose", "verify": "À vérifier",
                "ok": "Conforme", "added": "Clause à ajouter", "clause": "Clause"},
         "ar": {"illegal": "مخالف للقانون", "missing": "ينقص شيء", "verify": "يتطلب التحقق", "ok": "مطابق",
                "added": "بند يجب إضافته", "clause": "بند"}}


def clean(text: str) -> str:
    """The text as the reader sees it: no S1 / S1-R tags."""
    return INTERNAL_TAG_RX.sub("", text or "").strip()


def split_heading(text: str) -> tuple[str, str]:
    """«Article 3\\nRémunération. ...» -> («Article 3», «Rémunération. ...»). No marker: ("", text)."""
    t = (text or "").strip()
    first, _, rest = t.partition("\n")
    m = HEADING_RX.match(first)
    if not m:
        return "", t
    tail = first[m.end():].strip()
    return m.group(1).strip(), "\n".join(x for x in (tail, rest.strip()) if x)


def build(pool: SourcePool | None, lang: str, refused: bool, clauses: list[dict], findings: list[dict],
          summary: str = "", recommendations: list[str] | None = None, revision: dict | None = None,
          files: list[dict] | None = None, fallback: bool = False, message: str = "") -> dict[str, Any]:
    lang = lang if lang in ("ar", "fr") else "fr"
    tl = TITLE[lang]
    if refused:
        return {"refused": True, "lang": lang, "message": clean(message)}

    passages: dict[str, dict] = {}
    by_tag: dict[str, str] = {}

    def add(tag: str) -> str | None:
        if pool is None:
            return None
        if tag not in by_tag:
            p = passage(pool, tag, lang)
            if p is None:
                return None
            passages.setdefault(p[0], p[1])
            by_tag[tag] = p[0]
        return by_tag[tag]

    view_clauses = []
    index = {}
    for i, c in enumerate(clauses):
        n, body = split_heading(c.get("text", ""))
        view_clauses.append({"n": n or f"{tl['clause']} {i + 1}", "text": body or c.get("text", ""),
                             "status": "neutral", "findings": []})
        index[c.get("id")] = i

    view_findings = []
    for f in findings:
        ftype = TYPE.get(f.get("label"), "verify")
        tags = _with_replacements(pool, list(f.get("tags") or [])) if pool is not None else []
        refs = []
        for t in tags:
            pid = add(t)
            if pid and all(r["passage_id"] != pid for r in refs):
                refs.append({"ref": passages[pid]["ref"], "passage_id": pid})
        ci = index.get(f.get("clause_id"))
        if ci is None and ftype in ("missing", "illegal") and not f.get("clause_text"):
            ci = len(view_clauses)                          # a clause the document lacks: shown at the end
            view_clauses.append({"n": tl["added"], "text": None, "status": "missing", "findings": []})
        fi = len(view_findings)
        clause_name = view_clauses[ci]["n"] if ci is not None else tl["added"]
        view_findings.append({
            "type": ftype, "title": f"{clause_name} · {tl[ftype]}",
            "requirement": clean(f.get("requirement", "")), "desc": clean(f.get("explanation", "")),
            "fix": clean(f.get("suggestion", "")), "fix_text": clean(f.get("suggestion", "")),
            "quote": (f.get("clause_text") or "").strip(), "clause_index": ci,
            "ref": refs[0]["ref"] if refs else "", "passage_id": refs[0]["passage_id"] if refs else None,
            "refs": refs,
        })
        if ci is not None:
            vc = view_clauses[ci]
            vc["findings"].append(fi)
            st = STATUS[ftype]
            if RANK[st] > RANK[vc["status"]]:
                vc["status"] = st

    stats = {"clauses": sum(1 for c in view_clauses if c["text"] is not None)}
    for k in ("ok", "bad", "missing", "verify", "neutral"):
        stats[k] = sum(1 for c in view_clauses if c["status"] == k)
    stats["findings"] = {t: sum(1 for f in view_findings if f["type"] == t) for t in TYPE.values()}

    rev = None
    if revision and revision.get("markdown"):
        docx = next((x.get("filename") for x in (files or []) if x.get("filename")), None)
        rev = {"title": revision.get("title", ""), "markdown": clean(revision["markdown"]),
               "refined": bool(revision.get("refined")), "applied": revision.get("applied", 0),
               "changes": [clean(x) for x in revision.get("changes") or [] if x.strip()],
               "notes": [clean(x) for x in revision.get("notes") or [] if x.strip()], "file": docx}

    return {"refused": False, "lang": lang, "fallback": bool(fallback), "message": clean(message),
            "summary": clean(summary), "stats": stats, "clauses": view_clauses, "findings": view_findings,
            "passages": passages, "recommendations": [clean(r) for r in recommendations or [] if r.strip()],
            "revision": rev}
