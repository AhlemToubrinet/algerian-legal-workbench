"""
jo_search: question -> ranked evidence from the Journal Officiel.

  1. candidates   vector search (Chroma, the question's language) top k_vec
                + keyword search (SQLite FTS) top k_kw
                + exact references named in the question («22-298», «المادة 4», «art. 7»)
  2. rerank       bge-reranker-v2-m3 reads question + candidate together (raw scores kept)
  3. current law  repealed texts / articles are pushed down; the texts that repealed or
                  amended the best hits are pulled in and reranked too
  4. evidence     exact article text from SQLite, citation, page link, status of THIS article,
                  the article that replaced it (if repealed), the twin in the other language,
                  and a `confident` flag so the agent can say "nothing found"

Everything except the two models comes from jo.sqlite + the Chroma folder.
"""
from __future__ import annotations

import asyncio
import html
import inspect
import math
import os
import re
import sqlite3
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from gateway import aembed
from gateway.config import RERANK_MODEL
from .settings import normalize_device

COLLECTION = {"ar": "jo_ar", "fr": "jo_fr"}

# reranker raw scores (logits): > 0 relevant, < 0 not. Probabilities = sigmoid(raw).
CONFIDENT_PROB = 0.70        # best result at least this -> confident
MIN_PROB = 0.30              # results below this are dropped (the best one is always kept)
REPEALED_PENALTY = 2.0       # in raw-score units
COLLECTION_END = "2026-11-30" # the challenge's window ends here: later issues are never used
EXACT_BONUS = 4.0            # a text / article the question names explicitly

LABELS = {
    "ar": {"decret_presidentiel": "مرسوم رئاسي", "decret_executif": "مرسوم تنفيذي", "decret_legislatif": "مرسوم تشريعي",
           "decret": "مرسوم", "loi_organique": "قانون عضوي", "loi": "قانون", "ordonnance": "أمر",
           "arrete_interministeriel": "قرار وزاري مشترك", "arrete": "قرار", "decision_cc": "قرار المحكمة الدستورية",
           "decision": "مقرر", "decision_conjointe": "مقرر مشترك", "avis": "رأي", "reglement": "نظام",
           "convention": "اتفاقية", "proclamation": "إعلان", "deliberation": "مداولة"},
    "fr": {"decret_presidentiel": "Décret présidentiel", "decret_executif": "Décret exécutif", "decret_legislatif": "Décret législatif",
           "decret": "Décret", "loi_organique": "Loi organique", "loi": "Loi", "ordonnance": "Ordonnance",
           "arrete_interministeriel": "Arrêté interministériel", "arrete": "Arrêté", "decision_cc": "Décision de la Cour constitutionnelle",
           "decision": "Décision", "decision_conjointe": "Décision conjointe", "avis": "Avis", "reglement": "Règlement",
           "convention": "Convention", "proclamation": "Proclamation", "deliberation": "Délibération"},
}
ORDINAL_AR = {"الأولى": "1", "الأول": "1", "الثانية": "2", "الثالثة": "3", "الرابعة": "4", "الخامسة": "5"}
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
AR_MARKS = re.compile(r"[ً-ْٰـ]")

# words that only say "which text" (useless for keyword search once the text is identified)
REF_WORDS = {"ماده", "مواد", "مادتين", "مرسوم", "تنفيذي", "رئاسي", "تشريعي", "رقم", "قانون", "عضوي", "امر", "قرار",
             "وزاري", "مشترك", "مقرر", "article", "articles", "art", "decret", "executif", "presidentiel", "loi",
             "organique", "ordonnance", "arrete", "interministeriel", "decision", "1er", "premier", "bis", "n", "no"}
STOP = {"ما", "ماذا", "هي", "هو", "في", "من", "على", "الى", "عن", "او", "ان", "التي", "الذي", "تنص", "ينص", "كيف",
        "le", "la", "les", "de", "des", "du", "et", "en", "un", "une", "au", "aux", "quel", "quels", "quelle",
        "quelles", "est", "sont", "pour", "par", "que", "dit", "qu", "l", "d"}


