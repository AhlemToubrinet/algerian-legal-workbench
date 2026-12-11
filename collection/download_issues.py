"""
Download the whole-issue PDFs of the Arabic Journal Officiel for a range of years.

Source: the per-year index pages /JRN/ZA<year>.htm list every issue; each issue is
at /FTP/jo-arabe/<year>/A<year><NNN>.pdf (verified for 2020-2026).

Files are written to data/pdf/<year>/A<year><NNN>.pdf (data/ is git-ignored).
Existing, valid files are skipped, so the script can be re-run to resume.

Usage:
  python collection/download_issues.py --year-from 2020 --year-to 2026
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

import requests

BASE = "https://www.joradp.dz"
UA = "Mozilla/5.0 (research scraper; contact via repository README)"


def issue_numbers(http: requests.Session, year: int) -> list[int]:
    r = http.get(f"{BASE}/JRN/ZA{year}.htm", timeout=60)
    r.raise_for_status()
    # The index is UTF-16 with a BOM; decode defensively.
    try:
        text = r.content.decode("utf-16")
    except UnicodeDecodeError:
        text = r.content.decode("cp1256", errors="replace")
    nums = sorted({int(n) for n in re.findall(r"MaxWin\('(\d+)'\)", text)})
    return nums


def fetch_pdf(http: requests.Session, url: str, dest: Path, retries: int) -> str:
    """Return 'ok', 'skip' or raise. Writes atomically; checks the %PDF header."""
    if dest.exists() and dest.stat().st_size > 1024 and dest.read_bytes()[:4] == b"%PDF":
        return "skip"
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            r = http.get(url, timeout=120)
            if r.status_code == 404:
                raise FileNotFoundError(url)
            r.raise_for_status()
            if r.content[:4] != b"%PDF":
                raise ValueError(f"not a PDF: {url}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".part")
            tmp.write_bytes(r.content)
            tmp.replace(dest)
            return "ok"
        except FileNotFoundError:
            raise
        except (requests.RequestException, ValueError) as e:
            last = e
            time.sleep(min(2 ** attempt, 20))
    raise RuntimeError(f"giving up on {url}: {last}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Download Arabic Journal Officiel issue PDFs.")
    ap.add_argument("--year-from", type=int, default=2020)
    ap.add_argument("--year-to", type=int, default=2026)
    ap.add_argument("--out", default="data/raw/ar", help="same layout as download_pdfs.py: <out>/<year>/A<year><nnn>.pdf")
    ap.add_argument("--delay-ms", type=int, default=300)
    ap.add_argument("--retries", type=int, default=3)
    args = ap.parse_args(argv)

    http = requests.Session()
    http.headers["User-Agent"] = UA
    out_root = Path(args.out)
    totals = {"ok": 0, "skip": 0, "missing": 0, "failed": 0}
    failures: list[str] = []

    for year in range(args.year_from, args.year_to + 1):
        nums = issue_numbers(http, year)
        print(f"{year}: {len(nums)} issues in index", flush=True)
        for n in nums:
            url = f"{BASE}/FTP/jo-arabe/{year}/A{year}{n:03d}.pdf"
            dest = out_root / str(year) / f"A{year}{n:03d}.pdf"
            status = ""
            try:
                status = fetch_pdf(http, url, dest, args.retries)
                totals[status] += 1
            except FileNotFoundError:
                totals["missing"] += 1
                print(f"  missing 404: {url}", file=sys.stderr, flush=True)
            except RuntimeError as e:
                totals["failed"] += 1
                failures.append(str(e))
                print(f"  failed: {e}", file=sys.stderr, flush=True)
            if status == "ok" and args.delay_ms:
                time.sleep(args.delay_ms / 1000)

        print(f"  done {year}: {totals}", flush=True)

    print("TOTAL", totals, flush=True)
    if failures:
        print(f"{len(failures)} failures, see stderr", flush=True)
    return 0 if totals["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
