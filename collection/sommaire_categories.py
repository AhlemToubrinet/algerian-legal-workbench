"""
Scan the SOMMAIRE / فهرس pages of every Journal Officiel PDF and build a
"master sommaire": every section (rubrique) and sub-section (issuing authority)
that ever appears, with counts, years and the kinds of acts listed under each.

How it reads the sommaire (checked on 2020-2026 issues):
  FR  section heading  = bold, ~12pt   (DECRETS, DECISIONS INDIVIDUELLES, ...)
      sub-heading      = bold, ~9pt    (MINISTERE DE LA SANTE, ...)
      entries          = regular, ~9pt, ending with a dotted leader
  AR  section heading  = Kufi bold 18pt (مراسيم تنظيمية, مراسيم فردية, ...)
      sub-heading      = Kufi bold 14pt (وزارة الصحة, ...)
So: inside sommaire pages, bold lines without dot leaders are headings; the
largest heading size in an issue is level 1, smaller ones are level 2.

Usage:   python collection/sommaire_categories.py [data/raw] [data/sommaire]
Outputs: data/sommaire/entries.jsonl         one row per sommaire entry
         data/sommaire/categories.json       the tree, machine-readable
         data/sommaire/categories_fr.md      the tree, readable (French)
         data/sommaire/categories_ar.md      the tree, readable (Arabic)
         data/sommaire/problems.txt          issues where no sommaire was found
"""
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf

RAW = Path(sys.argv[1] if len(sys.argv) > 1 else "data/raw")
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "data/sommaire")
MAX_SOMMAIRE_PAGES = 10          # the sommaire never runs past the first pages
HEADER_ZONE = 62                 # running header (JO title, date, page no.) sits above this y

LEADER = re.compile(r"\.{4,}|…{2,}")
AR_DIACRITICS = re.compile(r"[ً-ْٰـ]")   # harakat, shadda, superscript alef, tatweel


# ---------------------------------------------------------------- normalisation
def clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)        # fixes Arabic presentation forms (ﳌ -> لم)
    text = text.replace("’", "'").replace("`", "'")
    return re.sub(r"\s+", " ", text).strip()


# Some Arabic PDFs (mostly 2025-2026) store lines in visual order, so they extract
# reversed: 'موسرم' instead of 'مرسوم'. These reversed words never occur in real text
# ('ة' is always word-final, so 'ةنس' is impossible), which makes them a safe detector.
REVERSED_MARKERS = ("خرؤم", "موسرم", "رارق", "قفاولما", "نمضتي", "ددحي", "ةنس", "ةرازو", "ةيروهملجا")
MIRROR = str.maketrans("()[]", ")(][")


def fix_reversed_arabic(text: str) -> str:
    if not any(m in text for m in REVERSED_MARKERS):
        return text
    flipped = text[::-1].translate(MIRROR)
    # numbers were stored left-to-right and got flipped too: flip them back
    return re.sub(r"[0-9٠-٩][0-9٠-٩\-/.,]*[0-9٠-٩]", lambda m: m.group(0)[::-1], flipped)


def key(text: str, lang: str) -> str:
    """Grouping key: ignores accents, Arabic diacritics/tatweel, spacing, case, known typos."""
    t = clean(text)
    if lang == "ar":
        t = AR_DIACRITICS.sub("", t)
        t = t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
        t = t.replace("(", " ").replace(")", " ")
    else:
        t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").upper()
    t = re.sub(r"[\s,;:.\-]+", "", t)      # spaces dropped: 'L O I S' and broken Arabic words match
    return ALIASES.get(t, t)


