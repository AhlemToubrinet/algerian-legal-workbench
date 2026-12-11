"""
Scrape the Arabic edition of the Journal Officiel (joradp.dz) search engine.

What it collects
  * One row per text matching a search: nature, number, signature date, issuing
    authority, abstract, the issue and page it was printed at, and a PDF link
    that opens at that page.
  * The relation rows the site prints under each text: the texts that repeal
    (ملغى بـ), amend (معدل بـ), implement (نص تطبيقي), approve (موافق عليه بـ) or
    correct (استدراك في) it. Each relation row carries:
        depth, relation, relationLabel, parentTextId

How the site works (verified against the live pages)
  1. GET  /SCRIPTS/Jo_Con.dll/Ar          -> the menu frame holds a session "Client" id.
  2. GET  /SCRIPTS/JOA_Div.dll/RecGet     -> the search form (sets the cookie).
  3. POST /SCRIPTS/Joa_Rec.dll/RecPost    -> first page of results (Client + filters).
  4. POST /SCRIPTS/JOA_Rec.dll/AffPost    -> paging. dfon=3 next, dfon=2 previous,
                                             dfon=1 first, dfon=4 last.
  Results are windows-1256 HTML. Each text is a table row with an anchor
  title="النص رقم<ID>"; related texts are nested below a label row
  (<font color=Maroon>ملغى بـ</font>) with one extra indentation level.

Usage
  python collection/scrape_joradp.py --text-number 82-05 --out data/test.jsonl
  python collection/scrape_joradp.py --date-from 01/01/2026 --date-to 30/11/2026 --max-pages 3 --out data/2026_sample.jsonl
  python collection/scrape_joradp.py --date-from 01/01/2020 --date-to 30/11/2026 --out data/collection.jsonl

Requires: requests (pip install requests).
"""

from __future__ import annotations

import argparse
import html as htmllib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE = "https://www.joradp.dz"
UA = "Mozilla/5.0 (research scraper; contact via repository README)"
ENCODING = "cp1256"  # the site's pages are windows-1256

# Relation labels as printed by the site (Arabic edition).
RELATION_LABELS = {
    "ملغى بـ": "repealed_by",
    "معدل بـ": "amended_by",
    "نص تطبيقي": "implementing",
    "موافق عليه بـ": "approved_by",
    "استدراك في": "corrigendum",
}

# Gregorian month names as printed (several spellings). Hijri months are not
# in this table on purpose: the date is then left null, not guessed.
MONTHS = {
    "يناير": 1, "جانفي": 1,
    "فبراير": 2, "فيفري": 2,
    "مارس": 3,
    "أفريل": 4, "ابريل": 4, "إبريل": 4,
    "ماي": 5, "مايو": 5,
    "جوان": 6, "يونيو": 6,
    "جويلية": 7, "يوليو": 7,
    "أوت": 8, "غشت": 8,
    "سبتمبر": 9, "سبتمبير": 9,
    "أكتوبر": 10, "اكتوبر": 10,
    "نوفمبر": 11,
    "ديسمبر": 12, "دجنبر": 12,
}

ROW_RE = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
CELL_RE = re.compile(r"<td([^>]*)>(.*?)</td>", re.S | re.I)
TAG_RE = re.compile(r"<[^>]+>")
ANCHOR_RE = re.compile(r'title="النص رقم\s*(\d+)"')
JOOPEN_RE = re.compile(r'JoOpen\("(\d+)","(\d+)","(\d+)","(\w)"\)')
RANGE_RE = re.compile(r"النصوص من (\d+) إلى (\d+) العدد (\d+)")
TITLE_RE = re.compile(r"^(?P<type>.+?)(?:\s+رقم\s+(?P<number>[\d\-]+))?\s+ممضي في\s+(?P<date>.+)$")
GAZETTE_RE = re.compile(r"عدد\s*(\d+)\s*(?:ال)?مؤرخة\s+في\s+([^،,]+)")
PAGE_RE = re.compile(r"الصفحة\s*(\d+)")
DATE_RE = re.compile(r"(\d{1,2})\s+(\S+)\s+(\d{4})")


class SiteError(RuntimeError):
    pass


def clean(fragment: str) -> str:
    text = TAG_RE.sub(" ", fragment)
    text = htmllib.unescape(text).replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def to_iso(printed: str | None) -> str | None:
    """'05 يناير 1982' -> '1982-01-05'. Returns None when unsure (e.g. Hijri)."""
    if not printed:
        return None
    m = DATE_RE.search(printed)
    if not m:
        return None
    day, month_name, year = m.groups()
    month = MONTHS.get(month_name)
    if month is None:
        return None
    try:
        return datetime(int(year), month, int(day)).strftime("%Y-%m-%d")
    except ValueError:
        return None


