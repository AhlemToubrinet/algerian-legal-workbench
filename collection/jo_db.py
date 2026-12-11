"""
Build the Journal Officiel knowledge base: site records + parsed Markdown -> SQLite + JSON.

Two sources, merged per issue:
  * the site's own catalogue (data/joradp/collection_2020_2026.jsonl, made by collection/scrape_joradp.py from the
    joradp.dz search engine): reliable type, number, signing date, ministry, summary,
    page, and the official links (amended by, repealed by, implementing...). Arabic only,
    and it does not list individual decrees (appointments).
  * our Markdown (data/md/{ar,fr}/<year>/<stem>.md): the content - visas, articles,
    signatures, annexes - and every text the site does not list.

Rule: when both have a value, the site wins; when the site has nothing, our parse is used.
Every disagreement is written to the quality table.

Stages (each reads the previous one from disk, so every notebook cell is independent):
  1. load_site()        -> data/db/stage/site_texts.json, site_links.json
  2. parse_all_md()     -> data/db/stage/md/<lang>/<year>/<stem>.json
  3. merge_all()        -> data/json/<lang>/<year>/<stem>.json   (one file per issue)
  4. build_links()      -> data/db/stage/links.json
  5. build_database()   -> data/db/jo.sqlite
  6. quality_report()   -> data/db/quality_report.md
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import sqlite3
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MD_DIR = ROOT / "data" / "md"
JSON_DIR = ROOT / "data" / "json"
DB_DIR = ROOT / "data" / "db"
STAGE = DB_DIR / "stage"
DB_PATH = DB_DIR / "jo.sqlite"
SITE_FILE = ROOT / "data" / "joradp" / "collection_2020_2026.jsonl"   # output of collection/scrape_joradp.py
BUILD_VERSION = "1.1"
# The challenge's collection window. Issues dated outside it are left out of the database.
COLLECTION_START, COLLECTION_END = "2020-01-01", "2026-11-30"

log = logging.getLogger("jo_db")


def setup_logging(name: str = "build") -> logging.Logger:
    """Screen + data/db/logs/<name>.log. Safe to call from every cell."""
    (DB_DIR / "logs").mkdir(parents=True, exist_ok=True)
    log.setLevel(logging.INFO)
    log.handlers.clear()
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
    import sys
    for h in (logging.StreamHandler(sys.stdout),
              logging.FileHandler(DB_DIR / "logs" / f"{name}.log", encoding="utf-8")):
        h.setFormatter(fmt)
        log.addHandler(h)
    log.propagate = False
    return log


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


# =============================================================== text normalisation
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
AR_MARKS = re.compile(r"[ً-ْٰـ]")          # harakat, shadda, dagger alef, tatweel


def norm(s: str) -> str:
    """Search copy: no diacritics / accents, unified letters, lower case, single spaces.
    Never used for quoting: quotes always come from the original text."""
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    s = s.translate(AR_DIGITS)
    s = AR_MARKS.sub("", s)
    s = re.sub("[أإآٱ]", "ا", s).replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.replace("’", "'").replace("**", "").lower()
    return re.sub(r"\s+", " ", s).strip()


AR_PREFIX = re.compile(r"^(وال|بال|كال|فال|لل|ال|و|ب|ل|ف)(?=\w{3,})")


def stem_light(s: str) -> str:
    """Search-only copy with Arabic prefixes cut («والقانون» -> «قانون»)."""
    return " ".join(AR_PREFIX.sub("", w) for w in norm(s).split())


def tokens(s: str) -> set[str]:
    return {w for w in stem_light(s).split() if len(w) > 2}


def similarity(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def short_hash(s: str, n: int = 6) -> str:
    return hashlib.sha1(norm(s).encode("utf-8")).hexdigest()[:n]


# =============================================================== text types
# (pattern at the start of a title, canonical code). Longest first.
TYPES_AR = [
    (r"مراسيم رئاسي|مرسومان رئاسيان|مرسوم رئاسي", "decret_presidentiel"),
    (r"مراسيم تنفيذي|مرسومان تنفيذيان|مرسوم تنفي[ذد]ي", "decret_executif"),
    (r"مرسوم تشريعي", "decret_legislatif"),
    (r"قانون عضوي", "loi_organique"),
    (r"قانون|قوانين", "loi"),
    (r"أمر|أوامر", "ordonnance"),
    (r"(?:قرار|قرارات) وزاري(?:ة)? مشترك(?:ة)?|قراران وزاريان مشتركان", "arrete_interministeriel"),
    (r"قرار هيئة دستورية|قرار المحكمة الدستورية|قرار المجلس الدستوري", "decision_cc"),
    (r"قرار ولائي", "arrete_wilaya"),
    (r"قرارات|قراران|قرار", "arrete"),
    (r"مقرر وزاري مشترك|مقرّر وزاري مشترك", "decision_interministerielle"),
    (r"مقرر مشترك|مقرّر مشترك", "decision_conjointe"),
    (r"مقررات|مقرّرات|مقرران|مقرر|مقرّر", "decision"),
    (r"آراء|رأي", "avis"),
    (r"نظام|أنظمة", "reglement"),
    (r"تعليمة", "instruction"),
    (r"مداولة|مداولات", "deliberation"),
    (r"إعلان", "proclamation"),
    (r"اتفاقية|اتفاق", "convention"),
    (r"استدراك", "rectificatif"),
    (r"منشور", "circulaire"),
    (r"مرسوم|مراسيم", "decret"),
    (r"دستور", "constitution"),
]
TYPES_FR = [
    (r"D[ée]crets? pr[ée]sidentiels?", "decret_presidentiel"),
    (r"D[ée]crets? ex[ée]cutifs?", "decret_executif"),
    (r"D[ée]crets? l[ée]gislatifs?", "decret_legislatif"),
    (r"Lois? organiques?", "loi_organique"),
    (r"Lois?", "loi"),
    (r"Ordonnances?", "ordonnance"),
    (r"Arr[êe]t[ée]s? interminist[ée]riels?", "arrete_interministeriel"),
    (r"Arr[êe]t[ée]s? de wali|Arr[êe]t[ée]s? wilaya", "arrete_wilaya"),
    (r"Arr[êe]t[ée]s?", "arrete"),
    (r"D[ée]cisions? interminist[ée]rielles?", "decision_interministerielle"),
    (r"D[ée]cisions? conjointes?", "decision_conjointe"),
    (r"D[ée]cisions? n° \d+/", "decision_cc"),
    (r"D[ée]cisions?", "decision"),
    (r"Avis", "avis"),
    (r"R[èe]glements?", "reglement"),
    (r"Instructions?", "instruction"),
    (r"D[ée]lib[ée]rations?", "deliberation"),
    (r"Proclamations?", "proclamation"),
    (r"Conventions?|Accords?|Protocoles?|M[ée]morandums?", "convention"),
    (r"Rectificatifs?", "rectificatif"),
    (r"Circulaires?", "circulaire"),
    (r"D[ée]crets?", "decret"),
    (r"Constitution", "constitution"),
]
_TYPES = {lang: [(re.compile(rf"^\s*\**\s*(?:{p})(?=[\s,،:.]|$)", re.I), c) for p, c in lst]
          for lang, lst in (("ar", TYPES_AR), ("fr", TYPES_FR))}


def type_code(title: str, lang: str) -> str | None:
    for rx, code in _TYPES[lang]:
        if rx.match(title or ""):
            return code
    return None


def is_plural_title(title: str) -> bool:
    """«مرسومان رئاسيان…», «Décrets présidentiels…»: several texts under one title."""
    return bool(re.match(r"^\s*(مرسومان|مراسيم|قراران|قرارات|مقرران|D[ée]crets|Arr[êe]t[ée]s|D[ée]cisions)\b", title or ""))


# =============================================================== dates
AR_MONTHS = {
    "جانفي": 1, "يناير": 1, "فيفري": 2, "فبراير": 2, "مارس": 3, "أفريل": 4, "أبريل": 4, "ابريل": 4, "إبريل": 4,
    "ماي": 5, "مايو": 5, "جوان": 6, "يونيو": 6, "جويلية": 7, "يوليو": 7, "أوت": 8, "غشت": 8, "أغسطس": 8,
    "سبتمبر": 9, "سبتمبير": 9, "أكتوبر": 10, "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12, "دجنبر": 12,
}
FR_MONTHS = {
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
    "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12,
}
AR_DATE = re.compile(r"(\d{1,2}|أول|أوّل)\s*(" + "|".join(AR_MONTHS) + r")\s+(?:سنة\s+)?(\d{4})")
FR_DATE = re.compile(r"\b(\d{1,2}|1er)\s+(" + "|".join(FR_MONTHS) + r")\s+(\d{4})", re.I)


def iso(y, m, d) -> str | None:
    try:
        return date(int(y), int(m), int(d)).isoformat()
    except (ValueError, TypeError):
        return None


def find_dates(text: str, lang: str) -> list[tuple[str, int, int]]:
    """[(iso, start, end)] of the Gregorian dates of a text."""
    out = []
    if lang == "ar":
        t = AR_MARKS.sub("", text or "")
        for m in AR_DATE.finditer(t):
            d = 1 if not m.group(1).isdigit() else int(m.group(1))
            if (v := iso(m.group(3), AR_MONTHS[m.group(2)], d)):
                out.append((v, m.start(), m.end()))
    else:
        for m in FR_DATE.finditer(text or ""):
            d = 1 if not m.group(1).isdigit() else int(m.group(1))
            if (v := iso(m.group(3), FR_MONTHS[m.group(2).lower()], d)):
                out.append((v, m.start(), m.end()))
    return out


def site_date(printed: str | None) -> str | None:
    """'05 يناير 2020' -> '2020-01-05'."""
    m = re.search(r"(\d{1,2})\s+(\S+)\s+(\d{4})", printed or "")
    if m and m.group(2) in AR_MONTHS:
        return iso(m.group(3), AR_MONTHS[m.group(2)], m.group(1))
    return None


# =============================================================== references to other texts
REF_AR = re.compile(
    r"(القانون العضوي|القانون|الأمر|المرسوم الرئاسي|المرسوم التنفيذي|المرسوم التشريعي|المرسوم"
    r"|القرار الوزاري المشترك|القرار|المقرر|المقرّر|النظام|الاتفاقية|الاتفاق)"
    r"\s+(?:رقم\s*([0-9]+\s*-\s*[0-9]+))?\s*(?:ال)?مؤرّ?خ[ّ]?\s+في\s+([^،,؛;()]{4,80})")
REF_FR = re.compile(
    r"\b(loi organique|loi|ordonnance|d[ée]cret pr[ée]sidentiel|d[ée]cret ex[ée]cutif|d[ée]cret l[ée]gislatif"
    r"|d[ée]cret|arr[êe]t[ée] interminist[ée]riel|arr[êe]t[ée]|d[ée]cision|r[èe]glement|convention|accord)"
    r"\s+(?:n°\s*([0-9]+\s*-\s*[0-9]+)\s+)?du\s+([^,;()]{4,90})", re.I)
REF_TYPE = {
    "القانون العضوي": "loi_organique", "القانون": "loi", "الأمر": "ordonnance",
    "المرسوم الرئاسي": "decret_presidentiel", "المرسوم التنفيذي": "decret_executif",
    "المرسوم التشريعي": "decret_legislatif", "المرسوم": "decret",
    "القرار الوزاري المشترك": "arrete_interministeriel", "القرار": "arrete",
    "المقرر": "decision", "المقرّر": "decision", "النظام": "reglement",
    "الاتفاقية": "convention", "الاتفاق": "convention",
}


def find_refs(text: str, lang: str) -> list[dict]:
    """Structured references: [{type_code, number, date, raw, start}]."""
    out = []
    rx = REF_AR if lang == "ar" else REF_FR
    t = AR_MARKS.sub("", text or "") if lang == "ar" else (text or "")
    for m in rx.finditer(t):
        kind = m.group(1)
        if lang == "ar":
            code = REF_TYPE.get(kind)
        else:
            code = type_code(kind[0].upper() + kind[1:], "fr")
        num = re.sub(r"\s+", "", m.group(2)) if m.group(2) else None
        ds = find_dates(m.group(3), lang)
        out.append({"type_code": code, "number": num, "date": ds[0][0] if ds else None,
                    "raw": m.group(0).strip()[:200], "start": m.start()})
    return out


# =============================================================== actions (what a text does)
ACTIONS_AR = [
    (r"^(يعدّ?ل ويتمّ?م|تعدّ?ل وتتمّ?م|يعدلان ويتممان)", "amends_completes"),
    (r"^(يعدّ?ل|تعدّ?ل|يعدلان)", "amends"),
    (r"^(يتمّ?م|تتمّ?م|يتممان)", "completes"),
    (r"^(يلغي|تلغي|يتضمن إلغاء)", "repeals"),
    (r"^يتضمن التصديق", "ratifies"),
    (r"^(يتضمن الموافقة|يتضمن المصادقة)", "approves"),
    (r"^(يتضمن|يتضمنان|تتضمن) (إنهاء|انهاء)", "ends_duties"),
    (r"^(يتضمن|يتضمنان|تتضمن) (تعيين|التعيين|تجديد)", "appoints"),
    (r"^(يحدد|تحدد|يتضمن) كيفيات تطبيق|^يطبق|لتطبيق أحكام", "implements"),
    (r"^(يتضمن|يتعلق ب)?\s*استدراك", "corrects"),
]
ACTIONS_FR = [
    (r"^modifiant et compl[ée]tant", "amends_completes"),
    (r"^modifiant", "amends"),
    (r"^compl[ée]tant", "completes"),
    (r"^(abrogeant|portant abrogation)", "repeals"),
    (r"^portant ratification", "ratifies"),
    (r"^portant approbation", "approves"),
    (r"^(mettant fin|portant fin)", "ends_duties"),
    (r"^(portant nomination|portant d[ée]signation|portant renouvellement)", "appoints"),
    (r"modalit[ée]s d'application|^(portant|fixant) application", "implements"),
]
ACTION_TO_RELATION = {"amends_completes": "amends", "amends": "amends", "completes": "completes",
                      "repeals": "repeals", "ratifies": "ratifies", "approves": "approves",
                      "implements": "implements", "corrects": "corrects"}


def action_of(subject: str, lang: str) -> str:
    s = AR_MARKS.sub("", (subject or "").strip()) if lang == "ar" else (subject or "").strip()
    for p, a in (ACTIONS_AR if lang == "ar" else ACTIONS_FR):
        if re.search(p, s, re.I):
            return a
    return "defines"


def parse_title(title: str, lang: str) -> dict:
    """Type, number, signing date and subject from a `####` title."""
    t = re.sub(r"\*\*", "", title).strip()
    out = {"type_code": type_code(t, lang), "number": None, "signed_date": None, "subject": None,
           "plural": is_plural_title(t), "title_ok": True}
    m = re.search(r"(?:رقم|n°)\s*([0-9]+\s*-\s*[0-9]+|[0-9]+\s*/\s*[A-Z.]+\s*/\s*[0-9A-Z]+)", t)
    if m and m.start() < 60:
        out["number"] = re.sub(r"\s+", "", m.group(1))
    ds = find_dates(t, lang)
    if ds:
        out["signed_date"] = ds[0][0]
        rest = t[ds[0][2]:] if lang == "fr" else AR_MARKS.sub("", t)[ds[0][2]:]
        rest = re.sub(r"^[\s,،.]+", "", rest)
        out["subject"] = rest or None
    if (not out["signed_date"] or not out["subject"] or len(t) < 40) and not (
            out["type_code"] == "convention" and len(t) >= 40):        # treaties carry no date in their title
        out["title_ok"] = False
    out["action"] = action_of(out["subject"] or "", lang)
    return out


# =============================================================== 1. site records
SITE_RELATIONS = {"amended_by": "amends", "repealed_by": "repeals", "implementing": "implements",
                  "corrigendum": "corrects", "approved_by": "approves"}


def load_site(path: Path = SITE_FILE) -> dict:
    """Normalise the scraped catalogue. Each site text once (by its site id), plus the
    official links turned around to read 'from_text <relation> to_text'."""
    t0 = time.time()
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    log.info("site file: %s, %d lines", path.name, len(rows))
    texts, links = {}, []
    # Scraper quirk: on second-level rows (a text related to a related text) "textId" repeats
    # the parent's id; only the title / gazette reference are the related text's own. Those
    # rows are re-identified from their title + reference, never trusted by id.
    by_title = {}
    for r in rows:
        if r["textId"] != r.get("parentTextId"):
            by_title.setdefault((r.get("title"), r.get("reference")), r["textId"])
            by_title.setdefault((r.get("title"), None), r["textId"])
    fixed = lost = 0
    for r in rows:
        if r["depth"] > 0 and r["textId"] == r.get("parentTextId"):
            real = by_title.get((r.get("title"), r.get("reference"))) or by_title.get((r.get("title"), None))
            if not real or real == r["parentTextId"]:
                lost += 1
                continue
            r = {**r, "textId": real}
            fixed += 1
        sid = r["textId"]
        jo = r.get("jo") or {}
        rec = {
            "site_id": sid, "title": r.get("title"), "type": r.get("type"),
            "number": r.get("number"), "signed_date": r.get("signatureDateIso"),
            "ministry": r.get("ministry"), "abstract": r.get("abstract"),
            "jo_year": jo.get("year"), "jo_issue": jo.get("issue"), "jo_page": jo.get("page"),
            "jo_date": jo.get("dateIso") or site_date(jo.get("date")),
            "page_url": r.get("pageUrl"), "flagged_amended": r.get("flaggedAmended"),
            "listed": r["depth"] == 0,
        }
        # «قرار هيئة دستورية رقم 02/D.CC/EI»: the number is inside the type
        if rec["type"] and (m := re.search(r"\s*رقم\s+(\S+)$", rec["type"])):
            rec["number"] = rec["number"] or m.group(1)
            rec["type"] = rec["type"][: m.start()].strip()
        if not rec["type"] and rec["title"]:
            rec["type"] = re.split(r"\s+(?:رقم|ممضي)\s", rec["title"])[0]
        rec["type_code"] = type_code(rec["type"] or "", "ar")
        if rec["type"] and "هيئة دستورية" in rec["type"]:
            rec["type_code"] = "decision_cc"
        old = texts.get(sid)
        if old is None or (rec["listed"] and not old["listed"]):
            if old:                                  # keep a ministry seen on another line
                rec["ministry"] = rec["ministry"] or old["ministry"]
            texts[sid] = rec
        elif not old["ministry"] and rec["ministry"]:
            old["ministry"] = rec["ministry"]
        if r["depth"] > 0 and r.get("relation") in SITE_RELATIONS and sid != r["parentTextId"]:
            links.append({"from_site": sid, "relation": SITE_RELATIONS[r["relation"]],
                          "to_site": r["parentTextId"], "source": "site"})
    links = [dict(t) for t in {tuple(sorted(l.items())) for l in links}]
    out = {"texts": texts, "links": links}
    write_json(STAGE / "site_texts.json", texts)
    write_json(STAGE / "site_links.json", links)
    c = Counter(l["relation"] for l in links)
    log.info("second-level rows with a wrong id: %d re-identified from their title, %d dropped", fixed, lost)
    log.info("site texts: %d (%d listed directly, %d only seen as related)", len(texts),
             sum(t["listed"] for t in texts.values()), sum(not t["listed"] for t in texts.values()))
    log.info("site links: %d %s", len(links), dict(c))
    log.info("no type code for %d site texts: %s", sum(not t["type_code"] for t in texts.values()),
             Counter(t["type"] for t in texts.values() if not t["type_code"]).most_common(8))
    log.info("stage 1 done in %.1fs", time.time() - t0)
    return out


# =============================================================== 2. markdown -> texts
RUBRICS = {
    "مراسيم تنظيمية": "DECRETS", "مراسيم فردية": "DECISIONS INDIVIDUELLES",
    "قرارات، مقررات، آراء": "ARRETES, DECISIONS ET AVIS", "قرارات مقررات آراء": "ARRETES, DECISIONS ET AVIS",
    "قوانين": "LOIS", "أوامر": "ORDONNANCES", "اتفاقيات واتفاقات دولية": "CONVENTIONS ET ACCORDS INTERNATIONAUX",
    "إعلانات وبلاغات": "ANNONCES ET COMMUNICATIONS", "قرارات": "DECISIONS", "نظم": "REGLEMENTS",
    "آراء": "AVIS", "أنظمة داخلية": "REGLEMENTS INTERIEURS", "إعلانات": "PROCLAMATIONS",
    "مداولات": "DELIBERATIONS", "دستور": "CONSTITUTION",
}
FR_RUBRIC = re.compile(
    r"^(D\s?E\s?C\s?R\s?E\s?T\s?S|L\s?O\s?I\s?S|ORDONNANCES?|ARRETES?,? DECISIONS? ET AVIS|DECISIONS?( INDIVIDUELLES| ET (AVIS|LOIS|ORDONNANCES))?"
    r"|CONVENTIONS ET ACCORDS INTERNATIONAUX|ANNONCES ET COMMUNICATIONS|REGLEMENTS( INTERIEURS)?|AVIS|PROCLAMATIONS?"
    r"|DELIBERATIONS|CONSTITUTION|DECISION DU CONSEIL CONSTITUTIONNEL|PROJET DE REVISION DE LA CONSTITUTION)$")
AUTHORITY_AR = re.compile(r"^(وزارة|الوزارة|مصالح|رئاسة|بنك الجزائر|المحكمة الدستورية|المجلس|الهيئة|السلطة|المديرية|"
                          r"المحافظة|الأمانة|الديوان|الوكالة|اللجنة|مجلس|المرصد|الوزير الأول|ولاية)")
AUTHORITY_FR = re.compile(r"^(MINIST[EÈ]RE|SERVICES? DU|PR[EÉ]SIDENCE|BANQUE D|COUR CONSTITUTIONNELLE|CONSEIL|HAUTE?|AUTORIT[EÉ]|"
                          r"DIRECTION|COMMISSION|OBSERVATOIRE|AGENCE|SECR[EÉ]TARIAT|COMMISSARIAT|OFFICE|WILAYA|PREMIER MINIST)")
SOMMAIRE = re.compile(r"(فهرس|SOMMAIRE|SSOOMM|SOMSOM)", re.I)

ARTICLE_AR = re.compile(
    r"^\**\s*(المادّ?ة|المواد)\s+(الأولى|الأول|الثانية|الثالثة|الرابعة|الخامسة|الوحيدة|[0-9]+(?:\s*(?:مكرّ?ر)(?:\s*[0-9]+)?)?"
    r"(?:\s*(?:إلى|و)\s*[0-9]+)?)\s*\**\s*[:：.\-–]")
ARTICLE_FR = re.compile(
    r"^\**\s*(Article\s+(?:1er|premier|unique|[0-9]+(?:\s*(?:bis|ter|quater|quinquies)(?:\s*[0-9]+)?)?)"
    r"|Art\.?\s*(?:1er|[0-9]+(?:\s*(?:bis|ter|quater|quinquies)(?:\s*[0-9]+)?)?))\s*\.?\s*\**\s*[—–\-:.]", re.I)
ORDINALS = {"الأولى": "1", "الأول": "1", "الثانية": "2", "الثالثة": "3", "الرابعة": "4", "الخامسة": "5",
            "الوحيدة": "1", "1er": "1", "premier": "1", "unique": "1"}
ENACT_AR = re.compile(r"^\**\s*(يرسم|يرسمان|يقرّ?ر|يقرّ?ران|يقرّ?رون|تقرّ?ر|يأمر|يصدر|يصدران|تصدر|يعلن|تعلن|يصادق|"
                      r"يوافق|تبدي|يبدي|يقرّ?ر ما يأتي|قرّ?رت|أصدر|ي?صدر القانون)[^.]{0,60}[:：]?\s*\**\s*$")
ENACT_FR = re.compile(r"^\**\s*(D[ée]cr[èe]te(nt)?|Arr[êe]te(nt)?|D[ée]cide(nt)?|Ordonne|Promulgue|Proclame|Approuve|"
                      r"[ÉE]met l'avis|Rend la d[ée]cision|La Cour constitutionnelle d[ée]cide|Adopte)[^.]{0,80}:?\s*\**\s*$", re.I)
VISA = re.compile(r"^\**\s*([–\-—•]\s*)?(و?بناء على|و?بمقتضى|و?بعد|و?نظرا|و?اعتبارا|و?حيث|Vu\b|Apr[èe]s|Consid[ée]rant|Sur (le )?rapport)")
PREAMBLE = re.compile(r"^\**\s*(إنّ?|إن|Le |La |Les |L')")
SIGN_PLACE = re.compile(r"^\**\s*(حرّ?ر|حُرّر|Fait à|Fait a|Ainsi d[ée]cid[ée]|Délibéré)")
CHAPTER = re.compile(r"^\**\s*(الباب|الفصل|القسم|الفرع|الجزء|الكتاب|TITRE|CHAPITRE|Chapitre|Section|Sous-section|LIVRE)\b")
ANNEX = re.compile(r"^\**\s*(الملحق|ملحق|الجدول|جدول|ANNEXE|Annexe|TABLEAU|Tableau|ETAT|Etat|ÉTAT|État|NOMENCLATURE|LISTE)\b")
QUOTE_START = re.compile(r"^\**\s*[«\"“”„']")
REDACT = re.compile(r"(كما يأتي|كما يلي|ما يأتي|وتحرّ?ر|تحرّ?ر|comme suit|ainsi r[ée]dig|r[ée]dig[ée]s? comme)\s*[:：]?\s*\**\s*$")


def blocks_of(md: str) -> list[dict]:
    """Markdown -> blocks {kind: heading/para/table/page, level, text, page}."""
    out, page = [], None
    for chunk in re.split(r"\n\s*\n", md):
        c = chunk.strip()
        if not c:
            continue
        for m in re.finditer(r"<!-- page: (\d+) -->", c):
            page = int(m.group(1))
        c = re.sub(r"<!-- page: \d+ -->", "", c).strip()
        if not c or c.startswith("---\nsource:"):
            continue
        if c.startswith("<table"):
            out.append({"kind": "table", "text": c, "page": page})
        elif m := re.match(r"^(#{2,4}) (.*)$", c, re.S):
            out.append({"kind": "heading", "level": len(m.group(1)), "text": m.group(2).strip(), "page": page})
        else:
            out.append({"kind": "para", "text": c, "page": page})
    return out


def front_matter(md: str) -> dict:
    m = re.match(r"---\n(.*?)\n---", md, re.S)
    meta = {}
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
    return meta


def plain(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("**", "")).strip()


def is_garbage(s: str) -> bool:
    letters = sum(ch.isalpha() for ch in s)
    return letters < max(3, 0.4 * len(s.strip()))


def is_rule(s: str) -> bool:
    """Decorative separators: «————H————», «H», «–––»."""
    return not re.sub(r"[\W_H]", "", plain(s))


def classify_heading(text: str, lang: str) -> str:
    t = plain(text)
    if is_garbage(t):
        return "garbage"
    if SOMMAIRE.search(t) and len(t) < 40:
        return "sommaire"
    if lang == "ar":
        k = re.sub(r"\s*،\s*", "، ", AR_MARKS.sub("", t)).strip(" .")
        if k in RUBRICS or k.replace("،", "") in RUBRICS:
            return "rubric"
        if AUTHORITY_AR.match(k) and len(k) < 120:
            return "authority"
    else:
        k = t.upper().strip(" .")
        if FR_RUBRIC.match(k):
            return "rubric"
        if AUTHORITY_FR.match(k) and k == t.strip(" .").upper() and len(k) < 160:
            return "authority"
    return "other"


def is_bold_line(text: str) -> bool:
    t = text.strip()
    return t.startswith("**") and t.endswith("**") and t.count("**") == 2


def article_label(text: str, lang: str):
    """(label, normalised number) if the block starts an article."""
    m = (ARTICLE_AR if lang == "ar" else ARTICLE_FR).match(text)
    if not m:
        return None
    label = plain(m.group(0)).rstrip(" :：.-–—")
    raw = m.group(2) if lang == "ar" else m.group(1)
    raw = re.sub(r"^(Article|Art\.?)\s*", "", plain(raw), flags=re.I).strip()
    no = ORDINALS.get(raw, raw)
    no = re.sub(r"\s*مكرّ?ر\s*", "bis", no)
    no = re.sub(r"\s+", "", no.lower())
    return label, no


def article_int(no: str) -> int | None:
    m = re.match(r"(\d+)", no or "")
    return int(m.group(1)) if m else None


def table_rows(tbl: str) -> tuple[list[str], list[list[str]]]:
    """HTML table -> (header labels, body rows as text cells)."""
    def cells(tr):
        return [plain(html.unescape(re.sub(r"<br>", " / ", re.sub(r"<(?!br)[^>]+>", "", c))))
                for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)]
    head = re.search(r"<thead>(.*?)</thead>", tbl, re.S)
    body = re.search(r"<tbody>(.*?)</tbody>", tbl, re.S)
    hrows = [cells(tr) for tr in re.findall(r"<tr>(.*?)</tr>", head.group(1), re.S)] if head else []
    brows = [cells(tr) for tr in re.findall(r"<tr>(.*?)</tr>", body.group(1), re.S)] if body else []
    header = hrows[-1] if hrows else []
    if len(hrows) > 1:                      # flatten 2-level headers: «الباب 3 › رخص الالتزام»
        header = [" ".join(r[i] for r in hrows if i < len(r)) for i in range(max(len(r) for r in hrows))]
    return header, brows


def signature_from_table(tbl: str) -> list[dict]:
    """Side-by-side signature block (one-row table) -> [{role, name}]."""
    out = []
    for cell in re.findall(r"<td[^>]*>(.*?)</td>", tbl, re.S):
        lines = [plain(html.unescape(x)) for x in cell.split("<br>") if plain(html.unescape(x))]
        if lines:
            out.append({"role": " ".join(lines[:-1]) or None, "name": lines[-1]})
    return out


def split_text_body(title: str, blocks: list[dict], lang: str) -> dict:
    """Blocks of one text -> its parts (in order) and signature."""
    parts, signatories = [], []
    state = "pre"          # pre -> visas -> body -> signature -> annex
    chapter, cur_article, sign_raw, sign_place = [], None, [], None
    expected = 1

    def add(kind, text, page, **kw):
        parts.append({"kind": kind, "text": text, "page": page, "chapter": " › ".join(chapter) or None, **kw})
        return parts[-1]

    for b in blocks:
        t, page = b["text"], b["page"]
        p = plain(t)
        if b["kind"] != "table" and is_rule(t):
            continue
        if b["kind"] == "table":
            if "<thead>" not in t and state in ("body", "signature", "pre", "visas") and \
                    (state == "signature" or not re.search(r"\d", re.sub(r"<[^>]+>", "", t))):
                signatories += signature_from_table(t)
                sign_raw.append(t)
                state = "signature"
                continue
            if state == "body" and cur_article is not None and not parts[-1]["kind"] == "annex":
                cur_article["text"] += "\n\n" + t           # table inside an article
                continue
            state = "annex" if state in ("signature", "annex") else state
            add("annex" if state == "annex" else "table", t, page)
            cur_article = None
            continue

        lab = article_label(t, lang) if b["kind"] == "para" or is_bold_line(t) else None
        if lab and state in ("pre", "visas", "body"):
            no = lab[1]
            n = article_int(no)
            quoted = cur_article is not None and (QUOTE_START.match(t) or
                                                  (REDACT.search(plain(cur_article["text"])[-80:]) and n is not None
                                                   and n != expected and n != expected - 1))
            if not quoted:
                cur_article = add("article", t, page, label=lab[0], no=no)
                state = "body"
                if n is not None and "bis" not in no:
                    expected = n + 1
                continue
        if state in ("pre", "visas"):
            if (ENACT_AR if lang == "ar" else ENACT_FR).match(p) and len(p) < 120:
                add("enacting", t, page)
                state = "body"
                continue
            if VISA.match(p):
                add("visa", t, page)
                state = "visas"
                continue
            if state == "pre" and PREAMBLE.match(p) and len(p) < 120:
                add("preamble", t, page)
                continue
        if SIGN_PLACE.match(p) and state in ("body", "visas", "pre"):
            sign_place = p
            state = "signature"
            cur_article = None
            continue
        if state == "signature":
            # Arabic names are bold; French ones are plain: «Le ministre des finances,» «Laziz FAYED.»
            if len(p) < 120 and not ANNEX.match(p) and len(sign_raw) < 12 and ":" not in p \
                    and (is_bold_line(t) or lang == "fr"):
                sign_raw.append(p)
                continue
            state = "annex"
        if state == "annex":
            add("annex", t, page)
            continue
        if CHAPTER.match(p) and (is_bold_line(t) or b["kind"] == "heading") and len(p) < 200:
            level = CHAPTER.match(p).group(1)
            chapter = [c for c in chapter if not c.startswith(level)][:2] + [p]
            add("chapter", t, page)
            cur_article = None
            continue
        if ANNEX.match(p) and (is_bold_line(t) or b["kind"] == "heading") and state == "body" and len(p) < 150:
            state = "annex"
            add("annex", t, page)
            cur_article = None
            continue
        if cur_article is not None and state == "body":
            cur_article["text"] += "\n\n" + t
            continue
        add("paragraph", t, page)
        if state == "pre":
            state = "body"

    # lines after «حرّر… / Fait à…»: groups of [role lines..., name]; a lone line is a name.
    # French: a name ends with «.» and has an upper-case surname («Laziz FAYED.»)
    if sign_raw and not signatories:
        lines = [x for x in sign_raw if not x.startswith("<table")]
        if lang == "fr":
            group = []
            for x in lines:
                group.append(x)
                if x.endswith(".") and re.search(r"\b[A-ZÀ-Ý'\-]{3,}\b", x):
                    signatories.append({"role": " ".join(group[:-1]).rstrip(",") or None, "name": group[-1].rstrip(".")})
                    group = []
            if group and not signatories:
                signatories = [{"role": " ".join(group[:-1]) or None, "name": group[-1]}]
        elif len(lines) == 1:
            signatories = [{"role": None, "name": lines[0]}]
        elif lines:
            signatories = [{"role": " ".join(lines[:-1]), "name": lines[-1]}]
    for s in signatories:
        if s.get("role") and (m := re.match(r"^(عن الوزير الأول|عن رئيس الجمهورية|P\.?\s*le Premier ministre|Pour le)[^،,]*[،,]?\s*(وبتفويض منه[،,]?)?\s*", s["role"])):
            s["on_behalf_of"] = plain(m.group(1))
    return {"parts": parts, "signatories": signatories, "sign_place": sign_place,
            "signature_raw": "\n".join(sign_raw) or None}


def mixed_columns(text: str, lang: str) -> bool:
    """Two columns read across ('… Vu le décret … Art. 3. —' in one paragraph)."""
    rx = r"[^\n]{25,}\s(Vu l[ae']|Art\.\s*\d+\s*\.?\s*—)" if lang == "fr" else r"[^\n]{25,}\s[–-]\s(و?بمقتضى|و?بناء على)"
    return len(re.findall(rx, text)) >= 2


def parse_md(path: Path) -> dict:
    """One issue's Markdown -> {issue meta, sommaire entries, texts with parts}."""
    md = path.read_text(encoding="utf-8")
    meta = front_matter(md)
    lang = meta.get("lang") or ("ar" if path.name.startswith("A") else "fr")
    blocks = blocks_of(md)
    issue = {
        "stem": path.stem, "lang": lang, "year": int(path.parent.name), "number": int(path.stem[-3:]),
        "date": meta.get("date"), "date_hijri": meta.get("date_hijri"), "pages": int(meta.get("pages", 0) or 0),
        "md_path": str(path.relative_to(ROOT)).replace("\\", "/"),
    }
    sommaire, texts = [], []
    rubric = authority = None
    pending_authority = None
    cur = None
    started = False
    mixed_pages = set()

    def close():
        nonlocal cur
        if cur:
            body = split_text_body(cur["title"], cur.pop("blocks"), lang)
            cur.update(body)
            texts.append(cur)
        cur = None

    for i, b in enumerate(blocks):
        if b["kind"] == "heading" and b["level"] == 4 and cur is not None:
            # «Arrête :», «Décrète :» or a bold line inside a text is not a new text
            title = plain(b["text"])
            pt = parse_title(title, lang)
            if (ENACT_AR if lang == "ar" else ENACT_FR).match(title) or title.rstrip().endswith(":") \
                    or not pt["type_code"] or (not pt["signed_date"] and not pt["number"] and len(title) < 60
                                               and pt["type_code"] != "convention"):
                cur["blocks"].append({"kind": "para", "text": f"**{title}**", "page": b["page"]})
                continue
        if b["kind"] == "heading" and b["level"] == 4:
            close()
            started = True
            if pending_authority is not None:
                authority, pending_authority = pending_authority, None
            title = plain(b["text"])
            cur = {"title": title, "page_start": b["page"], "section": rubric, "authority": authority,
                   "blocks": [], **parse_title(title, lang)}
            continue
        if b["kind"] == "heading" or (b["kind"] == "para" and is_bold_line(b["text"]) and len(plain(b["text"])) < 160):
            kind = classify_heading(b["text"], lang)
            if kind == "garbage":
                continue
            if kind == "sommaire":
                continue
            if kind == "rubric":
                close()
                rubric = plain(b["text"])
                authority = pending_authority = None
                continue
            if kind == "authority":
                # an authority heading opens a new group only if a text title follows soon
                nxt = [x for x in blocks[i + 1:i + 4] if x["kind"] in ("heading", "para")]
                if not started or any(x["kind"] == "heading" and x["level"] == 4 for x in nxt):
                    close()
                    pending_authority = plain(b["text"])
                    continue
        if not started:
            p = plain(b["text"])
            if b["kind"] == "para" and type_code(p, lang):
                pg = re.search(r"…\s*(\d+)\s*$", p)
                sommaire.append({"text": re.sub(r"\s*…\s*\d*\s*$", "", p), "page": int(pg.group(1)) if pg else None,
                                 "section": rubric, "authority": pending_authority or authority,
                                 "type_code": type_code(p, lang)})
            continue
        if cur is not None:
            cur["blocks"].append(b)
            if b["kind"] == "para" and mixed_columns(b["text"], lang):
                mixed_pages.add(b["page"])
    close()

    for k, t in enumerate(texts):
        t["order"] = k + 1
        pages = [p["page"] for p in t["parts"] if p.get("page")] + [t["page_start"]]
        t["page_end"] = max(p for p in pages if p) if any(pages) else t["page_start"]
    issue["sommaire_count"] = len(sommaire)
    issue["mixed_column_pages"] = sorted(p for p in mixed_pages if p)
    return {"issue": issue, "sommaire": sommaire, "texts": texts}