# Spelling variants / typos seen in the gazette -> canonical key (keys are space-free)
ALIASES = {
    "DECISIONSINDIVIDUELES": "DECISIONSINDIVIDUELLES",
    "ARRETESDECIONSETAVIS": "ARRETESDECISIONSETAVIS",
    "ACCORDSETCONVENTIONSINTERNATIONAUX": "CONVENTIONSETACCORDSINTERNATIONAUX",
    "COMMUNICATIONSETANNONCES": "ANNONCESETCOMMUNICATIONS",
    "مراسيمتنظمية": "مراسيمتنظيمية",
    "مراسيمتنطيمية": "مراسيمتنظيمية",
    "اتفاقاتواتفاقياتدولية": "اتفاقياتواتفاقاتدولية",
    "اتفاقياتاتفاقاتدولية": "اتفاقياتواتفاقاتدولية",
    "وزاةالمجاهدينوذويالحقوق": "وزارةالمجاهدينوذويالحقوق",
    "المجلسالوطنيالاقتصايوالاجتماعيوالبيئي": "المجلسالوطنيالاقتصاديوالاجتماعيوالبيئي",
}
AUTHORITY = re.compile(r"^(MINISTERE|وزارة)")


def is_title(text: str) -> bool:
    k = key(text, "ar" if re.search(r"[؀-ۿ]", text) else "fr")
    return k.startswith("SOMMAIRE") or k.startswith("فهرس") or k.startswith("الفهرس")


def is_noise(text: str) -> bool:
    k = clean(text)
    return (
        not k
        or "JOURNAL OFFICIEL" in k.upper()
        or "الجريدة الرسم" in k
        or re.fullmatch(r"[\d\s٠-٩\-/.,()]+", k) is not None       # page numbers, dates
        or len(k) < 3
    )


# ---------------------------------------------------------------- page reading
def page_lines(page, lang):
    """Visual lines of a page as dicts: text, size, bold, y, x.

    PyMuPDF sometimes splits one visual line into many pieces (letter-spaced
    headings come out one letter per line, in reverse order), so pieces sharing
    a baseline are merged: left-to-right for French, right-to-left for Arabic.
    Page-number columns are dropped before merging so they don't glue onto headings.
    """
    width = page.rect.width
    pieces = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = clean("".join(s["text"] for s in line["spans"]))
            if lang == "ar":
                text = fix_reversed_arabic(text)
            x0, y0, x1, y1 = line["bbox"]
            in_margin = x0 > width * 0.85 or x1 < width * 0.15
            if in_margin and re.fullmatch(r"[\d٠-٩\s]+", text):
                continue                                   # page-number column
            main = max(spans, key=lambda s: len(s["text"].strip()))
            pieces.append({"text": text, "size": round(main["size"], 1),
                           "bold": bool(main["flags"] & 16) or "Bold" in main["font"],
                           "y": y0, "yb": y1, "x": x0})

    pieces.sort(key=lambda p: p["yb"])
    rows = []
    for p in pieces:
        if rows and abs(rows[-1][-1]["yb"] - p["yb"]) < 2.5 and rows[-1][-1]["size"] == p["size"]:
            rows[-1].append(p)
        else:
            rows.append([p])

    out = []
    for row in rows:
        row.sort(key=lambda p: p["x"], reverse=(lang == "ar"))
        parts = [p["text"] for p in row]
        if len(row) > 2 and all(len(t) <= 2 for t in parts):   # letter-spaced heading
            text = "".join(parts)
        else:
            text = " ".join(parts)
        main = max(row, key=lambda p: len(p["text"]))
        out.append({"text": clean(text), "size": main["size"], "bold": main["bold"],
                    "y": min(p["y"] for p in row), "x": min(p["x"] for p in row)})
    return out


def sommaire_pages(doc, lang):
    """Indexes of pages whose title is SOMMAIRE / فهرس (incl. '(suite)' / '(تابع)')."""
    pages, cache = [], {}
    for i in range(min(MAX_SOMMAIRE_PAGES, doc.page_count)):
        lines = cache[i] = page_lines(doc[i], lang)
        if any(l["bold"] and l["size"] >= 12 and len(l["text"]) < 30 and is_title(l["text"]) for l in lines):
            pages.append(i)
        elif pages:                      # sommaire pages are contiguous: stop at the first gap
            break
    return pages, {i: cache[i] for i in pages}


# Words an entry (an act) starts with. A bold line starting with one of these is an
# entry, not a heading (single-text issues print their entries in bold).
FR_ACT_START = re.compile(r"^(D[ée]cret|Arr[êe]t[ée]|Loi|Ordonnance|D[ée]cision|Avis|R[èe]glement|"
                          r"Instruction|Proclamation|D[ée]lib[ée]ration|Convention|Accord|Communiqu|"
                          r"Rectificatif|Annexe|Texte|Constitution|Interpr[ée]tation)\b")
