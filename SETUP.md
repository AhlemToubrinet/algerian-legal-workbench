# Setup: run Sanad from a fresh clone

This page takes you from `git clone` to answers, in about 20 minutes (most of it downloads).
Details and troubleshooting: [RUN.md](RUN.md). How the agents work: [docs/agents-workflow.md](docs/agents-workflow.md).

## What you need

| | Why | Size |
|---|---|---|
| Python **3.12** | the code is written for it | — |
| Git | to clone the repository | — |
| Disk space | knowledge base + index (~2 GB extracted) and the two local models (~5 GB) | ~8 GB |
| Internet | the data, the packages, and the models from Hugging Face (first run only) | — |
| An API key for the language model | the default profile `hosted` calls Qwen3-30B on AI-Grid (`AIGRID_API_KEY`) | — |
| NVIDIA GPU (optional) | about 5x faster retrieval; the CPU works too | — |

## 1. Get the code

```bash
git clone https://github.com/AhlemToubrinet/algerian-legal-workbench.git
cd algerian-legal-workbench
```

## 2. Get the knowledge base and the index

The data is too large for a git commit (GitHub refuses files over 100 MB), so it is attached to the
repository's GitHub Release **`data-v1`**:

| File | What it is | Zip | Extracted to |
|---|---|---|---|
| `jo.zip` | the **knowledge base**: every text, article, amendment and link of the Journal officiel 2020-2026 (SQLite) | 130 MB | `data/db/jo.sqlite` (676 MB) |
| `chroma.zip` | the **search index**: bge-m3 vectors of every passage, Arabic and French (ChromaDB) | 669 MB | `data/chroma/` (1.3 GB) |

One command downloads both, checks their SHA-256 and extracts them in the right place:

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File scripts\get_data.ps1
```
```bash
# Linux / macOS / HPC
bash scripts/get_data.sh
```

It ends with `done: data/db/jo.sqlite and data/chroma/ are ready`. Without internet access, put the two zips
in `data/` yourself and run the same command: it reuses them. To download from another place, set `DATA_URL`
to the folder that holds them.

## 3. Install

```powershell
# Windows
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
```
```bash
# Linux / macOS
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
```

Install **torch first**, the build that matches the machine:

```bash
# no GPU:
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
# NVIDIA GPU with a recent driver (>= 560, CUDA 12.6):
python -m pip install torch --index-url https://download.pytorch.org/whl/cu126
# NVIDIA GPU with an older driver (CUDA <= 12.2, check the top right of `nvidia-smi`):
python -m pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cu118
```

Then the rest (versions pinned to match the index):

```bash
python -m pip install -r requirements.txt
```

## 4. The API key

```powershell
Copy-Item .env.example .env      # Windows
```
```bash
cp .env.example .env             # Linux / macOS
```

Open `.env` and fill **`AIGRID_API_KEY=`**. `.env` is git-ignored: the key never leaves the machine.
(Other providers: set `MODEL=gemini` and `GEMINI_API_KEY`, or `MODEL=local` for Ollama, see `config/models.yaml`.)

## 5. Check that everything is in place

```bash
python run.py check
```

The first run downloads the two local models from Hugging Face (~5 GB). It ends with **`all good`**, after
checking the database, the index, torch and the GPU, and running one retrieval.

## 6. Use it

**A task file** (the challenge format): each task goes to its agent: question → Ask, document → Check,
brief → Draft.

```bash
python solve.py eval/tasks_small.json answers.json
```

Input (`document` paths are relative to the task file):
```json
[
  {"id": "q01", "question": "…"},
  {"id": "d01", "document": "files/d01.pdf", "instruction": "…"},
  {"id": "b01", "brief": "…", "instruction": "…"}
]
```
Output, one entry per task in the same order:
```json
[{"id": "q01", "answer": "…", "refused": false, "citations": [{"text": "…", "article": "…"}], "passages": ["…"]}]
```

| Other ways | Command |
|---|---|
| the official runner (45-minute guard, `--resume`, `--profile`, `--no-llm`) | `python run.py tasks.json answers.json` |
| one question | `python run.py ask "Quelle est la durée légale du travail ?"` |
| a notebook (HPC, Jupyter) | `run_tasks.ipynb` (settings in its first cell or as environment variables) |
| the web interface | two terminals: `python -m uvicorn api.main:app --port 8080` and `python -m http.server 8000 --directory web`, then open http://localhost:8000 |

Files written: `answers.json`, the full trace of each task in `outputs/*.json`, the corrected / drafted Word
documents in `outputs/documents/`, logs in `outputs/logs/`.

Offline check of the code (no data, no key needed): `python -m pytest -q`.

## 7. (Optional) Rebuild the knowledge base and the index from scratch

The zips of step 2 are the output of this pipeline, from www.joradp.dz only. Full details:
[collection/README.md](collection/README.md).

| Step | What | Command | Output |
|---|---|---|---|
| 1 | download every gazette PDF 2020-2026, Arabic + French | `python collection/download_pdfs.py` | `data/raw/` |
| 2 | the site's catalogue: one record per text + official links | `python collection/scrape_joradp.py --date-from 01/01/2020 --date-to 30/11/2026 --out data/joradp/collection_2020_2026.jsonl` | `data/joradp/` |
| 3 | PDF → Markdown, no OCR | `collection/notebooks/parse_all.ipynb` | `data/md/` |
| 4 | the knowledge base: texts, articles, amendments, links | `collection/notebooks/build_database.ipynb` | `data/db/jo.sqlite` |
| 5 | the index: bge-m3 embeddings → ChromaDB (GPU) | `collection/notebooks/embeddings_chroma.ipynb` | `data/chroma/` |

## Common problems

| Message | Fix |
|---|---|
| `jo.sqlite not found` / `chroma folder not found` | step 2 |
| `wrong checksum` in `get_data` | the download was cut: run it again |
| `set AIGRID_API_KEY` | step 4 |
| `CUDA error: … busy or unavailable` | torch is newer than the GPU driver: the cu118 line of step 3, or `JO_DEVICE=cpu` in `.env` |
| very slow | no GPU: normal on CPU (1-3 min per document); keep `JO_DEVICE` empty to use a GPU when there is one |

More in [RUN.md](RUN.md#9-troubleshooting).

---

## For the team: publish the data once (Release `data-v1`)

The scripts download from `…/releases/download/data-v1/`. Create it once, from the machine that has the zips:

```powershell
gh release create data-v1 data\jo.zip data\chroma.zip --title "Knowledge base and index (2020-2026)" --notes "jo.zip -> data/db/jo.sqlite, chroma.zip -> data/chroma/. Use scripts/get_data.ps1 or scripts/get_data.sh."
```

Or on github.com: **Releases → Draft a new release → tag `data-v1`**, attach the two zips, publish.
If the repository is private, the supervisor needs access to it (the Release follows the repository's access).
If the data changes, upload new zips and update the two SHA-256 values in `scripts/get_data.ps1` and
`scripts/get_data.sh`.