def parse_all_md(langs=("ar", "fr"), years=range(2020, 2027), limit: int | None = None) -> None:
    t0 = time.time()
    files = [f for lang in langs for y in years for f in sorted((MD_DIR / lang / str(y)).glob("*.md"))]
    if limit:
        files = files[:limit]
    log.info("parsing %d markdown files", len(files))
    tot = Counter()
    for i, f in enumerate(files, 1):
        try:
            r = parse_md(f)
        except Exception as e:                                       # never stop the batch
            log.error("[%d/%d] %s FAILED %s: %s", i, len(files), f.name, type(e).__name__, e)
            tot["failed"] += 1
            continue
        lang, year = r["issue"]["lang"], r["issue"]["year"]
        write_json(STAGE / "md" / lang / str(year) / (f.stem + ".json"), r)
        n_art = sum(p["kind"] == "article" for t in r["texts"] for p in t["parts"])
        bad = sum(not t["title_ok"] for t in r["texts"])
        tot["files"] += 1; tot["texts"] += len(r["texts"]); tot["articles"] += n_art
        msg = (f"[{i}/{len(files)}] {f.stem}: {len(r['texts'])} texts, {n_art} articles, "
               f"sommaire {len(r['sommaire'])}")
        if bad:
            msg += f", {bad} broken titles"
        if r["issue"]["mixed_column_pages"]:
            msg += f", mixed columns p{r['issue']['mixed_column_pages']}"
        (log.warning if bad or r["issue"]["mixed_column_pages"] or not r["texts"] else log.info)(msg)
    log.info("stage 2 done: %s in %.1fs", dict(tot), time.time() - t0)


