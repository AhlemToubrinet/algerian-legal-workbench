"""Make each retrieved article legally complete, from SQLite (using the ids stored in Chroma):

  - is it still the law?  amendments of THIS article (oldest -> newest) with the new wording and the
    amending article itself; the version in force; if repealed, the article that replaced it
    (and that one's own amendments, up to 2 hops)
  - the text around it: annexes, legal basis (visas), signers, authority, page link, twin

`ContextBuilder.build(question)` returns the sources, each with a text block ready for the prompt.
"""
from __future__ import annotations

import re

from .labels import T
from .retriever import LABELS, clean

LABEL_RX = {"ar": re.compile(r"[”“\"«]?\s*المادّ?ة\s+(\d+(?:\s*مكرّ?ر(?:\s*\d+)?)?)\s*[:：]"),
            "fr": re.compile(r"[«\"“]?\s*Art(?:icle)?\.?\s*(\d+(?:\s*(?:bis|ter|quater))?)\s*\.?\s*[—–\-]", re.I)}


def lang_of(text_id: str) -> str:
    return text_id.split("-")[0]


def wording_for(new_wording: str | None, article_no: str | None, lang: str) -> str | None:
    """«المادة 7 : … المادة 14 : … المادة 20 : …» -> only the part about article 7."""
    if not new_wording or not article_no:
        return new_wording
    marks = list(LABEL_RX[lang].finditer(new_wording))
    if len(marks) < 2:
        return new_wording
    norm = lambda x: re.sub(r"\s*(مكرّ?ر|bis)\s*", "bis", x).replace(" ", "").lower()
    for i, m in enumerate(marks):
        if norm(m.group(1)) == norm(article_no):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(new_wording)
            return new_wording[m.start():end].strip()
    return new_wording


