"""FICTIONAL legal sources with the exact shape of rag's output (ev / cv / info), for offline tests.

The texts, numbers and wordings are invented: they are not Algerian law and must never be used as such.
Shapes follow rag/retriever.py (Searcher.evidence) and rag/context.py (current_version, text_info).

FakeBuilder is the real rag.ContextBuilder (so format_source is the real one) with the two
database lookups (current_version, text_info) answered from these dicts instead of SQLite.
"""
from __future__ import annotations

import copy

from rag.context import ContextBuilder
from rag.settings import Settings

URL = "https://example.invalid/jo/{n}.pdf#page={p}"


def _ev(part_id, text_id, article_no, citation, quote, state, prob, changes=()):
    return {"chunk_id": f"{part_id}#0", "part_id": part_id, "text_id": text_id, "kind": "article",
            "article_no": article_no, "citation": citation, "subject": "Fictional subject", "quote": quote,
            "page_url": URL.format(n=text_id, p=3),
            "status": {"state": state, "text_changed": bool(changes), "changes": list(changes)},
            "replaced_by": None, "twin": None, "score": prob, "raw": 1.0, "prob": prob, "vec_distance": 0.3,
            "origin": ["vector"]}


def _info(text_id, citation):
    return {"text_id": text_id, "citation": citation, "subject": "Fictional subject", "authority": "Fictional ministry",
            "section": "Fictional section", "page_url": URL.format(n=text_id, p=1), "visas": ["Vu la loi fictive n° 00-01"],
            "visas_total": 1, "annexes": None, "signers": [("Le ministre", "X")], "twin": None}


def _cv(state, current_text, current_from=None, history=(), replacement=None):
    return {"state": state, "text_changed": bool(history), "history": list(history), "related": [], "elsewhere": [],
            "current_text": current_text, "current_from": current_from, "replacement": replacement}


# --- A: in force, amended once (the amended wording applies)
A_EV = _ev("fr-T1-a5", "fr-T1", "5", "Décret fictif n° 90-001 du 2021-01-01, Art. 5",
           "Art. 5. — Le délai de dépôt est de trente jours.", "amended", 0.91)
A_HISTORY = [{"by": "fr-T9", "citation": "Décret fictif n° 90-009 du 2023-06-01", "date": "2023-06-01",
              "relation": "amends", "scope": "this_article", "articles": ["5"],
              "new_wording": "Art. 5. — Le délai de dépôt est de quarante-cinq jours.", "amending_articles": []}]
A_CV = _cv("amended", "Art. 5. — Le délai de dépôt est de quarante-cinq jours.",
           "Décret fictif n° 90-009 du 2023-06-01", A_HISTORY)
A_INFO = _info("fr-T1", "Décret fictif n° 90-001 du 2021-01-01")

# --- B: repealed, replaced by another article (the replacement applies)
R_EV = _ev("fr-T7-a2", "fr-T7", "2", "Décret fictif n° 95-007 du 2025-02-02, Art. 2",
           "Art. 2. — La demande est adressée à l'agence fictive.", "in_force", 0.88)
R_CV = _cv("in_force", "Art. 2. — La demande est adressée à l'agence fictive.")
R_INFO = _info("fr-T7", "Décret fictif n° 95-007 du 2025-02-02")
B_EV = _ev("fr-T2-a7", "fr-T2", "7", "Décret fictif n° 90-002 du 2021-02-02, Art. 7",
           "Art. 7. — La demande est adressée au ministère fictif.", "repealed", 0.86,
           changes=[{"by": "fr-T7", "relation": "repeals"}])
B_CV = _cv("repealed", "Art. 7. — La demande est adressée au ministère fictif (rédaction de 2022).",
           "Décret fictif n° 91-003 du 2022-03-03",
           replacement={"ev": R_EV, "cv": R_CV, "info": R_INFO})
B_INFO = _info("fr-T2", "Décret fictif n° 90-002 du 2021-02-02")

# --- C: repealed, no replacement found
C_EV = _ev("fr-T3-a1", "fr-T3", "1", "Arrêté fictif du 2020-05-05, Art. 1",
           "Art. 1. — Le formulaire fictif est obligatoire.", "repealed", 0.55)
C_CV = _cv("repealed", "Art. 1. — Le formulaire fictif est obligatoire.")
C_INFO = _info("fr-T3", "Arrêté fictif du 2020-05-05")