# =============================================================== 3. merge site + md
def text_key(lang: str, t: dict, issue: dict) -> str:
    """Stable id: from the number when there is one, else issue + page + title fingerprint."""
    if t.get("number") and t.get("type_code") and re.match(r"^\d+-\d+$", t["number"]):
        return f"{lang}-{t['type_code']}-{t['number']}"
    basis = t.get("site_id") or t.get("title") or ""
    return f"{lang}-{issue['year']}-{issue['number']:03d}-p{t.get('page_start') or 0}-{short_hash(basis)}"


def match_score(md: dict, site: dict) -> float:
    s = 0.0
    if md.get("number") and site.get("number"):
        if md["number"] == site["number"]:
            s += 10
        else:
            return -99
    if md.get("type_code") and site.get("type_code"):
        s += 3 if md["type_code"] == site["type_code"] else -3
    if md.get("signed_date") and site.get("signed_date"):
        s += 4 if md["signed_date"] == site["signed_date"] else -2
    if md.get("page_start") and site.get("jo_page"):
        d = abs(md["page_start"] - site["jo_page"])
        s += 3 if d == 0 else 1.5 if d == 1 else -2 if d > 2 else 0
    s += 6 * similarity(md.get("subject") or md.get("title") or "", site.get("abstract") or "")
    return s


