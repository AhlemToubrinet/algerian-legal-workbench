"""Download the Journal Officiel issues (Arabic and French PDFs) from www.joradp.dz.

    python collection/download_pdfs.py                       # 2020-2026, both languages
    python collection/download_pdfs.py --langs ar --years 2025 2026

Files: data/raw/{ar,fr}/<year>/A<year><nnn>.pdf / F<year><nnn>.pdf, plus data/manifest.csv
(url, size, sha256 of every issue). Issue numbers are tried in order until MAX_MISSES
consecutive 404s. Valid files are skipped, so a re-run resumes.

The URL does not carry the issue date, so issues published after the collection end
(30 November 2026) may be downloaded here; they are dropped when the database is built
(collection/jo_db.py, COLLECTION_END) and never reach the workbench.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://www.joradp.dz/FTP"
LANGS = {"ar": ("jo-arabe", "A"), "fr": ("JO-FRANCAIS", "F")}
OUT_DIR = ROOT / "data" / "raw"
MANIFEST = ROOT / "data" / "manifest.csv"
MAX_MISSES = 5          # consecutive 404s before a year is considered done
TIMEOUT = 60
RETRIES = 4

session = requests.Session()
session.headers.update({"User-Agent": "Mozilla/5.0 (legal-workbench research crawler)"})


def make_url(lang, year, n):
    folder, prefix = LANGS[lang]
    return f"{BASE}/{folder}/{year}/{prefix}{year}{n:03d}.pdf"


def local_path(lang, year, n):
    _, prefix = LANGS[lang]
    return OUT_DIR / lang / str(year) / f"{prefix}{year}{n:03d}.pdf"


def is_valid_pdf(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < 1024:
        return False
    with open(path, "rb") as f:
        head = f.read(5)
        f.seek(-1024, os.SEEK_END)
        tail = f.read()
    return head == b"%PDF-" and b"%%EOF" in tail      # catches truncated downloads


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(lang, year, n) -> str:
    """'ok' | 'cached' | 'missing' | 'error:<msg>'"""
    url, path = make_url(lang, year, n), local_path(lang, year, n)
    if is_valid_pdf(path):
        return "cached"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    err = ""
    for attempt in range(RETRIES):
        try:
            with session.get(url, stream=True, timeout=TIMEOUT) as r:
                if r.status_code == 404:
                    return "missing"
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 16):
                        f.write(chunk)
            if is_valid_pdf(tmp):
                tmp.replace(path)                      # atomic: never leaves half files
                return "ok"
            raise ValueError("not a valid/complete PDF")
        except Exception as e:
            err = str(e)
            time.sleep(2 ** attempt)                   # 1, 2, 4, 8 s backoff
    tmp.unlink(missing_ok=True)
    return f"error:{err[:120]}"


def crawl_year(lang, year, rows, lock):
    n, misses, found = 1, 0, 0
    while misses < MAX_MISSES:
        status = download(lang, year, n)
        if status == "missing":
            misses += 1
        else:
            misses = 0
            path = local_path(lang, year, n)
            row = {"lang": lang, "year": year, "num": n, "file": path.relative_to(ROOT).as_posix(),
                   "url": make_url(lang, year, n), "status": status,
                   "bytes": path.stat().st_size if path.exists() else 0,
                   "sha256": sha256(path) if path.exists() else ""}
            with lock:
                rows.append(row)
            if status.startswith("error"):
                print(f"  !! {lang} {year} #{n}: {status}")
            else:
                found += 1
        n += 1
    return lang, year, found, n - 1 - MAX_MISSES


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--langs", nargs="+", default=list(LANGS), choices=list(LANGS))
    ap.add_argument("--years", nargs="+", type=int, default=list(range(2020, 2027)))
    ap.add_argument("--workers", type=int, default=6, help="parallel (lang, year) streams; stay polite")
    args = ap.parse_args(argv)

    rows, lock, t0 = [], threading.Lock(), time.time()
    jobs = [(l, y) for l in args.langs for y in args.years]
    with ThreadPoolExecutor(args.workers) as ex:
        futs = [ex.submit(crawl_year, l, y, rows, lock) for l, y in jobs]
        for f in as_completed(futs):
            lang, year, found, last = f.result()
            print(f"{lang} {year}: {found} issues (last #{last})  [{time.time() - t0:.0f}s]")

    rows.sort(key=lambda r: (r["lang"], r["year"], r["num"]))
    if rows:
        MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        with open(MANIFEST, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=rows[0].keys())
            w.writeheader()
            w.writerows(rows)
    print("manifest:", MANIFEST, len(rows), "rows")


if __name__ == "__main__":
    main()
