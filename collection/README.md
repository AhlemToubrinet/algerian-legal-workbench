# Collection: rebuilding the data from joradp.dz

Everything the workbench reads is rebuilt by the scripts in this folder, from the official site
www.joradp.dz only. Nothing in `data/` is pushed (it is git-ignored). Collection window:
**issues of 1 January 2020 to 30 November 2026**; issues dated after are dropped when the database
is built (`jo_db.py`, `COLLECTION_END`) and never used by the workbench (`workbench/retrieval/search.py`).

Run everything from the repository root.

| step | what | command | output | time |
|---|---|---|---|---|
| 1 | Gazette PDFs, Arabic + French | `python collection/download_pdfs.py` | `data/raw/{ar,fr}/<year>/*.pdf`, `data/manifest.csv` | depends on the connection |
| 2 | Site catalogue: one record per text + official links (amended / repealed by…) | `python collection/scrape_joradp.py --date-from 01/01/2020 --date-to 30/11/2026 --out data/joradp/collection_2020_2026.jsonl` | `data/joradp/collection_2020_2026.jsonl` | ~30 min (polite delays) |
| 3 | PDF → Markdown, no OCR (tables as HTML, signatures, two columns, Arabic digits) | `notebooks/parse_all.ipynb`, or one file: `python collection/jo_parser.py data/raw/ar/2024/A2024019.pdf` | `data/md/{ar,fr}/<year>/*.md` | ~10 s per issue per core |
| 4 | Database: site records + Markdown merged, articles, amendments, links | `notebooks/build_database.ipynb` (cells are independent) | `data/db/jo.sqlite` (~700 MB), `data/json/`, `data/db/quality_report.md` | ~8 min |
| 5 | Embeddings → ChromaDB (`jo_ar`, `jo_fr`), on a GPU machine | `notebooks/embeddings_chroma.ipynb` (upload `jo.sqlite` next to it) | `embeddings_out/chroma/` → copy to `data/chroma/` | ~20-40 min on a GPU |

Optional: `python collection/sommaire_categories.py data/raw data/sommaire` builds the list of every
section and issuing authority found in the tables of contents (`data/sommaire/`).

## Files

| file | role |
|---|---|
| `download_pdfs.py` | downloads every issue PDF of 2020-2026 in both languages, resumable, with a sha256 manifest |
| `scrape_joradp.py` | the site's search engine → one record per text (type, number, date, ministry, summary, issue, page) and the official relations between texts |
| `joradp_scrape.py` | alternative collector: issue index of each year + records + PDFs (`--pdf both`) |
| `download_issues.py` | Arabic PDFs only, from the yearly issue index |
| `jo_parser.py` | PDF → Markdown for both languages, without OCR |
| `jo_db.py` | builds the database (stages 1-6, see its docstring) |
| `sommaire_categories.py` | taxonomy of sections and authorities from the tables of contents |
| `notebooks/` | `parse_all` (step 3), `build_database` (step 4), `embeddings_chroma` (step 5, GPU) |

## What the database holds

`texts` (one row per text, site metadata first, Arabic ↔ French twins), `parts` (preamble, visas,
articles, chapters, annexes…), `passages` (what is searched and cited), `links` (amends / completes /
repeals / implements / corrects / based_on, down to the article when the gazette says it),
`signatories`, `authorities`, `quality` (every problem found while building). Stable ids, e.g.
`ar-decret_executif-24-111~a3` = article 3 of executive decree 24-111, Arabic edition.

## Known limits

- Scanned pages (no text layer) are not read: texts on them are kept with the site's metadata only.
- Some French pages have their two columns mixed by the PDF; they are flagged in the `quality` table.
- The site catalogue is Arabic only; French texts get its data through their Arabic twin.