def assign(md_texts: list[dict], site_texts: list[dict], threshold: float = 6.0) -> dict[int, dict]:
    """One-to-one: best scoring pairs first, never below the threshold."""
    pairs = sorted(((match_score(m, s), i, j) for i, m in enumerate(md_texts) for j, s in enumerate(site_texts)),
                   reverse=True)
    used_m, used_s, out = set(), set(), {}
    for sc, i, j in pairs:
        if sc < threshold:
            break
        if i in used_m or j in used_s:
            continue
        used_m.add(i); used_s.add(j)
        out[i] = {"site": site_texts[j], "score": round(sc, 1)}
    return out


def pair_twins(ar_texts: list[dict], fr_texts: list[dict]) -> dict[int, int]:
    """French text index -> Arabic text index: same number, else same type + date in order."""
    out, used = {}, set()
    by_num = {t["number"]: k for k, t in enumerate(ar_texts) if t.get("number")}
    for i, f in enumerate(fr_texts):
        if f.get("number") and f["number"] in by_num and by_num[f["number"]] not in used:
            out[i] = by_num[f["number"]]; used.add(out[i])
    groups = defaultdict(list)
    for k, t in enumerate(ar_texts):
        if k not in used:
            groups[(t.get("type_code"), t.get("signed_date"))].append(k)
    for i, f in enumerate(fr_texts):
        if i in out:
            continue
        g = groups.get((f.get("type_code"), f.get("signed_date")))
        if g:
            out[i] = g.pop(0); used.add(out[i])
    return out


