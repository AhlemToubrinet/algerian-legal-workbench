#!/usr/bin/env python3
"""Collect the Journal Officiel (www.joradp.dz) issues and text records.

Run from the repository root:

    python collection/joradp_scrape.py --from 2026-11-01 --to 2026-11-30 --pdf fr

Everything comes from the official site, and nothing else:

1. Issue index   /JRN/ZA<year>.htm           one entry per issue, with its PDF paths
2. Search engine /SCRIPTS/Joa_Rec.dll/RecPost  the site's own "recherche" form;
                                              one record per published text
                                              (id, kind, number, signing date,
                                              ministry, gazette issue + page, summary)
3. Gazette PDFs  /FTP/jo-francais/<y>/F<y><nnn>.pdf  and
                 /FTP/jo-arabe/<y>/A<y><nnn>.pdf     (optional, --pdf)

The site has no "modified by" / "repealed by" field in any page we could
reach. Those relations are derived from the text by extract_relations.py.

Outputs (under --out, default data/joradp, which is git-ignored):
    records.jsonl       one line per text
    issues.jsonl        one line per issue, with the number of texts found for it
    pdf/fr, pdf/ar      downloaded gazette PDFs (if --pdf)
    run_summary.json    query counts, splits, anomalies
"""
from __future__ import annotations

import argparse
import datetime as dt
import html as htmlmod
import json
import re
import sys
import time
from pathlib import Path

import requests

BASE = "https://www.joradp.dz"
USER_AGENT = "legal-workbench-collector/1.0"
PAGE_SIZE = 20                      # the search engine shows 20 texts per page
DEFAULT_FROM = dt.date(2020, 1, 1)
DEFAULT_TO = dt.date(2026, 11, 30)

# Patterns on the decoded (windows-1256) search pages.
COUNT_RE = re.compile(r"النصوص من (\d+) إلى (\d+) العدد (\d+)")
ANCHOR_RE = re.compile(r'<a href="#(\d+)" title="النص رقم\s*(\d+)"')
JOOPEN_RE = re.compile(r'JoOpen\("(\d{4})","(\d{3})","(\d+)","([AF])"\)')
ROW_RE = re.compile(r"<tr><td colspan=6>(.*?)</td></tr>", re.S)
TITLE_RE = re.compile(
    r"^(?P<kind>.+?)(?:\s+رقم\s+(?P<number>\d+-\d+))?\s+ممضي في\s+(?P<date>.+)$"
)
PUBLISHED_RE = re.compile(r"مؤرخة في\s+(.+?)\s*[،,]")
TAG_RE = re.compile(r"<[^>]+>")
ISSUE_RE = re.compile(r"MaxWin\('(\d{3})'\)")
OPTION_RE = re.compile(r"<option(?:\s[^>]*)?>([^<]*)")

SESSION_LOST = "إعادة الاتصال مطلوبة"   # "reconnection required"
NO_TEXT = "لم يوجد أي نص"                # "no text found"


def clean(fragment: str) -> str:
    text = htmlmod.unescape(TAG_RE.sub(" ", fragment))
    return re.sub(r"\s+", " ", text).strip()


def decode_results(raw: bytes) -> str:
    """Search and menu pages are windows-1256 (Arabic)."""
    return raw.decode("windows-1256", "replace")


