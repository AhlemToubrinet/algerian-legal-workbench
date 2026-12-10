# Algerian Legal Workbench

A bilingual (Arabic / French) legal workbench grounded only in the Journal Officiel
(JORADP), issues from 1 January 2020 to 30 November 2026. It answers questions (Ask),
checks documents against the law (Check) and drafts new ones (Draft). Every claim
is one click from the gazette page it comes from.

## Run command

```bash
python run.py tasks.json answers.json
```

## Setup

_TODO: prerequisites, install steps, rebuilding the collection._

## Models and paid APIs

| Model / API | Used for | Approx. cost |
|---|---|---|
| _TODO_ | | |

Switch provider/model in `config/models.yaml` (hosted ↔ local).

## Repository layout

| Folder | Content | Owner |
|---|---|---|
| `collection/` | Scraper, PDF parsing, segmentation, FR/AR alignment, amendments | A |
| `workbench/retrieval`, `ask`, `verify` | Hybrid retrieval, Ask, citation checks | B |
| `workbench/check`, `draft` | Agentic Check and Draft workflows | C |
| `web/`, `config/`, `workbench/gateway.py` | Interface, AI gateway | D |
| `api/` | FastAPI serving the core to the UI | shared |
| `eval/`, `tests/` | Dev set, scoring harness, tests | shared |
| `docs/` | Architecture, solution document, video, screenshots | shared |

`data/` is git-ignored: PDFs and indexes are rebuilt by the scripts in `collection/`.

## Approach

See [APPROACH.md](APPROACH.md).

## License

MIT