AR_ACT_START = re.compile(r"^(مرسوم|مراسيم|مرسومان|قرار|قرارات|قراران|قانون|أمر|مقرر|مقرّر|مقررات|رأي|"
                          r"نظام|تعليمة|إعلان|مداولة|اتفاقية|اتفاق|بلاغ|استدراك|ملحق|نص|دستور)")


def looks_like_heading(line: dict, lang: str) -> bool:
    text = line["text"]
    if lang == "fr":                     # French rubriques/authorities are in capitals
        if FR_ACT_START.match(text):
            return False
        letters = [c for c in text if c.isalpha()]
        return bool(letters) and sum(c.isupper() for c in letters) / len(letters) > 0.8
    # Arabic has no capitals, and rubriques start with the same words as acts
    # (مراسيم تنظيمية / مرسوم رئاسي). Headings are big (14-18pt) and never hold a
    # date, while every entry does.
    return line["size"] >= 12 and not re.search(r"[0-9٠-٩]", text)


# ---------------------------------------------------------------- act type of an entry
# Canonical act types, most specific first. Plurals and typos fold into the singular.
FR_ACTS = [
    (r"^d?ecrets? presidentiels?", "Décret présidentiel"),
    (r"^d?ecrets? executifs?", "Décret exécutif"),
    (r"^arretes? intermin", "Arrêté interministériel"),
    (r"^arretes?\b", "Arrêté"),
    (r"^decisions? conjointes?", "Décision conjointe"),
    (r"^decisions? intermin", "Décision interministérielle"),
    (r"^decisions?\b", "Décision"),
    (r"^lois? organiques?", "Loi organique"),
    (r"^lois?\b", "Loi"),
    (r"^ordonnances?", "Ordonnance"),
    (r"^avis\b", "Avis"),
    (r"^reglements? interieurs?", "Règlement intérieur"),
    (r"^reglements?\b", "Règlement"),
    (r"^instructions?", "Instruction"),
    (r"^proclamations?", "Proclamation"),
    (r"^deliberations?", "Délibération"),
    (r"^(convention|accord|memorandum|protocole|traite|amendement)", "Convention / accord international"),
    (r"^communiques?|^communications?|^annonces?", "Communiqué / annonce"),
    (r"^situation mensuelle", "Situation mensuelle (Banque d'Algérie)"),
    (r"^rectificatif|^erratum", "Rectificatif"),
    (r"^constitution|^revision constitutionnelle", "Constitution"),
    (r"^declarations?", "Déclaration"),
]
AR_ACTS = [
    (r"^(مرسوم|مرسومان|مراسيم) ?رئاسي", "مرسوم رئاسي"),
    (r"^(مرسوم|مرسومان|مراسيم) ?تنفي[ذد]ي", "مرسوم تنفيذي"),
    (r"^(قرار|قراران|قرارات) ?وزاري(ان|ة)? ?مشترك", "قرار وزاري مشترك"),
    (r"^(قرار|قراران|قرارات)", "قرار"),
    (r"^(مقرر|مقرران|مقررات)", "مقرر"),
    (r"^قانون عضوي", "قانون عضوي"),
    (r"^(قانون|قوانين)", "قانون"),
    (r"^(امر|أمر|أوامر)", "أمر"),
    (r"^(راي|رأي|آراء)", "رأي"),
    (r"^نظام داخلي", "نظام داخلي"),
    (r"^(نظام|نظم)", "نظام"),
    (r"^تعليمة", "تعليمة"),
    (r"^(اعلان|إعلان)", "إعلان"),
    (r"^مداولة", "مداولة"),
    (r"^(اتفاقية|اتفاق|مذكرة تفاهم|بروتوكول|معاهدة|تعديل)", "اتفاقية / اتفاق دولي"),
    (r"^(بلاغ|بيان)", "بلاغ"),
    (r"^الوضعية الشهرية", "الوضعية الشهرية (بنك الجزائر)"),
    (r"^استدراك", "استدراك"),
    (r"^(دستور|تعديل دستوري)", "دستور"),
]


