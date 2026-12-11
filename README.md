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

### Prerequisites

- Python 3.11 or newer
- A browser (Chrome, Edge or Firefox)
- A Gemini API key (for the hosted model), or Ollama installed (for a local model)

### 1. Interface (works without the backend)

From the repo root:

```powershell
python -m http.server 8000 --directory web
```

Open http://localhost:8000/#/fr. The interface uses demo data while `API_MODE` is `"mock"` in `web/js/config.js`.

### 2. Backend API

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn api.main:app --reload --port 8080
```

Check it works: http://localhost:8080/health should answer `{"status": "ok"}`.
The feature routes answer 501 until their owners implement them (see `docs/api-contract.md`).

### 3. Connect the interface to the API

Set `API_MODE` to `"live"` in `web/js/config.js` and reload the page.

### 4. Model (AI gateway)

- Copy `.env.example` to `.env` and put your key in `GEMINI_API_KEY`. Never commit `.env`.
- To use a local model instead, install Ollama, run `ollama pull qwen2.5:7b`, then set `active: local` in `config/models.yaml`.
- Test the gateway from Python: `python -c "from workbench.gateway import complete; print(complete('Bonjour'))"`

### Rebuilding the collection

_TODO (owner: collection): scraper and PDF parsing steps._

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