def blocks_from_parts(parts: list[dict]) -> list[dict]:
    """Rebuild blocks from parts (to re-split a text)."""
    out = []
    for p in parts:
        for c in re.split(r"\n\s*\n", p["text"]):
            if c.strip():
                out.append({"kind": "table" if c.startswith("<table") else "para", "text": c, "page": p.get("page")})
    return out


def recover_missing(texts: list[dict], wanted: list[dict], lang: str) -> list[str]:
    """A title glued into another paragraph (two columns read across) hides a whole text
    inside the previous one. For every numbered text the site (or the Arabic twin) knows
    but our parse does not, find its title inside the issue and split the text there."""
    have = {t.get("number") for t in texts}
    recovered = []
    for w in wanted:
        num = w.get("number")
        if not num or num in have or not re.match(r"^\d+-\d+$", num):
            continue
        a, b = num.split("-")
        sp = r"[\s*]*"
        if lang == "ar":
            rx = re.compile(rf"(?:(?:مرسوم|قرار|قانون|أمر)[\s*]+(?:\S+[\s*]+)?)?رقم{sp}{a}{sp}-{sp}{b}{sp}مؤر")
        else:
            rx = re.compile(rf"(?:(?:D[ée]cret|Arr[êe]t[ée]|Loi|Ordonnance)[\s*]+(?:\S+[\s*]+)?)?n°{sp}{a}{sp}-{sp}{b}{sp}du", re.I)
        page = w.get("page")
        for ti, t in enumerate(texts):
            if page and t.get("page_start") and not (t["page_start"] - 1 <= page <= (t.get("page_end") or t["page_start"]) + 1):
                continue
            blocks = blocks_from_parts(t.get("parts", []))
            hit = next(((k, m) for k, bl in enumerate(blocks) if bl["kind"] == "para" and (m := rx.search(bl["text"]))), None)
            if not hit:
                continue
            k, m = hit
            before = blocks[:k] + ([{**blocks[k], "text": blocks[k]["text"][:m.start()]}] if blocks[k]["text"][:m.start()].strip() else [])
            after = [{**blocks[k], "text": blocks[k]["text"][m.start():]}] + blocks[k + 1:]
            title = plain(after[0]["text"])[:400]
            t.update(split_text_body(t["title"], before, lang))
            new = {"title": title, "page_start": after[0]["page"], "section": t.get("section"),
                   "authority": t.get("authority"), **parse_title(title, lang)}
            new["number"] = num
            new.update(split_text_body(title, after[1:], lang))
            new["recovered"] = True
            texts.insert(ti + 1, new)
            have.add(num)
            recovered.append(num)
            break
    for k, t in enumerate(texts):
        t["order"] = k + 1
        pages = [p["page"] for p in t.get("parts", []) if p.get("page")] + [t.get("page_start")]
        pages = [p for p in pages if p]
        t["page_end"] = max(pages) if pages else t.get("page_start")
    return recovered


def merge_issue(stage_ar: dict | None, stage_fr: dict | None, site_by_issue: dict) -> list[dict]:
    """-> final issue documents (ar, fr), with quality notes inside."""
    docs = []
    ar_doc = None
    if stage_ar:
        iss = stage_ar["issue"]
        site_list = sorted(site_by_issue.get((iss["year"], iss["number"]), []),
                           key=lambda s: (s.get("jo_page") or 0, s["site_id"]))
        rec_ar = recover_missing(stage_ar["texts"], [{"number": s["number"], "page": s["jo_page"]} for s in site_list], "ar")
        m = assign(stage_ar["texts"], site_list)
        quality = []
        texts = []
        matched_sites = set()
        for i, t in enumerate(stage_ar["texts"]):
            rec = {**t, "lang": "ar", "source": "md_only", "site_id": None, "site_score": None,
                   "flags": ["recovered_by_split"] if t.pop("recovered", False) else []}
            if i in m:
                s = m[i]["site"]; matched_sites.add(s["site_id"])
                rec.update(source="site+md", site_id=s["site_id"], site_score=m[i]["score"])
                # the site wins where it has a value; disagreements are recorded
                for field, sval in (("type_code", s["type_code"]), ("number", s["number"]),
                                    ("signed_date", s["signed_date"])):
                    if sval and t.get(field) and sval != t[field]:
                        quality.append({"text": i, "problem": f"{field}_differs", "detail": f"md={t[field]} site={sval}"})
                    if sval:
                        rec[field] = sval
                rec["type_ar"] = s["type"]
                rec["ministry"] = s["ministry"]
                rec["summary"] = s["abstract"] or rec.get("subject")
                rec["site_page"] = s["jo_page"]
                rec["flagged_amended"] = s["flagged_amended"]
                if not t["title_ok"]:
                    rec["flags"].append("title_repaired_from_site")
                    rec["action"] = action_of(s["abstract"] or "", "ar")
                if s["jo_page"] and t["page_start"] and abs(s["jo_page"] - t["page_start"]) > 1:
                    quality.append({"text": i, "problem": "page_differs",
                                    "detail": f"md p{t['page_start']} site p{s['jo_page']}"})
            else:
                rec["summary"] = t.get("subject")
                if not t["title_ok"]:
                    rec["flags"].append("broken_title")
                    quality.append({"text": i, "problem": "broken_title", "detail": t["title"][:120]})
            texts.append(rec)
        # site texts not found in the markdown: kept as metadata-only texts, never dropped
        for s in site_list:
            if s["site_id"] in matched_sites:
                continue
            texts.append({
                "title": s["title"], "lang": "ar", "source": "site_only", "site_id": s["site_id"],
                "type_code": s["type_code"], "type_ar": s["type"], "number": s["number"],
                "signed_date": s["signed_date"], "ministry": s["ministry"], "summary": s["abstract"],
                "action": action_of(s["abstract"] or "", "ar"), "page_start": s["jo_page"], "page_end": s["jo_page"],
                "site_page": s["jo_page"], "section": None, "authority": s["ministry"], "parts": [],
                "signatories": [], "flags": ["no_content"], "order": 10_000 + len(texts),
            })
            quality.append({"text": len(texts) - 1, "problem": "site_text_not_in_md",
                            "detail": f"p{s['jo_page']} {s['title']}"})
        for num in rec_ar:
            quality.append({"text": next(i for i, t in enumerate(texts) if t.get("number") == num),
                            "problem": "text_recovered_by_split", "detail": num})
        ar_doc = finish_doc(iss, "ar", texts, quality, stage_ar["sommaire"])
        docs.append(ar_doc)
    if stage_fr:
        iss = stage_fr["issue"]
        quality, texts = [], []
        rec_fr = recover_missing(stage_fr["texts"], [{"number": t.get("number"), "page": None} for t in ar_doc["texts"]]
                                 if ar_doc else [], "fr")
        twins = pair_twins(ar_doc["texts"], stage_fr["texts"]) if ar_doc else {}
        for i, t in enumerate(stage_fr["texts"]):
            rec = {**t, "lang": "fr", "source": "md_only", "site_id": None, "summary": t.get("subject"),
                   "flags": ["recovered_by_split"] if t.pop("recovered", False) else []}
            if t.get("number") in rec_fr:
                quality.append({"text": i, "problem": "text_recovered_by_split", "detail": t["number"]})
            if not t["title_ok"]:
                rec["flags"].append("broken_title")
                quality.append({"text": i, "problem": "broken_title", "detail": t["title"][:120]})
            if i in twins:
                a = ar_doc["texts"][twins[i]]
                rec["twin_id"] = a["text_id"]
                a["twin_id"] = None                      # filled below once the French id exists
                if a.get("site_id"):                     # official metadata shared with the twin
                    rec["site_id"] = a["site_id"]; rec["source"] = "site(twin)+md"
                    for f in ("number", "signed_date", "type_code"):
                        if a.get(f) and t.get(f) and a[f] != t[f]:
                            quality.append({"text": i, "problem": f"{f}_differs_from_ar", "detail": f"fr={t[f]} ar={a[f]}"})
                        rec[f] = a.get(f) or t.get(f)
                    rec["ministry_ar"] = a.get("ministry")
            texts.append(rec)
        fr_doc = finish_doc(iss, "fr", texts, quality, stage_fr["sommaire"])
        for i, j in twins.items():
            ar_doc["texts"][j]["twin_id"] = fr_doc["texts"][i]["text_id"]
        if ar_doc:
            unpaired = len(fr_doc["texts"]) - len(twins)
            if unpaired:
                fr_doc["quality"].append({"text": None, "problem": "unpaired_with_ar", "detail": f"{unpaired} texts"})
        docs.append(fr_doc)
    return docs