def pdf_url(year: str, issue: str, page: str, lang: str) -> dict:
    """Deep link to the issue PDF at the page (Arabic 1994+). Older issues are not covered."""
    y, i = int(year), int(issue)
    out = {"pageUrl": None, "issuePdfUrl": None}
    if y >= 1994:
        folder = "jo-arabe" if lang == "A" else "jo-francais"
        prefix = "A" if lang == "A" else "F"
        whole = f"{BASE}/FTP/{folder}/{y}/{prefix}{y}{i:03d}.pdf"
        out["issuePdfUrl"] = whole
        out["pageUrl"] = f"{whole}#page={page}"
    return out


class JoradpClient:
    """Keeps one site session (cookies + Client token) and pages through a search."""

    def __init__(self, delay_ms: int = 700, retries: int = 4, timeout: int = 90):
        self.http = requests.Session()
        self.http.headers["User-Agent"] = UA
        self.delay = delay_ms / 1000
        self.retries = retries
        self.timeout = timeout
        self.client_id: str | None = None

    def _get(self, path: str) -> str:
        return self._request("GET", path)

    def _post(self, path: str, data: dict) -> str:
        return self._request("POST", path, data)

    def _request(self, method: str, path: str, data: dict | None = None) -> str:
        last_err: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                r = self.http.request(method, BASE + path, data=data, timeout=self.timeout)
                if r.status_code >= 500:
                    raise SiteError(f"HTTP {r.status_code} on {path}")
                r.raise_for_status()
                text = r.content.decode(ENCODING, errors="replace")
                if "إعادة الاتصال مطلوبة" in text:  # session dropped
                    raise SiteError("session dropped")
                return text
            except (requests.RequestException, SiteError) as e:
                last_err = e
                time.sleep(min(2 ** attempt, 20))
                if "session" in str(e):
                    self.open_session()
        raise SiteError(f"giving up on {path}: {last_err}")

    def open_session(self) -> None:
        self.http.cookies.clear()
        menu = self._get("/SCRIPTS/Jo_Con.dll/Ar")
        m = re.search(r'name="Client" type="hidden" value="(\d+)"', menu)
        if not m:
            raise SiteError("could not read the session Client id from the menu")
        self.client_id = m.group(1)
        self._get("/SCRIPTS/JOA_Div.dll/RecGet")  # search form page, sets cookies

    def search(self, filters: dict, max_pages: int = 0, on_page=None) -> list[dict]:
        """Run one query and return all rows (texts + their relation rows).

        on_page(rows, shown_from, shown_to, total) is called after each page so the
        caller can write results as they arrive."""
        if self.client_id is None:
            self.open_session()
        form = {"Client": self.client_id, "Start": "0", "ztyp": "2"}
        form.update({k: v for k, v in filters.items() if v})
        html_text = self._post("/SCRIPTS/Joa_Rec.dll/RecPost", form)

        rows: list[dict] = []
        page = 1
        while True:
            if "لم يوجد أي نص" in html_text or "خـطـــأ" in html_text or "إعـــلان" in html_text:
                if page == 1:
                    msg = clean(html_text)[:200]
                    print(f"  no results ({filters}): {msg[:120]}", file=sys.stderr)
                break
            page_rows = parse_results(html_text, lang="ar")
            rows.extend(page_rows)
            m = RANGE_RE.search(html_text)
            if not m:
                break
            shown_from, shown_to, total = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if on_page:
                on_page(page_rows, shown_from, shown_to, total)
            if shown_to >= total or (max_pages and page >= max_pages):
                break
            time.sleep(self.delay)
            # dfon=3 = following page; dval must be the first index of the page on screen.
            html_text = self._post("/SCRIPTS/JOA_Rec.dll/AffPost",
                                   {"Client": self.client_id, "Start": "0", "dfon": "3",
                                    "dval": str(shown_from)})
            page += 1
        return rows