def act_type(title: str, lang: str) -> str:
    t = clean(title)
    if lang == "ar":
        t = AR_DIACRITICS.sub("", t)
        rules = AR_ACTS
    else:
        t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").lower()
        rules = FR_ACTS
    for pattern, name in rules:
        if re.search(pattern, t):
            return name
    return "Autre" if lang == "fr" else "أخرى"


def infer_section(title: str, lang: str):
    """Rubrique implied by the act type, for sommaires printed without one."""
    t = clean(title)
    if lang == "fr":
        rules = [(r"^Lois? ", "LOIS"), (r"^Ordonnances? ", "ORDONNANCES"),
                 (r"^D[ée]crets? .*?\bn°", "DECRETS"), (r"^D[ée]crets? ", "DECISIONS INDIVIDUELLES"),
                 (r"^Arr[êe]t[ée]s? |^D[ée]cisions? |^Avis ", "ARRETES, DECISIONS ET AVIS")]
    else:
        t = AR_DIACRITICS.sub("", t)
        rules = [(r"^قانون|^قوانين", "قوانين"), (r"^أمر|^أوامر", "أوامر"),
                 (r"^(مرسوم|مراسيم|مرسومان).*?رقم", "مراسيم تنظيمية"), (r"^(مرسوم|مراسيم|مرسومان)", "مراسيم فردية"),
                 (r"^(قرار|قرارات|مقرر|رأي)", "قرارات، مقرّرات، آراء")]
    for pattern, sec in rules:
        if re.search(pattern, t):
            return sec
    return None


# ---------------------------------------------------------------- one issue
def parse_issue(path: Path, lang: str):
    doc = pymupdf.open(path)
    idx, lines_by_page = sommaire_pages(doc, lang)
    if not idx:
        return None

    # heading lines (bold, no leader, not the title, not the running header)
    candidates = []
    for p in idx:
        for l in lines_by_page[p]:
            l["page"] = p
            if l["y"] < HEADER_ZONE or is_noise(l["text"]):
                l["kind"] = "skip"
            elif is_title(l["text"]):
                l["kind"] = "skip"
            elif l["bold"] and not LEADER.search(l["text"]) and looks_like_heading(l, lang):
                l["kind"] = "heading"
                candidates.append(l["size"])
            else:
                l["kind"] = "entry"

    top = max(candidates) if candidates else None

    section, subsection, entries = None, None, []
    buf, last_heading = [], None

    def flush():
        nonlocal buf
        if buf:
            title = LEADER.split(" ".join(buf))[0].strip(" .")
            if title:
                sec, inferred = section, False
                if sec is None:                  # single-text issues have no rubrique in the sommaire
                    sec, inferred = infer_section(title, lang), True
                entries.append({"section": sec, "subsection": subsection, "title": title,
                                "section_inferred": inferred})
        buf = []

    for p in idx:
        for l in sorted(lines_by_page[p], key=lambda l: (round(l["y"]), l["x"])):
            if l["kind"] == "skip":
                continue
            if l["kind"] == "heading":
                flush()
                level = 1 if l["size"] >= top - 0.5 else 2
                if level == 1 and section and AUTHORITY.match(key(l["text"], lang)):
                    level = 2                    # a ministry is never a rubrique
                # multi-line heading: glue to the previous heading line of the same level
                if last_heading and last_heading[0] == level and last_heading[1] == p \
                        and 0 < l["y"] - last_heading[2] < l["size"] * 1.8:
                    if level == 1:
                        section = f"{section} {l['text']}"
                    else:
                        subsection = f"{subsection} {l['text']}"
                elif level == 1:
                    section, subsection = l["text"], None
                else:
                    subsection = l["text"]
                last_heading = (level, p, l["y"])
                continue
            last_heading = None
            buf.append(l["text"])
            if LEADER.search(l["text"]):
                flush()
        # an entry may continue on the next sommaire page, so no flush here
    flush()
    return {"pages": [i + 1 for i in idx], "entries": entries}