def finish_doc(iss: dict, lang: str, texts: list[dict], quality: list[dict], sommaire: list[dict]) -> dict:
    issue_id = f"{lang}-{iss['year']}-{iss['number']:03d}"
    pdf = (f"https://www.joradp.dz/FTP/{'jo-arabe' if lang == 'ar' else 'JO-FRANCAIS'}/{iss['year']}/"
           f"{'A' if lang == 'ar' else 'F'}{iss['year']}{iss['number']:03d}.pdf")
    seen = Counter()
    for t in texts:
        tid = text_key(lang, t, iss)
        seen[tid] += 1
        t["text_id"] = tid if seen[tid] == 1 else f"{tid}-{seen[tid]}"
        t["issue_id"] = issue_id
        t["page_url"] = f"{pdf}#page={t.get('page_start') or 1}"
        t.setdefault("parts", [])
        # article checks: order and duplicates
        nos = [article_int(p["no"]) for p in t["parts"] if p["kind"] == "article" and "bis" not in p["no"]]
        nos = [n for n in nos if n is not None]
        if nos and (nos != sorted(nos) or len(set(nos)) != len(nos) or nos[0] != 1 or nos[-1] - nos[0] + 1 != len(nos)):
            quality.append({"text": texts.index(t), "problem": "article_sequence", "detail": str(nos[:30])})
            t["flags"].append("article_sequence")
        # parts ids
        k = Counter()
        for p in t["parts"]:
            kind = p["kind"]
            if kind == "article":
                pid = f"a{p['no']}"
            else:
                k[kind] += 1
                pid = f"{kind[:3]}{k[kind]}"
            p["part_id"] = f"{t['text_id']}~{pid}"
            k[pid] += 1
            if k[pid] > 1:
                p["part_id"] += f"-{k[pid]}"
        if t["source"] != "site_only" and (t.get("type_code") or "").startswith("decret") and not t.get("signatories") \
                and t.get("section") not in ("مراسيم فرديّة", "مراسيم فردية", "DECISIONS INDIVIDUELLES") and t["parts"]:
            t["flags"].append("no_signature")
        if t["source"] != "site_only" and not t["parts"]:
            t["flags"].append("empty_body")
    for q in quality:
        q["text_id"] = texts[q["text"]]["text_id"] if isinstance(q.get("text"), int) and q["text"] < len(texts) else None
        q.pop("text", None)
    for p in iss.get("mixed_column_pages", []):
        quality.append({"text_id": None, "problem": "mixed_columns", "detail": f"page {p}"})
    n_md = sum(t["source"] != "site_only" for t in texts)
    if sommaire and abs(len(sommaire) - n_md) > max(1, 0.1 * n_md):
        quality.append({"text_id": None, "problem": "sommaire_count_differs",
                        "detail": f"sommaire {len(sommaire)} vs body {n_md}"})
    return {"issue_id": issue_id, "lang": lang, **{k: iss[k] for k in ("year", "number", "date", "date_hijri", "pages", "md_path")},
            "pdf_url": pdf, "twin_issue_id": f"{'fr' if lang == 'ar' else 'ar'}-{iss['year']}-{iss['number']:03d}",
            "build_version": BUILD_VERSION, "texts": texts, "sommaire": sommaire, "quality": quality}


def merge_all(years=range(2020, 2027), limit: int | None = None) -> None:
    t0 = time.time()
    site = read_json(STAGE / "site_texts.json")
    by_issue = defaultdict(list)
    for s in site.values():
        if s["jo_year"] and s["jo_issue"]:
            by_issue[(s["jo_year"], s["jo_issue"])].append(s)
    keys = sorted({(int(p.parent.name), p.stem[1:]) for lang in ("ar", "fr") for y in years
                   for p in (STAGE / "md" / lang / str(y)).glob("*.json")})
    if limit:
        keys = keys[:limit]
    log.info("merging %d issues (site catalogue covers %d issues)", len(keys), len(by_issue))
    tot = Counter()
    for i, (year, rest) in enumerate(keys, 1):
        fa, ff = STAGE / "md" / "ar" / str(year) / f"A{rest}.json", STAGE / "md" / "fr" / str(year) / f"F{rest}.json"
        sa = read_json(fa) if fa.exists() else None
        sf = read_json(ff) if ff.exists() else None
        # the issue date: its own header, else the other edition's, else the site catalogue's
        dates = [d for d in ((sa or {}).get("issue", {}).get("date"), (sf or {}).get("issue", {}).get("date"),
                             *[s.get("jo_date") for s in by_issue.get((year, int(rest[4:])), [])]) if d]
        issue_date = dates[0] if dates else None
        if issue_date and not (COLLECTION_START <= issue_date <= COLLECTION_END):
            log.warning("[%d/%d] %s dated %s: outside %s..%s, left out", i, len(keys), rest, issue_date,
                        COLLECTION_START, COLLECTION_END)
            for lang, p in (("ar", "A"), ("fr", "F")):            # a previous build may have written it
                (JSON_DIR / lang / str(year) / f"{p}{rest}.json").unlink(missing_ok=True)
            tot["out_of_scope"] += 1
            continue
        if not issue_date:
            log.warning("[%d/%d] %s: no date found anywhere, kept", i, len(keys), rest)
        for st in (sa, sf):
            if st and not st["issue"].get("date") and issue_date:
                st["issue"]["date"] = issue_date
        try:
            docs = merge_issue(sa, sf, by_issue)
        except Exception as e:
            log.exception("[%d/%d] %s FAILED: %s", i, len(keys), rest, e)
            tot["failed"] += 1
            continue
        for d in docs:
            write_json(JSON_DIR / d["lang"] / str(year) / f"{'A' if d['lang'] == 'ar' else 'F'}{rest}.json", d)
            src = Counter(t["source"] for t in d["texts"])
            tot.update({f"{d['lang']}:{k}": v for k, v in src.items()})
            twins = sum(bool(t.get("twin_id")) for t in d["texts"])
            tot[f"{d['lang']}:with_twin"] += twins
            probs = Counter(q["problem"] for q in d["quality"])
            msg = f"[{i}/{len(keys)}] {d['issue_id']}: {len(d['texts'])} texts {dict(src)}, {twins} paired"
            if probs:
                msg += f" | issues {dict(probs)}"
            (log.warning if probs.get("site_text_not_in_md") or probs.get("broken_title") else log.info)(msg)
    log.info("stage 3 done: %s in %.1fs", dict(tot), time.time() - t0)


# =============================================================== 4. links
REL_VERBS_AR = [(r"يعدّ?ل ويتمّ?م|تعدّ?ل وتتمّ?م|تعدل وتتمم", "amends"), (r"تعدّ?ل|يعدّ?ل|معدّ?لة", "amends"),
                (r"تتمّ?م|يتمّ?م", "completes"), (r"تلغى|يلغى|تُلغى|ألغيت|يلغي", "repeals")]
REL_VERBS_FR = [(r"modifi[ée]e?s?", "amends"), (r"compl[ée]t[ée]e?s?", "completes"), (r"abrog[ée]e?s?", "repeals")]
TARGET_ART_AR = re.compile(r"(?:أحكام\s+)?(?:المادة|المادتين|المواد)\s+([0-9]+(?:\s*مكرّ?ر(?:\s*[0-9]+)?)?)")
TARGET_ART_FR = re.compile(r"(?:l')?articles?\s+([0-9]+(?:\s*(?:bis|ter|quater))?)", re.I)


