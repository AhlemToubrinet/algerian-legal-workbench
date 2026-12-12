# Quick start: from the repository to the agents

Five steps to use Sanad: ask a question, check a document, or draft one.
More details and troubleshooting: [SETUP.md](SETUP.md).

## 1. Get the repository

```bash
git clone https://github.com/AhlemToubrinet/algerian-legal-workbench.git
cd algerian-legal-workbench
```

Already cloned? Get the latest version:

```bash
git pull
```

## 2. Get the data (knowledge base + index)

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File scripts\get_data.ps1
```
```bash
# Linux / macOS
bash scripts/get_data.sh
```

It ends with `done: data/db/jo.sqlite and data/chroma/ are ready`.
(If you received `jo.zip` and `chroma.zip` directly, put them in `data/` first: the script will use them.)

## 3. Install (once)

```powershell
# Windows
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install torch --index-url https://download.pytorch.org/whl/cu118   # GPU; for CPU only: .../whl/cpu
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```
```bash
# Linux / macOS
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install torch --index-url https://download.pytorch.org/whl/cu118   # GPU; for CPU only: .../whl/cpu
python -m pip install -r requirements.txt
cp .env.example .env
```

Open `.env` and write the API key: `AIGRID_API_KEY=...`

Check that everything is ready (the first time it downloads two models, ~5 GB):

```bash
python run.py check
```

It must end with `all good`.

## 4. Start the backend and the frontend

**The easy way: one command** (from any folder, no need to activate the environment):

```powershell
# Windows: opens the backend and the frontend in two windows, then the browser
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```
```bash
# Linux / macOS: both in this terminal, Ctrl+C stops both
bash scripts/start.sh
```

Then use **http://localhost:8000**. To stop on Windows, close the two server windows.

**Or by hand**, in two terminals, both **in the repository folder** (`cd algerian-legal-workbench`), with the
environment activated (`.\.venv\Scripts\Activate.ps1` on Windows, `source .venv/bin/activate` on Linux / macOS).
Without activation, `uvicorn` is "not recognized": then write `.\.venv\Scripts\python.exe -m uvicorn …` instead.

**Terminal 1: the backend (API, the agents)**

```bash
python -m uvicorn api.main:app --port 8080
```

Wait for `Uvicorn running on http://127.0.0.1:8080`. Keep it open.

**Terminal 2: the frontend (web interface)**

```bash
python -m http.server 8000 --directory web
```

Then open **http://localhost:8000** in a browser.

> Open port **8000** (the interface), not 8080: 8080 is the API, it answers the interface, not the browser.

## 5. Use the agents

| Page | Agent | What to do | Time |
|---|---|---|---|
| **Demander** | Ask | type a question about Algerian law, in French or Arabic | ~10-60 s |
| **Vérifier** | Check | drop a contract (PDF, Word, text) or click the sample, then **Analyser** | 1-3 min |
| **Rédiger** | Draft | describe the document, answer the two questions, then **Rédiger** | 1-2 min |

Every answer shows the article of the Journal officiel it comes from (click it to read the text and open the
gazette PDF). Vérifier and Rédiger also give a Word (.docx) file to download.
The first request after starting the backend is slower: it loads the models.

## 6. Without the interface: a JSON file of tasks

`solve.py` reads a JSON file, sends **each task to the right agent**, and writes all the answers to one JSON
file. The backend and frontend of step 4 are not needed for this (only steps 1-3).

### The input file

A list of tasks. The field present in each task decides the agent:

| Field | Agent | Other fields | Example |
|---|---|---|---|
| `question` | **Ask** | — | `{"id": "q01", "question": "…"}` |
| `document` | **Check** | `instruction`: what to check | `{"id": "d01", "document": "files/contrat.pdf", "instruction": "…"}` |
| `brief` | **Draft** | `instruction`: what to write | `{"id": "b01", "brief": "…", "instruction": "…"}` |

- `id` names the task in the answers (given automatically as `t01`, `t02`… when missing).
- `document` is a path **relative to the JSON file's folder** (PDF, Word `.docx` or text).
- Questions and instructions can be in French or Arabic; the answer comes in the same language.

Example, `my_tasks.json` (a ready one: `eval/tasks_small.json`):

```json
[
  {"id": "q01", "question": "Quelle est la durée légale hebdomadaire du travail ?"},
  {"id": "q02", "question": "ما هو الأجر الوطني الأدنى المضمون المعمول به حاليا؟"},
  {"id": "d01", "document": "files/d01.txt", "instruction": "Vérifie la conformité de ce contrat."},
  {"id": "b01", "brief": "Une PME veut recruter une assistante en CDI.", "instruction": "Rédige le contrat."}
]
```

### Run it

```bash
python solve.py my_tasks.json answers.json
```

(Without the second name, the answers go to `answers.json` next to the task file.)

It loads the models once, then shows each task and its agent:

```
4 tasks from my_tasks.json; loading the models (once)…
[1/4] q01 -> Ask agent …
    done in 16s | refused=False | 2 citations
[2/4] q02 -> Ask agent …
[3/4] d01 -> Check agent …
[4/4] b01 -> Draft agent …
wrote 4 answers to answers.json
```

The answer file is rewritten after every task: if the run is stopped, the finished answers are kept.

### The output file

One answer per task, in the same order as the input:

```json
[
  {
    "id": "q01",
    "answer": "… the full answer, in Markdown …",
    "refused": false,
    "citations": [{"text": "Décret présidentiel n° 26-01", "article": "Article 1er"}],
    "passages": ["fr-decret_presidentiel-26-01~a1"]
  }
]
```

| Field | Meaning |
|---|---|
| `answer` | the answer (Ask), the report with the corrected version (Check), or the new document (Draft) |
| `refused` | `true` when the agent refused: out of scope, unlawful, or no source in the Journal officiel |
| `citations` | the texts and articles the answer cites |
| `passages` | the ids of the passages of the knowledge base the answer used |

Also written: the Word files of Check and Draft in `outputs/documents/`, and the full trace of each task
(every step, sources, timings) in `outputs/*.json`.

### Other ways to run a task file

| Command | When |
|---|---|
| `python run.py my_tasks.json answers.json` | the official runner: 45-minute guard (tasks past it are answered from the sources only), `--resume` after a crash, `--profile`, `--no-llm` |
| `run_tasks.ipynb` | in Jupyter or on an HPC: settings in its first cell (or `TASKS=… ANSWERS=…` environment variables) |

## Stop

`Ctrl+C` in each of the two terminals.

## If something goes wrong

| Problem | Fix |
|---|---|
| the page says Sanad cannot answer | terminal 1 (backend) is not running, or still loading: look at it |
| `{"detail":"Method Not Allowed"}` | you opened port 8080; open http://localhost:8000 |
| `set AIGRID_API_KEY` | the key is missing in `.env` |
| `CUDA error … busy or unavailable` | write `JO_DEVICE=cpu` in `.env` (slower), or see SETUP.md step 3 |
| `jo.sqlite not found` | step 2 |
| address already in use (port 8080 or 8000) | a server is already running: use it, or stop it first |