# ---------------------------------------------------------------- main
def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pdfs = sorted(RAW.glob("*/*/*.pdf"))
    print(f"{len(pdfs)} PDFs under {RAW}")

    tree = {lang: defaultdict(lambda: {"display": Counter(), "issues": set(), "years": set(),
                                       "acts": Counter(), "subs": defaultdict(lambda: {
                                           "display": Counter(), "issues": set(), "years": set(),
                                           "acts": Counter()})})
            for lang in ("fr", "ar")}
    problems = []

    with open(OUT / "entries.jsonl", "w", encoding="utf-8") as fout:
        for n, path in enumerate(pdfs, 1):
            lang, year, issue = path.parts[-3], int(path.parts[-2]), path.stem
            try:
                res = parse_issue(path, lang)
            except Exception as e:                       # a broken PDF must not stop the run
                problems.append(f"{path}: {e}")
                continue
            if not res or not res["entries"]:
                problems.append(f"{path}: no sommaire found")
                continue
            for i, e in enumerate(res["entries"]):
                sec = e["section"] or "(AUCUNE RUBRIQUE)"
                s = tree[lang][key(sec, lang)]
                s["display"][sec] += 1
                s["issues"].add(issue); s["years"].add(year)
                act = act_type(e["title"], lang)
                s["acts"][act] += 1
                if e["subsection"]:
                    ss = s["subs"][key(e["subsection"], lang)]
                    ss["display"][e["subsection"]] += 1
                    ss["issues"].add(issue); ss["years"].add(year)
                    ss["acts"][act] += 1
                fout.write(json.dumps({"issue": issue, "lang": lang, "year": year, "n": i,
                                       "sommaire_pages": res["pages"], **e, "act_type": act},
                                      ensure_ascii=False) + "\n")
            if n % 100 == 0:
                print(f"  {n}/{len(pdfs)}")

    # ---- serialise
    def years(ys):
        ys = sorted(ys)
        return f"{ys[0]}–{ys[-1]}" if len(ys) > 1 else str(ys[0])

    out_json = {}
    for lang in ("fr", "ar"):
        secs = []
        for k, s in sorted(tree[lang].items(), key=lambda kv: -len(kv[1]["issues"])):
            subs = [{
                "name": ss["display"].most_common(1)[0][0], "key": sk,
                "issues": len(ss["issues"]), "entries": sum(ss["acts"].values()),
                "years": sorted(ss["years"]), "act_types": ss["acts"].most_common(),
            } for sk, ss in sorted(s["subs"].items(), key=lambda kv: -len(kv[1]["issues"]))]
            secs.append({
                "name": s["display"].most_common(1)[0][0], "key": k,
                "issues": len(s["issues"]), "entries": sum(s["acts"].values()),
                "years": sorted(s["years"]), "act_types": s["acts"].most_common(),
                "subsections": subs,
            })
        out_json[lang] = secs

        title = "Sommaire maître — Journal officiel" if lang == "fr" else "الفهرس الجامع — الجريدة الرسمية"
        md = [f"# {title} ({lang.upper()})", "",
              f"{len(secs)} sections, {sum(len(s['subsections']) for s in secs)} sub-sections. "
              "Counts = number of issues where it appears / number of entries.", ""]
        for s in secs:
            md.append(f"## {s['name']}  —  {s['issues']} issues, {s['entries']} entries, {years(s['years'])}")
            md.append("Act types: " + ", ".join(f"{a} ({c})" for a, c in s["act_types"][:12]))
            md.append("")
            for ss in s["subsections"]:
                md.append(f"- **{ss['name']}** — {ss['issues']} issues, {ss['entries']} entries, "
                          f"{years(ss['years'])} · " + ", ".join(f"{a} ({c})" for a, c in ss["act_types"][:4]))
            md.append("")
        (OUT / f"categories_{lang}.md").write_text("\n".join(md), encoding="utf-8")

    (OUT / "categories.json").write_text(json.dumps(out_json, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "problems.txt").write_text("\n".join(problems), encoding="utf-8")
    for lang in ("fr", "ar"):
        print(f"{lang}: {len(out_json[lang])} sections, "
              f"{sum(len(s['subsections']) for s in out_json[lang])} sub-sections")
    print(f"problems: {len(problems)}  ->  {OUT / 'problems.txt'}")


if __name__ == "__main__":
    main()