def build_links(years=range(2020, 2027)) -> None:
    """Site links (between site ids) + links parsed from titles, visas and amending articles,
    resolved to our text ids when the target is in the base."""
    t0 = time.time()
    docs = [read_json(p) for lang in ("ar", "fr") for y in years for p in sorted((JSON_DIR / lang / str(y)).glob("*.json"))]
    by_site = defaultdict(dict)            # site_id -> {lang: text_id}
    by_num, by_date = {}, defaultdict(list)
    for d in docs:
        for t in d["texts"]:
            if t.get("site_id"):
                by_site[t["site_id"]].setdefault(d["lang"], t["text_id"])
            if t.get("number") and t.get("type_code"):
                by_num[(d["lang"], t["type_code"], t["number"])] = t["text_id"]
            if t.get("signed_date") and t.get("type_code"):
                by_date[(d["lang"], t["type_code"], t["signed_date"])].append(t["text_id"])
    log.info("indexed %d issue files, %d site ids", len(docs), len(by_site))

    def resolve(lang, ref):
        if ref.get("number") and ref.get("type_code"):
            hit = by_num.get((lang, ref["type_code"], ref["number"]))
            if hit:
                return hit
            # «المرسوم» without the kind: try every decree kind
            for code in ("decret_executif", "decret_presidentiel", "decret"):
                if ref["type_code"] == "decret" and (hit := by_num.get((lang, code, ref["number"]))):
                    return hit
        if ref.get("date") and ref.get("type_code"):
            c = by_date.get((lang, ref["type_code"], ref["date"]), [])
            if len(c) == 1:
                return c[0]
        return None

    links = []
    for l in read_json(STAGE / "site_links.json"):            # official links, both languages
        a, b = by_site.get(l["from_site"], {}), by_site.get(l["to_site"], {})
        for lang in ("ar", "fr"):
            if a.get(lang):
                links.append({"from_text": a[lang], "relation": l["relation"], "to_text": b.get(lang),
                              "to_ref": None if b.get(lang) else f"site:{l['to_site']}", "source": "site",
                              "confidence": "high", "from_article": None, "to_article": None,
                              "new_wording": None, "effective_date": None})
    n_site = len(links)

    for d in docs:
        lang = d["lang"]
        for t in d["texts"]:
            if t["source"] == "site_only":
                continue
            base = {"from_text": t["text_id"], "effective_date": d.get("date"), "from_article": None,
                    "to_article": None, "new_wording": None}
            # title: «يعدل ويتمم المرسوم التنفيذي رقم 22-298…»
            rel = ACTION_TO_RELATION.get(t.get("action"))
            if rel:
                refs = find_refs(t.get("summary") or t.get("subject") or "", lang)
                if refs:
                    r = refs[0]
                    links.append({**base, "relation": rel, "to_text": resolve(lang, r), "to_ref": r["raw"],
                                  "to_type": r["type_code"], "to_number": r["number"], "to_date": r["date"],
                                  "source": "title", "confidence": "high"})
            for p in t["parts"]:
                if p["kind"] == "visa":
                    for r in find_refs(p["text"], lang)[:1]:
                        links.append({**base, "relation": "based_on", "to_text": resolve(lang, r), "to_ref": r["raw"],
                                      "to_type": r["type_code"], "to_number": r["number"], "to_date": r["date"],
                                      "source": "visa", "confidence": "high", "from_part": p["part_id"]})
                elif p["kind"] == "article":
                    links += article_links(p, lang, base, resolve)
    # a text never modifies / cites itself (an article quoting its own text, a bad source row)
    n_self = sum(l["from_text"] == l.get("to_text") for l in links)
    links = [l for l in links if l["from_text"] != l.get("to_text")]
    log.info("self-links dropped: %d", n_self)
    # one row per (from, relation, to, articles, source)
    uniq = {}
    for l in links:
        k = (l["from_text"], l["relation"], l.get("to_text") or l.get("to_ref"), l.get("from_article"), l.get("to_article"), l["source"])
        uniq.setdefault(k, l)
    links = list(uniq.values())
    write_json(STAGE / "links.json", links)
    c = Counter((l["source"], l["relation"]) for l in links)
    log.info("links: %d (site %d) resolved to a text in the base: %d", len(links), n_site,
             sum(bool(l.get("to_text")) for l in links))
    for k, v in sorted(c.items()):
        log.info("   %-8s %-12s %d", k[0], k[1], v)
    log.info("stage 4 done in %.1fs", time.time() - t0)


def article_links(p: dict, lang: str, base: dict, resolve) -> list[dict]:
    """«تعدل أحكام المادة 5 من المرسوم التنفيذي رقم 22-298… وتحرر كما يأتي: «…»»"""
    text = plain(p["text"])
    lab = article_label(p["text"], lang)
    if lab:                                   # drop «المادة 3 :» itself, or it is read as a target
        text = re.sub(r"^\s*\S+\s+\S+(\s*مكرّ?ر(\s*\d+)?)?\s*[:：.\-–—]+\s*", "", text) if lang == "ar" else \
            re.sub(r"^\s*(Article|Art\.?)\s*\S+(\s*(bis|ter|quater))?\s*\.?\s*[—–\-:.]+\s*", "", text, flags=re.I)
    head = text[:400]
    out = []
    for pat, rel in (REL_VERBS_AR if lang == "ar" else REL_VERBS_FR):
        if not re.search(pat, head):
            continue
        refs = find_refs(head, lang)
        if not refs:
            break
        r = refs[0]
        arts = []
        for m_ in (TARGET_ART_AR if lang == "ar" else TARGET_ART_FR).finditer(head[: r["start"] + 20]):
            arts.append(m_.group(1))
            # «المواد 7 و14 و20» / «articles 7, 14 et 20»
            tail = head[m_.end(): r["start"]]
            more = re.match(r"((?:\s*(?:و|،|,|et)\s*[0-9]+(?:\s*(?:مكرّ?ر|bis))?)+)", tail)
            if more:
                arts += re.findall(r"[0-9]+(?:\s*(?:مكرّ?ر|bis))?", more.group(1))
        wording = None
        if (m := re.search(r"(كما يأتي|كما يلي|comme suit|ainsi r[ée]dig[ée]s?)\s*[:：]?\s*(.+)$", text, re.S)):
            wording = m.group(2).strip()[:6000]
        for a in (arts or [None]):
            out.append({**base, "relation": rel, "to_text": resolve(lang, r), "to_ref": r["raw"],
                        "to_type": r["type_code"], "to_number": r["number"], "to_date": r["date"],
                        "from_article": p["no"],
                        "to_article": re.sub(r"\s*مكرّ?ر\s*", "bis", a).replace(" ", "").lower() if a else None,
                        "new_wording": wording, "source": "article", "confidence": "medium",
                        "from_part": p["part_id"]})
        break
    return out


# =============================================================== 5. database
SCHEMA = """
PRAGMA journal_mode=OFF;
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE issues(issue_id TEXT PRIMARY KEY, lang TEXT, year INT, number INT, date TEXT, date_hijri TEXT,
  pages INT, pdf_url TEXT, md_path TEXT, twin_issue_id TEXT, sommaire_count INT);
CREATE TABLE authorities(authority_id INTEGER PRIMARY KEY, name TEXT UNIQUE, lang TEXT);
CREATE TABLE texts(text_id TEXT PRIMARY KEY, issue_id TEXT REFERENCES issues, lang TEXT, site_id TEXT,
  type_code TEXT, type_label TEXT, number TEXT, signed_date TEXT, section TEXT, action TEXT, summary TEXT,
  title_full TEXT, page_start INT, page_end INT, page_url TEXT, twin_text_id TEXT, source TEXT,
  sign_place TEXT, signature_raw TEXT, flagged_amended INT, plural INT, ord INT, flags TEXT, site_score REAL);
CREATE TABLE text_authorities(text_id TEXT REFERENCES texts, authority_id INT REFERENCES authorities, role TEXT);
CREATE TABLE signatories(text_id TEXT REFERENCES texts, ord INT, role TEXT, name TEXT, on_behalf_of TEXT);
CREATE TABLE parts(part_id TEXT PRIMARY KEY, text_id TEXT REFERENCES texts, kind TEXT, label TEXT,
  article_no TEXT, chapter_path TEXT, content TEXT, page INT, ord INT);
-- rowid of a passage = rowid of its row in passages_fts (search copy: normalised + prefixes cut)
CREATE TABLE passages(rid INTEGER PRIMARY KEY, passage_id TEXT UNIQUE, part_id TEXT REFERENCES parts,
  text_id TEXT REFERENCES texts, lang TEXT, kind TEXT, header TEXT, content TEXT, page INT, page_url TEXT, hash TEXT);
CREATE TABLE links(link_id INTEGER PRIMARY KEY, from_text TEXT, relation TEXT, to_text TEXT, to_ref TEXT,
  to_type TEXT, to_number TEXT, to_date TEXT, from_article TEXT, to_article TEXT, from_part TEXT,
  new_wording TEXT, effective_date TEXT, source TEXT, confidence TEXT);
CREATE TABLE quality(issue_id TEXT, text_id TEXT, problem TEXT, detail TEXT);
CREATE VIRTUAL TABLE passages_fts USING fts5(header, body, content='', tokenize='unicode61 remove_diacritics 2');
"""
MAX_PASSAGE = 2500


def passages_of(t: dict, d: dict) -> list[dict]:
    """Parts -> retrievable passages: one per article (long ones split), one per table row
    (with its header), visas grouped, paragraphs as they are. Signatures are not passages."""
    head = " ".join(x for x in [
        t.get("type_label") or t.get("type_code"), t.get("number") and f"{'رقم' if d['lang'] == 'ar' else 'n°'} {t['number']}",
        t.get("signed_date") and f"({t['signed_date']})"] if x)
    out = []
    visas = [p for p in t["parts"] if p["kind"] == "visa"]
    if visas:
        out.append({"part": visas[0], "kind": "visa", "header": f"{head} – visas",
                    "content": "\n".join(plain(p["text"]) for p in visas)})
    for p in t["parts"]:
        kind = p["kind"]
        if kind in ("visa", "chapter", "enacting", "preamble"):
            continue
        h = head + (f" – {p.get('label')}" if p.get("label") else "") + (f" – {p['chapter']}" if p.get("chapter") else "")
        if kind in ("table", "annex") and p["text"].startswith("<table"):
            header, rows = table_rows(p["text"])
            for r in rows:
                cells = [f"{header[i]}: {c}" if i < len(header) and header[i] else c for i, c in enumerate(r)]
                out.append({"part": p, "kind": "table_row", "header": h, "content": " | ".join(cells)})
            continue
        text = plain(re.sub(r"<table.*?</table>", lambda m: " | ".join(" ; ".join(r) for r in table_rows(m.group(0))[1]),
                            p["text"], flags=re.S))
        if not text:
            continue
        if len(text) <= MAX_PASSAGE:
            out.append({"part": p, "kind": kind, "header": h, "content": text})
        else:                                           # split on sentences, with a little overlap
            sents = re.split(r"(?<=[.؛;:])\s+", text)
            buf = ""
            for s in sents:
                if len(buf) + len(s) > MAX_PASSAGE and buf:
                    out.append({"part": p, "kind": kind, "header": h, "content": buf.strip()})
                    buf = buf[-200:]
                buf += " " + s
            if buf.strip():
                out.append({"part": p, "kind": kind, "header": h, "content": buf.strip()})
    if t["source"] == "site_only":                       # no content: the summary is still findable
        out.append({"part": None, "kind": "summary", "header": head, "content": t.get("summary") or t.get("title") or ""})
    return out


