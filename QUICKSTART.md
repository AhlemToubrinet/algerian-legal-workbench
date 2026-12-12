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

Two terminals, both in the repository folder, with the environment activated
(`.\.venv\Scripts\Activate.ps1` on Windows, `source .venv/bin/activate` on Linux / macOS).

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

### Without the interface: a JSON file

Write the tasks in a file (document paths are relative to the file):

```json
[
  {"id": "q01", "question": "Quelle est la durée légale hebdomadaire du travail ?"},
  {"id": "d01", "document": "files/d01.txt", "instruction": "Vérifie la conformité de ce contrat."},
  {"id": "b01", "brief": "Une PME veut recruter une assistante en CDI.", "instruction": "Rédige le contrat."}
]
```

Then:

```bash
python solve.py eval/tasks_small.json answers.json
```

Each task goes to its agent (question → Ask, document → Check, brief → Draft), and `answers.json` gets one
answer per task: `{"id", "answer", "refused", "citations", "passages"}`.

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