# --- D: another article of the same text as A (its text info is shown once, under A's tag)
D_EV = _ev("fr-T1-a6", "fr-T1", "6", "Décret fictif n° 90-001 du 2021-01-01, Art. 6",
           "Art. 6. — Le dossier comprend une copie fictive.", "in_force", 0.80)
D_CV = _cv("in_force", "Art. 6. — Le dossier comprend une copie fictive.")

COMPLETE = {  # part_id -> (cv, info) as the database would return them
    A_EV["part_id"]: (A_CV, A_INFO), B_EV["part_id"]: (B_CV, B_INFO),
    C_EV["part_id"]: (C_CV, C_INFO), D_EV["part_id"]: (D_CV, A_INFO),
}


def evidence(*names: str) -> list[dict]:
    """Fresh copies of evidence dicts: evidence("A", "B")."""
    table = {"A": A_EV, "B": B_EV, "C": C_EV, "D": D_EV}
    return [copy.deepcopy(table[n]) for n in names]


def completed(*names: str) -> list[dict]:
    """ContextBuilder.complete()-shaped sources, tagged S1..Sn in the given order (as rag does)."""
    b = FakeBuilder()
    out, seen = [], {}
    for i, ev in enumerate(evidence(*names), 1):
        cv, info = (copy.deepcopy(x) for x in COMPLETE[ev["part_id"]])
        tag = f"S{i}"
        out.append({"tag": tag, "ev": ev, "cv": cv, "info": info,
                    "block": b.format_source(tag, ev, cv, info, "fr", seen)})
    return out


def make_db():
    """A tiny in-memory jo.sqlite with only the columns finalize() reads (texts, parts). Fictional rows."""
    import sqlite3
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE texts (text_id TEXT PRIMARY KEY, lang TEXT, type_label TEXT, type_code TEXT, number TEXT,
                            signed_date TEXT, page_url TEXT, page_start INT, summary TEXT, section TEXT,
                            twin_text_id TEXT);
        CREATE TABLE parts (part_id TEXT PRIMARY KEY, text_id TEXT, label TEXT, kind TEXT);
    """)
    texts = [("fr-T1", "90-001", "2021-01-01"), ("fr-T2", "90-002", "2021-02-02"), ("fr-T3", None, "2020-05-05"),
             ("fr-T7", "95-007", "2025-02-02")]
    for tid, num, date in texts:
        db.execute("INSERT INTO texts VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (tid, "fr", "Décret exécutif" if num else "Arrêté", "decret_executif" if num else "arrete",
                    num, date, URL.format(n=tid, p=1), 1, "Fictional subject", "Fictional section", None))
    for ev in (A_EV, B_EV, C_EV, D_EV, R_EV):
        db.execute("INSERT INTO parts VALUES (?,?,?,?)",
                   (ev["part_id"], ev["text_id"], f"Art. {ev['article_no']}", "article"))
    db.commit()
    return db


class _FakeSearcher:
    def __init__(self):
        self.db = make_db()


class FakeBuilder(ContextBuilder):
    """The real ContextBuilder (format_source, text_row) on a tiny fictional database, with its two heavy
    lookups (current_version, text_info) served from COMPLETE. Counts the lookups."""

    def __init__(self):
        super().__init__(_FakeSearcher(), Settings())
        self.lookups = 0

    def current_version(self, ev, depth=0):
        self.lookups += 1
        return copy.deepcopy(COMPLETE[ev["part_id"]][0])

    def text_info(self, text_id):
        for cv, info in COMPLETE.values():
            if info["text_id"] == text_id:
                return copy.deepcopy(info)
        raise KeyError(text_id)


class RetrievingBuilder(FakeBuilder):
    """FakeBuilder that also answers ContextBuilder.retrieve: every query finds A then B (fictional), unless
    `results` maps the query to other evidence names. Records the queries."""

    def __init__(self, results: dict | None = None, confident: bool = True):
        super().__init__()
        self.results = results or {}
        self.confident = confident
        self.queries: list[str] = []

    def retrieve(self, question, n=None, lang=None):
        self.queries.append(question)
        res = evidence(*self.results.get(question, ("A", "B")))
        return {"query": question, "lang": lang or "fr", "confident": self.confident,
                "best_prob": res[0]["prob"] if res else None, "results": res[: n or 8]}