def search(query: str, lang: str | None = None, k: int = 10, path: Path | None = None) -> list[dict]:
    """Keyword search (BM25) over passages, with the same normalisation as the index."""
    con = sqlite3.connect(Path(path or DB_PATH))
    con.row_factory = sqlite3.Row
    terms = " OR ".join(f'"{w}"' for w in stem_light(query).split() if len(w) > 1)
    if not terms:
        return []
    sql = ("SELECT p.passage_id, p.text_id, p.lang, p.header, p.content, p.page_url, bm25(passages_fts) AS score "
           "FROM passages_fts JOIN passages p ON p.rid = passages_fts.rowid WHERE passages_fts MATCH ? "
           + ("AND p.lang = ? " if lang else "") + "ORDER BY score LIMIT ?")
    rows = con.execute(sql, (terms, lang, k) if lang else (terms, k)).fetchall()
    con.close()
    return [dict(r) for r in rows]


def build_database(years=range(2020, 2027), path: Path | None = None) -> None:
    path = Path(path or DB_PATH)
    t0 = time.time()
    tmp = path.with_suffix(".sqlite.part")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    con.executescript(SCHEMA)
    authorities = {}
    files = [p for lang in ("ar", "fr") for y in years for p in sorted((JSON_DIR / lang / str(y)).glob("*.json"))]
    log.info("writing %d issue files into %s", len(files), path.name)
    n = Counter()
    for i, f in enumerate(files, 1):
        d = read_json(f)
        con.execute("INSERT INTO issues VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (d["issue_id"], d["lang"], d["year"], d["number"], d["date"], d["date_hijri"], d["pages"],
                     d["pdf_url"], d["md_path"], d["twin_issue_id"], len(d["sommaire"])))
        for t in d["texts"]:
            t["type_label"] = t.get("type_ar") if d["lang"] == "ar" and t.get("type_ar") else None
            con.execute("INSERT OR REPLACE INTO texts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (t["text_id"], d["issue_id"], d["lang"], t.get("site_id"), t.get("type_code"), t.get("type_label"),
                         t.get("number"), t.get("signed_date"), t.get("section"), t.get("action"), t.get("summary"),
                         t.get("title"), t.get("page_start"), t.get("page_end"), t.get("page_url"), t.get("twin_id"),
                         t["source"], t.get("sign_place"), t.get("signature_raw"), int(bool(t.get("flagged_amended"))),
                         int(bool(t.get("plural"))), t.get("order"), json.dumps(t.get("flags", []), ensure_ascii=False),
                         t.get("site_score")))
            for role, name in (("authority", t.get("authority")), ("ministry", t.get("ministry"))):
                if name:
                    if name not in authorities:
                        authorities[name] = len(authorities) + 1
                        con.execute("INSERT INTO authorities VALUES (?,?,?)", (authorities[name], name, d["lang"]))
                    con.execute("INSERT INTO text_authorities VALUES (?,?,?)", (t["text_id"], authorities[name], role))
            for k, s in enumerate(t.get("signatories", []), 1):
                con.execute("INSERT INTO signatories VALUES (?,?,?,?,?)",
                            (t["text_id"], k, s.get("role"), s.get("name"), s.get("on_behalf_of")))
            for k, p in enumerate(t["parts"], 1):
                con.execute("INSERT OR REPLACE INTO parts VALUES (?,?,?,?,?,?,?,?,?)",
                            (p["part_id"], t["text_id"], p["kind"], p.get("label"), p.get("no"), p.get("chapter"),
                             p["text"], p.get("page"), k))
            seq = Counter()
            for ps in passages_of(t, d):
                pid = ps["part"]["part_id"] if ps["part"] else f"{t['text_id']}~summary"
                seq[pid] += 1
                passage_id = f"{pid}.{seq[pid]}"
                page = (ps["part"] or {}).get("page") or t.get("page_start")
                url = re.sub(r"#page=\d+", f"#page={page or 1}", t["page_url"])
                cur_ = con.execute("INSERT OR IGNORE INTO passages(passage_id, part_id, text_id, lang, kind, header, content, "
                                   "page, page_url, hash) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                   (passage_id, ps["part"]["part_id"] if ps["part"] else None, t["text_id"], d["lang"],
                                    ps["kind"], ps["header"], ps["content"], page, url, short_hash(ps["content"], 12)))
                if cur_.rowcount:
                    con.execute("INSERT INTO passages_fts(rowid, header, body) VALUES (?,?,?)",
                                (cur_.lastrowid, stem_light(ps["header"]), stem_light(ps["content"])))
                n["passages"] += 1
            n["texts"] += 1
            n["parts"] += len(t["parts"])
        for q in d["quality"]:
            con.execute("INSERT INTO quality VALUES (?,?,?,?)", (d["issue_id"], q.get("text_id"), q["problem"], q.get("detail")))
        if i % 100 == 0 or i == len(files):
            log.info("[%d/%d] %s  (texts %d, parts %d, passages %d)", i, len(files), d["issue_id"],
                     n["texts"], n["parts"], n["passages"])
            con.commit()
    links_file = STAGE / "links.json"
    if links_file.exists():
        cols = ("from_text", "relation", "to_text", "to_ref", "to_type", "to_number", "to_date", "from_article",
                "to_article", "from_part", "new_wording", "effective_date", "source", "confidence")
        rows = [tuple(l.get(c) for c in cols) for l in read_json(links_file)]
        con.executemany(f"INSERT INTO links({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", rows)
        log.info("links: %d", len(rows))
    else:
        log.warning("no links file: run build_links() first")
    for sql in ("CREATE INDEX ix_texts_num ON texts(type_code, number)", "CREATE INDEX ix_texts_issue ON texts(issue_id)",
                "CREATE INDEX ix_texts_site ON texts(site_id)", "CREATE INDEX ix_parts_text ON parts(text_id)",
                "CREATE INDEX ix_pass_text ON passages(text_id)", "CREATE INDEX ix_links_from ON links(from_text)",
                "CREATE INDEX ix_links_to ON links(to_text, to_article)", "CREATE INDEX ix_q ON quality(problem)"):
        con.execute(sql)
    con.executemany("INSERT INTO meta VALUES (?,?)", [("build_version", BUILD_VERSION),
                                                       ("built_at", time.strftime("%Y-%m-%d %H:%M:%S")),
                                                       ("counts", json.dumps(dict(n)))])
    con.commit()
    con.close()
    tmp.replace(path)                         # the previous database stays until this point
    log.info("stage 5 done: %s -> %s (%.1f MB) in %.1fs", dict(n), path, path.stat().st_size / 1e6, time.time() - t0)


# =============================================================== 6. report
def quality_report(path: Path | None = None) -> str:
    path = Path(path or DB_PATH)
    con = sqlite3.connect(path)
    q = lambda sql, *a: con.execute(sql, a).fetchall()
    out = ["# Build quality report", "", f"database: `{path.name}`  built {q('SELECT value FROM meta WHERE key=?', 'built_at')[0][0]}", ""]
    out.append("## Texts by language and source\n\n| lang | source | texts |\n|---|---|---|")
    out += [f"| {a} | {b} | {c} |" for a, b, c in q("SELECT lang, source, COUNT(*) FROM texts GROUP BY 1,2 ORDER BY 1,2")]
    out.append("\n## Texts by type (Arabic)\n\n| type | texts |\n|---|---|")
    out += [f"| {a} | {b} |" for a, b in q("SELECT type_code, COUNT(*) FROM texts WHERE lang='ar' GROUP BY 1 ORDER BY 2 DESC")]
    out.append("\n## Parts and passages\n\n| kind | parts |\n|---|---|")
    out += [f"| {a} | {b} |" for a, b in q("SELECT kind, COUNT(*) FROM parts GROUP BY 1 ORDER BY 2 DESC")]
    out.append(f"\npassages: {q('SELECT COUNT(*) FROM passages')[0][0]}")
    out.append("\n## Links\n\n| source | relation | links | resolved |\n|---|---|---|---|")
    out += [f"| {a} | {b} | {c} | {d} |" for a, b, c, d in
            q("SELECT source, relation, COUNT(*), SUM(to_text IS NOT NULL) FROM links GROUP BY 1,2 ORDER BY 1,3 DESC")]
    out.append("\n## Problems found\n\n| problem | count |\n|---|---|")
    out += [f"| {a} | {b} |" for a, b in q("SELECT problem, COUNT(*) FROM quality GROUP BY 1 ORDER BY 2 DESC")]
    out.append("\n## Text flags\n\n| flag | texts |\n|---|---|")
    flags = Counter(f for (fl,) in q("SELECT flags FROM texts") for f in json.loads(fl or "[]"))
    out += [f"| {a} | {b} |" for a, b in flags.most_common()]
    out.append("\n## Issues with the most problems\n\n| issue | problems |\n|---|---|")
    out += [f"| {a} | {b} |" for a, b in q("SELECT issue_id, COUNT(*) FROM quality GROUP BY 1 ORDER BY 2 DESC LIMIT 25")]
    con.close()
    rep = "\n".join(out) + "\n"
    (DB_DIR / "quality_report.md").write_text(rep, encoding="utf-8")
    return rep