# ---------------------------------------------------------------- text helpers
def clean(s: str) -> str:
    s = re.sub(r"</t[hd]>\s*", " | ", s or "")
    s = re.sub(r"</tr>", "\n", s)
    s = re.sub(r"<br\s*/?>", " / ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s).replace("**", "")
    s = re.sub(r"[ \t]+", " ", s)
    return re.sub(r"\s*\n\s*", "\n", s).strip()


def norm_words(q: str) -> list[str]:
    """Same normalisation as the FTS index built by jo_db (diacritics off, letters unified, prefixes cut)."""
    s = AR_MARKS.sub("", q.translate(AR_DIGITS))
    s = re.sub("[أإآٱ]", "ا", s).replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if unicodedata.category(c) != "Mn").lower()
    words = re.findall(r"\w+", s)
    return [re.sub(r"^(وال|بال|كال|فال|لل|ال|و|ب|ل|ف)(?=\w{3,})", "", w) for w in words]


def fts_terms(q: str, refs: dict | None = None) -> str:
    """Keyword query. When the question names a text, its number and the «which text» words are
    left out: they would match every «22-…» or «… 111» text and every «Article 1er»."""
    words = [w for w in norm_words(q) if len(w) > 1 and w not in STOP]
    if refs and (refs["numbers"] or refs["articles"]):
        num_parts = {p for n in refs["numbers"] for p in n.split("-")}
        words = [w for w in words if w not in REF_WORDS and w not in num_parts and not w.isdigit()]
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words))


def detect_lang(q: str) -> str:
    ar = len(re.findall(r"[؀-ۿ]", q))
    lat = len(re.findall(r"[A-Za-zÀ-ÿ]", q))
    return "ar" if ar >= lat else "fr"


def explicit_refs(q: str) -> dict:
    """Text numbers («22-298», «n° 24-111») and article numbers named in the question."""
    t = q.translate(AR_DIGITS)
    nums = [f"{a}-{b}" for a, b in re.findall(r"(?<!\d)(\d{2})\s*-\s*(\d{1,4})(?!\d)", t)]
    arts = []
    for m in re.finditer(r"(?:المادّ?ة|المادتين|المواد)\s+(الأولى|الأول|الثانية|الثالثة|الرابعة|الخامسة|\d+)(\s*مكرّ?ر)?", t):
        arts.append(ORDINAL_AR.get(m.group(1), m.group(1)) + ("bis" if m.group(2) else ""))
    for m in re.finditer(r"\b(?:article|art\.?)\s*(\d+|1er|premier)(\s*bis)?", t, re.I):
        n = m.group(1).lower()
        arts.append(("1" if n in ("1er", "premier") else n) + ("bis" if m.group(2) else ""))
    return {"numbers": list(dict.fromkeys(nums)), "articles": list(dict.fromkeys(arts))}


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-max(min(x, 50), -50)))


def _fast_fp16(torch) -> bool:
    """Half precision only where the GPU runs it fast. On GTX 16xx (no tensor cores) and older
    cards fp16 is ~5x slower than fp32 for the reranker. JO_RERANK_FP16=1 / 0 forces it."""
    forced = os.environ.get("JO_RERANK_FP16", "").strip().lower()
    if forced:
        return forced in ("1", "true", "yes")
    major, _ = torch.cuda.get_device_capability()
    return major >= 7 and "GTX 16" not in torch.cuda.get_device_name()


# ---------------------------------------------------------------- the searcher
@dataclass
class Hit:
    chunk_id: str
    doc: str
    meta: dict
    origin: set = field(default_factory=set)     # vector / keyword / exact / current-version
    vec_distance: float | None = None
    raw: float = 0.0                             # reranker raw score (logit)
    prob: float = 0.0                            # sigmoid(raw)
    score: float = 0.0                           # raw + bonuses - penalties: the final order