def parse_results(page_html: str, lang: str) -> list[dict]:
    """Turn one result page into flat rows, relation rows included."""
    rows: list[dict] = []
    stack: dict[int, dict] = {}          # depth -> the text record currently open at that depth
    labels: dict[int, str] = {}          # depth -> relation label that applies to children at that depth
    current: dict | None = None
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def finish(rec):
        if rec is None:
            return
        meta = rec.pop("_meta")
        rec["title"] = meta[0] if meta else None
        ministry = None
        gazette = None
        abstract = None
        gaz_idx = next((i for i, s in enumerate(meta) if "الجريدة الرسمية" in s), None)
        if gaz_idx is not None:
            gazette = meta[gaz_idx]
            if gaz_idx >= 2:
                ministry = meta[1]
            if gaz_idx + 1 < len(meta):
                abstract = meta[-1]
        rec["ministry"] = ministry
        rec["abstract"] = abstract
        rec["reference"] = gazette
        if rec["title"]:
            tm = TITLE_RE.match(rec["title"])
            if tm:
                rec["type"] = tm.group("type").strip()
                rec["number"] = tm.group("number")
                rec["signatureDate"] = tm.group("date").strip()
        rec["signatureDateIso"] = to_iso(rec.get("signatureDate"))
        if gazette:
            gm = GAZETTE_RE.search(gazette)
            pm = PAGE_RE.search(gazette)
            if gm:
                rec["jo"] = {
                    "year": rec["jo_year"],
                    "issue": int(gm.group(1)),
                    "date": gm.group(2).strip(),
                    "dateIso": to_iso(gm.group(2)),
                    "page": int(pm.group(1)) if pm else None,
                }
        rec.pop("jo_year", None)
        rec.setdefault("jo", None)
        rows.append(rec)

    for row_html in ROW_RE.findall(page_html):
        if "javascript:Sauter" in row_html or "id=tex" in row_html or "GetClient" in row_html:
            continue
        cells = CELL_RE.findall(row_html)
        if not cells:
            continue

        # Column offset of the first cell that holds content. Top-level text: 0.
        # Child text: 2, grandchild: 4, so depth = offset // 2.
        offset = 0
        anchor_offset = None
        for attrs, inner in cells:
            if ANCHOR_RE.search(inner):
                anchor_offset = offset
                break
            span = re.search(r"colspan=(\d+)", attrs, re.I)
            offset += int(span.group(1)) if span else 1

        # 1) A new text record.
        if anchor_offset is not None:
            text_id = ANCHOR_RE.search(row_html).group(1)
            depth = anchor_offset // 2
            finish(current)
            parent = stack.get(depth - 1)
            # A new text at this depth closes any labels nested deeper than it.
            for k in [k for k in labels if k > depth]:
                labels.pop(k)
            jo = JOOPEN_RE.search(row_html)
            rec = {
                "recordType": "legalText",
                "language": lang,
                "textId": text_id,
                "depth": depth,
                "relation": labels.get(depth) and RELATION_LABELS.get(labels[depth], "other") if depth > 0 else None,
                "relationLabel": labels.get(depth) if depth > 0 else None,
                "parentTextId": parent["textId"] if parent and depth > 0 else None,
                "flaggedAmended": "[*]" in row_html,
                "jo_year": int(jo.group(1)) if jo else None,
                "_meta": [],
                "scrapedAt": ts,
            }
            if jo:
                rec.update(pdf_url(*jo.groups()))
            else:
                rec.update({"pageUrl": None, "issuePdfUrl": None})
            rec["query"] = None
            stack[depth] = rec
            for k in [k for k in stack if k > depth]:
                del stack[k]
            current = rec
            continue

        # 2) A relation label row (Maroon text, no anchor): applies to the children
        #    that follow, one depth level below.
        label_m = re.search(r'<font color="?Maroon"?>(.*?)</font>', row_html, re.S | re.I)
        if label_m:
            label = clean(label_m.group(1))
            child_depth = _first_offset(cells) // 2 + 1 if cells else 1
            labels[child_depth] = label
            continue

        # 3) Metadata line (title, ministry, gazette line, abstract) of the current text.
        if current is not None:
            for _, inner in cells:
                s = clean(inner)
                if s and "[*]" not in s and "التفاصيل" not in s:
                    current["_meta"].append(s)

    finish(current)
    return rows


def _first_offset(cells) -> int:
    offset = 0
    for attrs, inner in cells:
        if "Maroon" in inner:
            return offset
        span = re.search(r"colspan=(\d+)", attrs, re.I)
        offset += int(span.group(1)) if span else 1
    return offset


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Scrape joradp.dz search results and their relations (Arabic edition).")
    ap.add_argument("--text-number", help="a text's own number, e.g. 82-05")
    ap.add_argument("--issue", help="issue number (needs --date-from/--date-to around it)")
    ap.add_argument("--keywords", help="phrase from the site's keyword index")
    ap.add_argument("--date-from", help="publication date from, dd/mm/yyyy")
    ap.add_argument("--date-to", help="publication date to, dd/mm/yyyy")
    ap.add_argument("--max-pages", type=int, default=0, help="stop each query after N pages (0 = all)")
    ap.add_argument("--delay-ms", type=int, default=700)
    ap.add_argument("--out", required=True, help="output .jsonl path")
    args = ap.parse_args(argv)

    filters = {
        "zntx": args.text_number,
        "znjo": args.issue,
        "zdes": args.keywords,
        "znjd": args.date_from,
        "znjf": args.date_to,
    }
    if not any(filters.values()):
        ap.error("give at least one filter (--text-number, --issue, --keywords or a date range)")

    client = JoradpClient(delay_ms=args.delay_ms)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    query = {"filters": {k: v for k, v in filters.items() if v}}
    counts = {"rows": 0, "texts": 0}

    with out.open("w", encoding="utf-8") as f:
        def write_page(page_rows, shown_from, shown_to, total):
            for row in page_rows:
                row["query"] = query
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                counts["rows"] += 1
                if row["depth"] == 0:
                    counts["texts"] += 1
            f.flush()
            print(f"  results {shown_from}-{shown_to} of {total} | texts {counts['texts']} | rows {counts['rows']}",
                  flush=True)

        client.search(filters, max_pages=args.max_pages, on_page=write_page)

    print(f"done: wrote {counts['rows']} rows ({counts['texts']} texts, "
          f"{counts['rows'] - counts['texts']} relation rows) to {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