def decode_index(raw: bytes) -> str:
    """Year index pages come as UTF-16, UTF-8 with BOM, or windows-1256 (varies by year)."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("windows-1256", "replace")


def options(page: str, select_name: str) -> list[str]:
    """Values of a <select> in the search form (kinds of text, ministries)."""
    m = re.search(rf'<select name="{select_name}">(.*?)</select>', page, re.S)
    if not m:
        return []
    values: list[str] = []
    for raw in OPTION_RE.findall(m.group(1)):
        value = clean(raw)
        if value and value not in values:
            values.append(value)
    return values


def parse_records(page: str) -> list[dict]:
    """Turn one page of search results into records."""
    anchors = list(ANCHOR_RE.finditer(page))
    records = []
    for i, anchor in enumerate(anchors):
        end = anchors[i + 1].start() if i + 1 < len(anchors) else len(page)
        block = page[anchor.start():end]
        rows = [clean(r) for r in ROW_RE.findall(block)]
        opened = JOOPEN_RE.search(block)
        title = rows[0] if rows else ""
        title_m = TITLE_RE.match(title)
        published_m = PUBLISHED_RE.search(rows[2]) if len(rows) > 2 else None
        records.append({
            "text_id": anchor.group(1),
            "title": title,
            "kind": title_m.group("kind") if title_m else None,
            "number": title_m.group("number") if title_m else None,
            "signed": title_m.group("date") if title_m else None,
            "ministry": rows[1] if len(rows) > 1 else None,
            "gazette_line": rows[2] if len(rows) > 2 else None,
            "published": published_m.group(1) if published_m else None,
            "summary": rows[3] if len(rows) > 3 else None,
            "gazette": {
                "year": int(opened.group(1)),
                "issue": int(opened.group(2)),
                "page": int(opened.group(3)),
                "lang": opened.group(4),
            } if opened else None,
        })
    return records


class JoradpClient:
    """A single polite HTTP session against joradp.dz."""

    def __init__(self, delay: float = 1.0, timeout: int = 60):
        self.http = requests.Session()
        self.http.headers["User-Agent"] = USER_AGENT
        self.delay = delay
        self.timeout = timeout
        self.client_id: str | None = None
        self.natures: list[str] = []
        self.ministries: list[str] = []
        self.requests_made = 0

    def _pause(self) -> None:
        time.sleep(self.delay)
        self.requests_made += 1

    def get(self, path: str) -> requests.Response:
        self._pause()
        return self.http.get(BASE + path, timeout=self.timeout)

    def connect(self) -> None:
        """Open a search session: the site ties searches to a 'Client' id from the menu frame."""
        menu = self.get("/SCRIPTS/Jo_Con.dll/Ar")
        menu.raise_for_status()
        m = re.search(r'name="Client" type="hidden" value="(\d+)"', decode_results(menu.content))
        if not m:
            raise RuntimeError("Session id not found on the menu page: the site layout may have changed.")
        self.client_id = m.group(1)
        form = decode_results(self.get("/SCRIPTS/JOA_Div.dll/RecGet").content)
        self.natures = options(form, "znat")
        self.ministries = options(form, "zmin")

    def _post_search(self, fields: dict[str, str]) -> str:
        # The form is windows-1256, so Arabic values must be sent in that encoding.
        body = {k: v.encode("windows-1256", "replace") for k, v in fields.items()}
        for attempt in range(5):
            self._pause()
            try:
                r = self.http.post(BASE + "/SCRIPTS/Joa_Rec.dll/RecPost", data=body, timeout=self.timeout)
                if r.status_code == 200:
                    return decode_results(r.content)
                reason = f"HTTP {r.status_code} {r.reason}"
            except requests.RequestException as exc:
                reason = type(exc).__name__
            # The search engine answers "Directory is busy" when hit too fast: back off, start a new session.
            wait = 5 * (attempt + 1)
            print(f"    search busy ({reason}); retrying in {wait}s", file=sys.stderr, flush=True)
            time.sleep(wait)
            self.connect()
            body["Client"] = self.client_id.encode()
        raise RuntimeError("search engine kept refusing requests; try again later or raise --delay")

    def search(self, d1: dt.date, d2: dt.date, nature: str | None = None,
               ministry: str | None = None) -> tuple[int, list[dict]]:
        """Texts published between d1 and d2 (inclusive). Returns (total_reported, first_page_records)."""
        for _ in range(3):
            fields = {
                "Client": self.client_id or "0",
                "Start": "0",
                "ztyp": "2",
                "znjd": d1.strftime("%d/%m/%Y"),
                "znjf": d2.strftime("%d/%m/%Y"),
            }
            if nature:
                fields["znat"] = nature
            if ministry:
                fields["zmin"] = ministry
            page = self._post_search(fields)
            if SESSION_LOST in page:
                self.connect()
                continue
            m = COUNT_RE.search(page)
            if m:
                return int(m.group(3)), parse_records(page)
            if NO_TEXT in page:
                return 0, []
            raise RuntimeError(f"Unexpected search response for {d1}..{d2}")
        raise RuntimeError(f"Could not keep a search session alive for {d1}..{d2}")


class Collector:
    """Collect every text in a date range. One page of results is 20 texts, and the
    pager is stateful and unreliable, so windows are split instead of paged."""

    def __init__(self, client: JoradpClient):
        self.client = client
        self.records: dict[str, dict] = {}
        self.summary = {
            "date_windows_split": 0,
            "days_split_by_nature": 0,
            "days_split_by_ministry": 0,
            "count_mismatches": [],
            "truncated_windows": [],
        }

    def _add(self, recs: list[dict]) -> None:
        for r in recs:
            self.records.setdefault(r["text_id"], r)

    def window(self, d1: dt.date, d2: dt.date) -> None:
        total, recs = self.client.search(d1, d2)
        if total == 0:
            return
        if total <= PAGE_SIZE:
            if len(recs) != total:
                self.summary["count_mismatches"].append({"from": str(d1), "to": str(d2), "reported": total, "parsed": len(recs)})
            self._add(recs)
            return
        if d1 < d2:
            self.summary["date_windows_split"] += 1
            mid = d1 + (d2 - d1) // 2
            self.window(d1, mid)
            self.window(mid + dt.timedelta(days=1), d2)
            return
        # A single day with more texts than one page: split by kind of text, then by ministry.
        self.summary["days_split_by_nature"] += 1
        for nature in self.client.natures:
            t, recs = self.client.search(d1, d2, nature=nature)
            if t <= PAGE_SIZE:
                self._add(recs)
                continue
            self.summary["days_split_by_ministry"] += 1
            for ministry in self.client.ministries:
                t2, recs2 = self.client.search(d1, d2, nature=nature, ministry=ministry)
                if t2 > PAGE_SIZE:
                    self.summary["truncated_windows"].append({"day": str(d1), "nature": nature, "ministry": ministry, "total": t2})
                self._add(recs2)


def month_windows(start: dt.date, end: dt.date):
    cur = start
    while cur <= end:
        nxt = (cur.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        yield cur, min(nxt - dt.timedelta(days=1), end)
        cur = nxt


def fetch_issue_index(client: JoradpClient, years: list[int]) -> list[dict]:
    issues = []
    for year in years:
        r = client.get(f"/JRN/ZA{year}.htm")
        r.raise_for_status()
        page = decode_index(r.content)
        for n in sorted({int(x) for x in ISSUE_RE.findall(page)}):
            issues.append({
                "year": year,
                "issue": n,
                "fr_pdf": f"/FTP/jo-francais/{year}/F{year}{n:03d}.pdf",
                "ar_pdf": f"/FTP/jo-arabe/{year}/A{year}{n:03d}.pdf",
            })
    return issues


def download_pdf(client: JoradpClient, path: str, dest: Path) -> str:
    if dest.exists() and dest.stat().st_size > 1000:
        return "cached"
    r = client.get(path)
    if r.status_code != 200 or not r.content.startswith(b"%PDF"):
        return f"missing ({r.status_code})"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(r.content)
    return "ok"


def parse_date(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="date_from", type=parse_date, default=DEFAULT_FROM, help="YYYY-MM-DD")
    ap.add_argument("--to", dest="date_to", type=parse_date, default=DEFAULT_TO, help="YYYY-MM-DD")
    ap.add_argument("--pdf", choices=["none", "fr", "ar", "both"], default="none", help="also download gazette PDFs")
    ap.add_argument("--no-records", action="store_true", help="only build the issue index (and PDFs)")
    ap.add_argument("--out", default="data/joradp", help="output folder")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    years = list(range(args.date_from.year, args.date_to.year + 1))
    client = JoradpClient(delay=args.delay)

    print(f"Connecting to {BASE} ...")
    client.connect()
    print(f"  session ok, {len(client.natures)} kinds of text, {len(client.ministries)} ministries")

    print(f"Reading issue index for {years[0]}..{years[-1]} ...")
    issues = fetch_issue_index(client, years)
    print(f"  {len(issues)} issues listed")

    collector = Collector(client)
    if not args.no_records:
        windows = list(month_windows(args.date_from, args.date_to))
        print(f"Searching {len(windows)} monthly windows ({args.date_from} .. {args.date_to}) ...")
        for i, (d1, d2) in enumerate(windows, 1):
            before = len(collector.records)
            collector.window(d1, d2)
            print(f"  [{i}/{len(windows)}] {d1:%Y-%m} : +{len(collector.records) - before} texts (total {len(collector.records)})", flush=True)

        records = sorted(collector.records.values(), key=lambda r: int(r["text_id"]))
        with (out / "records.jsonl").open("w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

        per_issue: dict[tuple[int, int], int] = {}
        for r in records:
            g = r["gazette"]
            if g:
                per_issue[(g["year"], g["issue"])] = per_issue.get((g["year"], g["issue"]), 0) + 1
    else:
        records, per_issue = [], {}

    with (out / "issues.jsonl").open("w", encoding="utf-8") as f:
        for issue in issues:
            issue["texts_found"] = per_issue.get((issue["year"], issue["issue"]), 0)
            f.write(json.dumps(issue, ensure_ascii=False) + "\n")

    pdf_status: dict[str, int] = {}
    if args.pdf != "none":
        want = {"fr": ["fr_pdf"], "ar": ["ar_pdf"], "both": ["fr_pdf", "ar_pdf"]}[args.pdf]
        for issue in issues:
            for key in want:
                lang = "fr" if key == "fr_pdf" else "ar"
                name = Path(issue[key]).name
                status = download_pdf(client, issue[key], out / "pdf" / lang / name)
                pdf_status[status.split(" ")[0]] = pdf_status.get(status.split(" ")[0], 0) + 1

    summary = {
        "from": str(args.date_from),
        "to": str(args.date_to),
        "issues_listed": len(issues),
        "issues_with_no_texts_found": sum(1 for i in issues if i["year"] in years and i["texts_found"] == 0) if not args.no_records else None,
        "texts_collected": len(records),
        "http_requests": client.requests_made,
        "pdf_status": pdf_status,
        **collector.summary,
    }
    (out / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