class ContextBuilder:
    def __init__(self, searcher, settings):
        self.S = searcher
        self.db = searcher.db
        self.cfg = settings

    # ------------------------------------------------------------ small lookups
    def text_row(self, text_id):
        return self.db.execute("SELECT * FROM texts WHERE text_id=?", (text_id,)).fetchone()

    def cite_text(self, text_id) -> str:
        """«مرسوم تنفيذي رقم 24-111 مؤرخ في 2024-03-13» / «Décret exécutif n° 24-111 du 2024-03-13»"""
        t = self.text_row(text_id)
        if t is None:
            return text_id
        lang = t["lang"]
        label = t["type_label"] or LABELS[lang].get(t["type_code"] or "", t["type_code"] or "")
        if lang == "ar":
            return " ".join(x for x in [label, t["number"] and f"رقم {t['number']}",
                                        t["signed_date"] and f"مؤرخ في {t['signed_date']}"] if x)
        return " ".join(x for x in [label, t["number"] and f"n° {t['number']}",
                                    t["signed_date"] and f"du {t['signed_date']}"] if x)

    def page_link(self, text_id, page=None):
        t = self.text_row(text_id)
        if t is None or not t["page_url"]:
            return None
        return re.sub(r"#page=\d+", f"#page={page or t['page_start'] or 1}", t["page_url"])

    def authority(self, text_id):
        r = self.db.execute("""SELECT a.name FROM text_authorities ta JOIN authorities a USING(authority_id)
                               WHERE ta.text_id=? ORDER BY ta.role='authority' DESC LIMIT 1""", (text_id,)).fetchone()
        return r[0] if r else None

    def articles_of(self, text_id, numbers, max_chars=2500):
        """The amending articles themselves («المادة 3 : تعدل أحكام المادة 7 … وتحرر كما يأتي…»)."""
        out = []
        for no in list(dict.fromkeys(numbers))[:3]:
            p = self.db.execute("SELECT label, content, page FROM parts WHERE text_id=? AND kind='article' "
                                "AND article_no=?", (text_id, no)).fetchone()
            if p:
                out.append({"label": p["label"], "text": clean(p["content"])[:max_chars],
                            "page_url": self.page_link(text_id, p["page"])})
        return out

    def annexes(self, text_id):
        rows = self.db.execute("SELECT content, page FROM parts WHERE text_id=? AND kind IN ('annex','table') "
                               "ORDER BY ord", (text_id,)).fetchall()
        if not rows:
            return None
        body, pages = "", []
        for r in rows:
            if r["page"] and r["page"] not in pages:
                pages.append(r["page"])
            body += clean(r["content"]) + "\n"
        n = self.cfg.annex_chars
        return {"text": body[:n], "truncated": len(body) > n, "parts": len(rows), "pages": pages,
                "page_url": self.page_link(text_id, pages[0] if pages else None)}

    def visas(self, text_id):
        rows = self.db.execute("SELECT content FROM parts WHERE text_id=? AND kind='visa' ORDER BY ord",
                               (text_id,)).fetchall()
        return [clean(r[0])[:260] for r in rows[:self.cfg.max_visas]], len(rows)

    def signers(self, text_id):
        return [(r["role"], r["name"]) for r in
                self.db.execute("SELECT role, name FROM signatories WHERE text_id=? ORDER BY ord", (text_id,))]

    def text_info(self, text_id) -> dict:
        t = self.text_row(text_id)
        v, n_v = self.visas(text_id)
        twin = self.text_row(t["twin_text_id"]) if t and t["twin_text_id"] else None
        return {"text_id": text_id, "citation": self.cite_text(text_id),
                "subject": clean(t["summary"] or "") if t else "", "authority": self.authority(text_id),
                "section": t["section"] if t else None, "page_url": self.page_link(text_id),
                "visas": v, "visas_total": n_v, "annexes": self.annexes(text_id), "signers": self.signers(text_id),
                "twin": {"text_id": twin["text_id"], "citation": self.cite_text(twin["text_id"]),
                         "page_url": twin["page_url"]} if twin else None}

    # ------------------------------------------------------------ the key step
    def current_version(self, ev: dict, depth: int = 0) -> dict:
        """Is this article still the law, and what does it say today?"""
        st = ev["status"]
        lang = lang_of(ev["text_id"])
        history, related, elsewhere = [], [], []
        for c in st["changes"]:
            item = {"by": c["by"], "citation": self.cite_text(c["by"]), "date": c["date"], "relation": c["relation"],
                    "scope": c["scope"], "articles": c["articles"],
                    "new_wording": wording_for(c["new_wording"], ev.get("article_no"), lang),
                    "amending_articles": self.articles_of(c["by"], c["by_articles"]) if c["scope"] != "other" else []}
            if c["scope"] in ("this_article", "text"):
                history.append(item)
            elif c["scope"] == "unspecified":
                related.append(item)          # e.g. «adds an article 4 bis to the text»
            else:
                elsewhere.append(item)        # other articles of the same text were changed
        current, current_from = ev["quote"], None
        for h in history:                     # status() lists changes oldest -> newest
            if h["relation"] in ("amends", "completes") and h["scope"] == "this_article" and h["new_wording"]:
                current, current_from = h["new_wording"], h["citation"]
        replacement = None
        if st["state"] == "repealed" and depth < 2:
            rb = ev.get("replaced_by")
            if rb is None:
                by = [c["by"] for c in st["changes"] if c["relation"] == "repeals"]
                h = self.S.replacement(ev["quote"], by)
                rb = self.S.evidence(h, with_twin=False) if h else None
            if rb:
                replacement = {"ev": rb, "cv": self.current_version(rb, depth + 1), "info": self.text_info(rb["text_id"])}
        return {"state": st["state"], "text_changed": st["text_changed"], "history": history, "related": related,
                "elsewhere": elsewhere, "current_text": current, "current_from": current_from,
                "replacement": replacement}

    # ------------------------------------------------------------ text blocks for the prompt
    def _fmt_text_info(self, info, t, lines, seen, tag):
        if info["text_id"] in seen:
            lines.append(f"{t['see_above']} [{seen[info['text_id']]}].")
            return
        seen[info["text_id"]] = tag
        if info["visas"]:
            lines.append(f"{t['visas']} ({len(info['visas'])} {t['of']} {info['visas_total']}):")
            lines += [f"  - {v}" for v in info["visas"]]
        a = info["annexes"]
        if a:
            lines.append(f"{t['annexes']} ({a['parts']} parts, p. {', '.join(map(str, a['pages'][:6]))}) — {a['page_url']}:")
            lines.append("  " + a["text"].replace("\n", "\n  ") + (f"\n  {t['truncated']}" if a["truncated"] else ""))
        else:
            lines.append(f"{t['annexes']}: {t['no_annex']}")
        if info["signers"]:
            lines.append(f"{t['signers']}: " + "; ".join(f"{r} {n}".strip() if r else n for r, n in info["signers"]))
        if info["twin"]:
            lines.append(f"{t['twin']}: {info['twin']['citation']} — {info['twin']['page_url']}")

    @staticmethod
    def _fmt_change(h, t, lines):
        lines.append(f"  - {h['date']}: {h['citation']} {t['rel'][h['relation']]} {t['scope'][h['scope']]}"
                     + (f" ({', '.join(h['articles'][:8])})" if h["scope"] == "other" and h["articles"] else ""))
        if h["new_wording"]:
            lines.append(f"    {t['new_wording']}: «{h['new_wording'][:2000]}»")
        for a in h["amending_articles"]:
            lines.append(f"    {t['amending_article']} ({a['label']}, {a['page_url']}): «{a['text'][:1500]}»")

    def format_source(self, tag, ev, cv, info, lang, seen) -> str:
        t = T[lang]
        state = t[cv["state"]] + (f" ({t['text_changed']})" if cv["state"] == "in_force" and cv["text_changed"] else "")
        lines = [f"[{tag}] {ev['citation']}",
                 f"{t['subject']}: {info['subject']}",
                 f"{t['authority']}: {info['authority'] or '-'} | {t['section']}: {info['section'] or '-'}",
                 f"{t['status']}: {state}",
                 f"{t['page']}: {ev['page_url']}",
                 f"{t['original']}:", f"«{ev['quote'][:4000]}»"]
        if cv["history"]:
            lines.append(t["history"] + ":")
            for h in cv["history"]:
                self._fmt_change(h, t, lines)
        if cv["current_from"]:
            head = t["last_before_repeal"] if cv["state"] == "repealed" else t["current"]
            lines.append(f"{head} ({t['from']} {cv['current_from']}):\n«{cv['current_text'][:4000]}»")
        elif cv["state"] != "repealed":
            lines.append(t["current_same"])
        if cv["related"]:
            lines.append(t["related"] + ":")
            for h in cv["related"]:
                self._fmt_change(h, t, lines)
        if cv["elsewhere"]:
            lines.append(t["elsewhere"] + ": " + "; ".join(
                f"{h['citation']} {t['rel'][h['relation']]} ({', '.join(h['articles'][:8])})" for h in cv["elsewhere"]))
        if cv["state"] == "repealed":
            r = cv["replacement"]
            if r:
                rtag = f"{tag}-R"
                lines.append(f"\n[{rtag}] {t['replacement']}: {r['ev']['citation']}")
                lines.append(f"{t['subject']}: {r['info']['subject']}")
                lines.append(f"{t['status']}: {t[r['cv']['state']]} | {t['page']}: {r['ev']['page_url']}")
                lines.append(f"«{r['ev']['quote'][:4000]}»")
                for h in r["cv"]["history"]:
                    self._fmt_change(h, t, lines)
                if r["cv"]["current_from"]:
                    lines.append(f"{t['current']} ({t['from']} {r['cv']['current_from']}):\n«{r['cv']['current_text'][:4000]}»")
                self._fmt_text_info(r["info"], t, lines, seen, rtag)
            else:
                lines.append(t["no_replacement"])
        self._fmt_text_info(info, t, lines, seen, tag)
        return "\n".join(lines)

    # ------------------------------------------------------------ entry
    def retrieve(self, question, n=None, lang=None) -> dict:
        n = n or self.cfg.n_sources
        return self.S.search(question, lang=lang or None, k=max(n, self.cfg.k_retrieve))

    def complete(self, evidences: list[dict], lang: str) -> list[dict]:
        """Make each evidence legally complete and tag it S1, S2, … (one block per source)."""
        sources, seen = [], {}
        for i, ev in enumerate(evidences, 1):
            tag = f"S{i}"
            cv = self.current_version(ev)
            info = self.text_info(ev["text_id"])
            sources.append({"tag": tag, "ev": ev, "cv": cv, "info": info,
                            "block": self.format_source(tag, ev, cv, info, lang, seen)})
        return sources

    def build(self, question, n=None, lang=None):
        """Retrieve, then make each of the top n results legally complete. -> (sources, retrieval result)"""
        n = n or self.cfg.n_sources
        res = self.retrieve(question, n=n, lang=lang)
        return self.complete(res["results"][:n], res["lang"]), res

    @staticmethod
    def summary(sources) -> list[str]:
        """One line per source, for logs."""
        out = []
        for s in sources:
            ev, cv = s["ev"], s["cv"]
            extra = ""
            if cv["current_from"] and cv["state"] != "repealed":
                extra = f" -> in force as amended by {cv['current_from']}"
            if cv["state"] == "repealed":
                extra = (f" -> REPLACED BY {cv['replacement']['ev']['citation']}" if cv["replacement"]
                         else " -> REPEALED (no replacement article found)")
            a = s["info"]["annexes"]
            out.append(f"[{s['tag']}] {ev['citation']} ({cv['state']}){extra} p={ev['prob']} | "
                       f"annexes {a['parts'] if a else 0}, visas {s['info']['visas_total']}, signers {len(s['info']['signers'])}")
        return out