class Searcher:
    def __init__(self, db_path, chroma_path, device=None, rerank_model=RERANK_MODEL,
                 rerank_max_length=512, until=COLLECTION_END, replacement_shortlist=10):
        import chromadb
        import torch
        from sentence_transformers import CrossEncoder
        self.until = until                        # texts of issues published after this date are never used
        self.replacement_shortlist = replacement_shortlist
        self._scope = {}
        self.device = normalize_device(device) or ("cuda" if torch.cuda.is_available() else "cpu")
        if self.device.startswith("cuda"):
            try:
                torch.empty(1, device=self.device)
            except Exception as e:
                raise RuntimeError(
                    f"CUDA was selected ({self.device}) but PyTorch could not initialize the GPU "
                    f"(torch {torch.__version__}, CUDA runtime {torch.version.cuda}). "
                    "Check for a busy GPU and update the NVIDIA driver to a version compatible with "
                    "the installed PyTorch CUDA build; `torch.cuda.is_available()` alone is not enough."
                ) from e
        self.db = sqlite3.connect(f"file:{Path(db_path).resolve().as_posix()}?mode=ro&immutable=1", uri=True,
                                  check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.client = chromadb.PersistentClient(path=str(chroma_path))
        self.cols = {lang: self.client.get_collection(name) for lang, name in COLLECTION.items()}
        self._check_embedding_dimension()
        self.reranker = CrossEncoder(rerank_model, device=self.device, max_length=rerank_max_length)
        if self.device == "cuda" and _fast_fp16(torch):
            self.reranker.model.half()
        # raw scores: the activation argument changed name across sentence-transformers versions
        params = inspect.signature(self.reranker.predict).parameters
        self._act = next((p for p in ("activation_fn", "activation_fct") if p in params), None)
        self._identity = torch.nn.Identity()

    @classmethod
    def from_settings(cls, cfg) -> "Searcher":
        return cls(cfg.db_path, cfg.chroma_path, device=cfg.device or None,
                   rerank_max_length=cfg.rerank_max_length, replacement_shortlist=cfg.replacement_shortlist)

    def _check_embedding_dimension(self) -> None:
        """Queries are embedded by the gateway; their vectors must match the stored collections in size.
        (Same size is necessary, not sufficient: the model itself is fixed by the index build, see the README.)"""
        probe = len(asyncio.run(aembed(["probe"]))[0])
        for lang, col in self.cols.items():
            stored = col.get(limit=1, include=["embeddings"])["embeddings"]
            if len(stored) and len(stored[0]) != probe:
                raise RuntimeError(f"collection {COLLECTION[lang]} stores {len(stored[0])}-dim vectors but the "
                                   f"embedding model gives {probe}-dim: set EMBEDDING_MODEL to the model the index was built with")

    # ------------------------------------------------------------ collection window
    def issue_date(self, text_id) -> str | None:
        """Date of the issue a text was published in (the other edition's date when this one has none)."""
        r = self.db.execute("""SELECT COALESCE(i.date, i2.date) FROM texts t JOIN issues i ON i.issue_id = t.issue_id
                               LEFT JOIN issues i2 ON i2.issue_id = i.twin_issue_id WHERE t.text_id = ?""",
                            (text_id,)).fetchone()
        return r[0] if r else None

    def in_scope(self, text_id) -> bool:
        """False for texts of issues published after the collection end (30 November 2026)."""
        if not self.until:
            return True
        if text_id not in self._scope:
            d = self.issue_date(text_id)
            self._scope[text_id] = not d or d <= self.until
        return self._scope[text_id]

    # ------------------------------------------------------------ reranker
    def _scores(self, pairs) -> list[float]:
        """Raw relevance scores (logits) for (query, passage) pairs."""
        if not pairs:
            return []
        kw = {self._act: self._identity} if self._act else {}
        s = self.reranker.predict(pairs, batch_size=16, show_progress_bar=False, **kw)
        s = [float(x) for x in s]
        if not self._act:                              # old/new API without the argument: probs -> logits
            s = [math.log(min(max(p, 1e-6), 1 - 1e-6) / (1 - min(max(p, 1e-6), 1 - 1e-6))) for p in s]
        return s

    def _rerank(self, q, hits, repealed_penalty=REPEALED_PENALTY, exact_bonus=EXACT_BONUS):
        for h, raw in zip(hits, self._scores([(q, h.doc) for h in hits])):
            h.raw, h.prob = raw, sigmoid(raw)
            h.score = raw
            if h.meta.get("text_repealed") or h.meta.get("article_repealed"):
                h.score -= repealed_penalty
            if "exact" in h.origin:
                h.score += exact_bonus

    # ------------------------------------------------------------ candidates
    def _vector(self, q, lang, k, where):
        emb = asyncio.run(aembed([q]))
        r = self.cols[lang].query(query_embeddings=emb, n_results=k, where=where or None)
        return [Hit(i, d, m, {"vector"}, vec_distance=dist)
                for i, d, m, dist in zip(r["ids"][0], r["documents"][0], r["metadatas"][0], r["distances"][0])]

    def _get(self, lang, where, limit=60, origin="exact"):
        r = self.cols[lang].get(where=where, limit=limit, include=["documents", "metadatas"])
        return [Hit(i, d, m, {origin}) for i, d, m in zip(r["ids"], r["documents"], r["metadatas"])]

    def _keyword(self, q, lang, k, refs):
        """FTS over jo.sqlite passages -> the matching articles / texts in Chroma."""
        terms = fts_terms(q, refs)
        if not terms:
            return []
        rows = self.db.execute(
            "SELECT p.part_id, p.text_id, p.kind FROM passages_fts JOIN passages p ON p.rid = passages_fts.rowid "
            "WHERE passages_fts MATCH ? AND p.lang = ? AND p.kind IN ('article','paragraph','summary') "
            "ORDER BY bm25(passages_fts) LIMIT ?", (terms, lang, k)).fetchall()
        hits = []
        for r in rows:
            where = {"part_id": r["part_id"]} if r["kind"] == "article" else {"text_id": r["text_id"]}
            hits += self._get(lang, where, limit=4, origin="keyword")
        return hits

    def _exact(self, lang, refs):
        hits = []
        for num in refs["numbers"]:
            tids = [r[0] for r in self.db.execute("SELECT text_id FROM texts WHERE lang=? AND number=?", (lang, num))]
            for tid in tids:
                if refs["articles"]:
                    for a in refs["articles"]:
                        hits += self._get(lang, {"$and": [{"text_id": tid}, {"article_no": a}]}, limit=10)
                else:
                    hits += self._get(lang, {"text_id": tid}, limit=40)
        return hits

    # ------------------------------------------------------------ status of one article
    def status(self, text_id, article_no=None) -> dict:
        """Is THIS article still the law?

        Every change made to the text is listed once per modifying text, with its scope:
          - "text"         the whole text (a repeal here repeals every article)
          - "this_article" this very article (with the new wording when the gazette gives it)
          - "other"        other articles of the same text («24-111 amends articles 7, 14, 20»)
          - "unspecified"  the text is changed somewhere, the article is not known
        state: repealed (whole text, or this article) / amended (this article) / in_force.
        text_changed: the text was amended elsewhere (worth a mention, not a change to this article)."""
        rows = self.db.execute(
            """SELECT l.from_text, l.relation, l.from_article, l.to_article, l.new_wording, l.source,
                      COALESCE(i.date, i2.date) AS date, t.number, t.type_code, t.type_label
               FROM links l JOIN texts t ON t.text_id = l.from_text JOIN issues i ON i.issue_id = t.issue_id
                    LEFT JOIN issues i2 ON i2.issue_id = i.twin_issue_id
               WHERE l.to_text = ? AND l.from_text != l.to_text AND l.relation IN ('repeals','amends','completes')
                 AND (? IS NULL OR COALESCE(i.date, i2.date) IS NULL OR COALESCE(i.date, i2.date) <= ?)
               ORDER BY COALESCE(i.date, i2.date)""", (text_id, self.until, self.until)).fetchall()
        groups: dict[tuple, dict] = {}
        for r in rows:
            g = groups.setdefault((r["from_text"], r["relation"]), {
                "by": r["from_text"], "by_number": r["number"], "relation": r["relation"], "date": r["date"],
                "articles": [], "by_articles": [], "new_wording": None, "sources": set(), "has_null_target": False})
            g["sources"].add(r["source"])
            if r["to_article"]:
                if r["to_article"] not in g["articles"]:
                    g["articles"].append(r["to_article"])
                if article_no and r["to_article"] == article_no and r["new_wording"]:
                    g["new_wording"] = clean(r["new_wording"])[:3000]
            else:
                g["has_null_target"] = True
            g.setdefault("_pairs", []).append((r["from_article"], r["to_article"]))
        changes = []
        for g in groups.values():
            if article_no and article_no in g["articles"]:
                scope = "this_article"
            elif g["relation"] == "repeals" and g["has_null_target"] and not g["articles"]:
                scope = "text"                     # a repeal with no article given: the whole text
            elif g["articles"]:
                scope = "other"
            else:
                scope = "unspecified"
            g["scope"] = scope
            pairs = g.pop("_pairs", [])
            keep = [f for f, t in pairs if f and (scope != "this_article" or t == article_no)]
            g["by_articles"] = list(dict.fromkeys(keep))
            g["sources"] = sorted(g["sources"])
            g.pop("has_null_target")
            changes.append(g)
        repealed = any(c["relation"] == "repeals" and c["scope"] in ("text", "this_article") for c in changes)
        if not article_no:                              # a paragraph / a whole text: any change counts
            amended = any(c["relation"] != "repeals" for c in changes)
        else:
            amended = any(c["relation"] != "repeals" and c["scope"] == "this_article" for c in changes)
        state = "repealed" if repealed else "amended" if amended else "in_force"
        return {"state": state, "text_changed": bool(changes), "changes": changes}

    # ------------------------------------------------------------ the article that replaced a repealed one
    def replacement(self, repealed_quote: str, repealing_texts: list[str], k_per_text=60) -> Hit | None:
        """Best-matching article in the texts that repealed this one (22-298 art. 4 -> 26-153 art. 4).
        Matched against the OLD article's wording, not the question: the question may name the old text."""
        cands, embs = [], []
        for tid in repealing_texts[:3]:
            lang = tid.split("-")[0]
            if lang in self.cols:
                r = self.cols[lang].get(where={"$and": [{"text_id": tid}, {"kind": "article"}]}, limit=k_per_text,
                                        include=["documents", "metadatas", "embeddings"])
                for i, d, m, e in zip(r["ids"], r["documents"], r["metadatas"], r["embeddings"]):
                    if self.in_scope(m["text_id"]):
                        cands.append(Hit(i, d, m, {"replacement"}))
                        embs.append(e)
        if not cands:
            return None
        # the reranker reads every pair in full (slow): shortlist by the embeddings Chroma already stores
        if len(cands) > self.replacement_shortlist:
            import numpy as np
            q = np.asarray(asyncio.run(aembed([repealed_quote[:1500]]))[0], dtype=np.float32)
            m = np.asarray(embs, dtype=np.float32)
            sims = m @ q / (np.linalg.norm(m, axis=1) * np.linalg.norm(q) + 1e-9)
            cands = [cands[i] for i in np.argsort(-sims)[:self.replacement_shortlist]]
        scores = self._scores([(repealed_quote[:1500], h.doc) for h in cands])
        best = max(zip(cands, scores), key=lambda x: x[1])
        best[0].raw, best[0].prob = best[1], sigmoid(best[1])
        return best[0] if best[0].prob >= 0.5 else None

    # ------------------------------------------------------------ main entry
    def search(self, q, lang=None, k=5, k_vec=20, k_kw=15, where=None, follow_current=True,
               cross_lingual=False, min_prob=MIN_PROB):
        t0 = time.time()
        lang = lang or detect_lang(q)
        refs = explicit_refs(q)
        langs = [lang] + ([l for l in COLLECTION if l != lang] if cross_lingual else [])
        pool: dict[str, Hit] = {}

        def add(hits):
            for h in hits:
                if h.chunk_id in pool:
                    pool[h.chunk_id].origin |= h.origin
                    if h.vec_distance is not None:
                        pool[h.chunk_id].vec_distance = h.vec_distance
                else:
                    pool[h.chunk_id] = h

        for l in langs:
            add(self._vector(q, l, k_vec, where))
            add(self._keyword(q, l, k_kw, refs))
            add(self._exact(l, refs))
        timing = {"candidates": time.time() - t0}

        self._rerank(q, list(pool.values()))

        # current law: pull in the texts that repealed / amended the best hits, and rerank them too
        if follow_current:
            top = sorted(pool.values(), key=lambda h: -h.score)[:10]
            newer = set()
            for h in top:
                st = self.status(h.meta["text_id"], h.meta.get("article_no") or None)
                newer |= {c["by"] for c in st["changes"]}
            newer -= {h.meta["text_id"] for h in pool.values()}
            extra = []
            for tid in list(newer)[:8]:
                l = tid.split("-")[0]
                if l in self.cols:
                    extra += self._get(l, {"text_id": tid}, limit=40, origin="current-version")
            extra = [h for h in extra if h.chunk_id not in pool]
            if extra:
                self._rerank(q, extra)
                add(extra)
        timing["rerank"] = time.time() - t0 - timing["candidates"]

        ranked = sorted(pool.values(), key=lambda h: -h.score)
        out, seen_parts = [], set()
        for h in ranked:                                   # one hit per article / text piece
            key = h.meta.get("part_id") or h.chunk_id
            if key in seen_parts:
                continue
            if not self.in_scope(h.meta["text_id"]):
                continue                                   # published after the collection end
            if out and h.prob < min_prob and "exact" not in h.origin:
                continue                                   # weak results are dropped (the best is kept)
            seen_parts.add(key)
            ev = self.evidence(h)
            if ev["status"]["state"] == "repealed":
                by = [c["by"] for c in ev["status"]["changes"] if c["relation"] == "repeals"]
                rep = self.replacement(ev["quote"], by)
                ev["replaced_by"] = self.evidence(rep, with_twin=False) if rep else None
            out.append(ev)
            if len(out) == k:
                break
        timing["total"] = time.time() - t0
        best = max((r["prob"] for r in out), default=0.0)
        return {"query": q, "lang": lang, "refs": refs, "candidates": len(pool), "confident": best >= CONFIDENT_PROB,
                "best_prob": round(best, 4), "timing": timing, "results": out}

    # ------------------------------------------------------------ evidence for the answer
    def evidence(self, h: Hit, with_twin=True) -> dict:
        m = h.meta
        lang = m["lang"]
        t = self.db.execute("SELECT * FROM texts WHERE text_id=?", (m["text_id"],)).fetchone()
        part_ids = [p for p in (m.get("part_id") or "").split(",") if p]
        parts = [self.db.execute("SELECT * FROM parts WHERE part_id=?", (p,)).fetchone() for p in part_ids]
        parts = [p for p in parts if p]
        quote = "\n".join(clean(p["content"]) for p in parts) or h.doc
        page = (parts[0]["page"] if parts else None) or (t["page_start"] if t else None)
        url = re.sub(r"#page=\d+", f"#page={page or 1}", t["page_url"]) if t and t["page_url"] else None
        label = (t["type_label"] if t else None) or LABELS[lang].get(m.get("type_code", ""), m.get("type_code", ""))
        art = parts[0]["label"] if parts and parts[0]["kind"] == "article" else None
        if lang == "ar":
            cite = " ".join(x for x in [label, m.get("number") and f"رقم {m['number']}",
                                        m.get("signed_date") and f"مؤرخ في {m['signed_date']}"] if x)
        else:
            cite = " ".join(x for x in [label, m.get("number") and f"n° {m['number']}",
                                        m.get("signed_date") and f"du {m['signed_date']}"] if x)
        if art:
            cite += f"، {art}" if lang == "ar" else f", {art}"
        twin = None
        if with_twin and t and t["twin_text_id"]:
            tw = self.db.execute("SELECT text_id, page_url FROM texts WHERE text_id=?", (t["twin_text_id"],)).fetchone()
            if tw:
                twin = {"text_id": tw["text_id"], "page_url": tw["page_url"]}
                if m.get("article_no"):
                    tp = self.db.execute("SELECT part_id, label, content, page FROM parts WHERE text_id=? AND article_no=? "
                                         "AND kind='article'", (tw["text_id"], m["article_no"])).fetchone()
                    if tp:
                        twin.update(part_id=tp["part_id"], label=tp["label"], quote=clean(tp["content"]),
                                    page_url=re.sub(r"#page=\d+", f"#page={tp['page'] or 1}", tw["page_url"] or ""))
        return {
            "chunk_id": h.chunk_id, "part_id": m.get("part_id"), "text_id": m["text_id"], "kind": m.get("kind"),
            "article_no": m.get("article_no") or None, "citation": cite,
            "subject": clean(t["summary"] or "") if t else None, "quote": quote, "page_url": url,
            "status": self.status(m["text_id"], m.get("article_no") or None), "replaced_by": None, "twin": twin,
            "score": round(h.score, 3), "raw": round(h.raw, 3), "prob": round(h.prob, 4),
            "vec_distance": None if h.vec_distance is None else round(h.vec_distance, 4), "origin": sorted(h.origin),
        }

    def vector_only(self, q, lang=None, k=5):
        """Plain vector search, to compare with search()."""
        lang = lang or detect_lang(q)
        return self._vector(q, lang, k, None)
