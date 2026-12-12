# How to run the Algerian Legal Workbench

This guide is for a fresh Windows machine with PowerShell. Every command is meant to be
run from the **repository root** (the folder that contains `run.py`).

Status of each step is marked: **verified** (run on this machine), or **not yet verified**.

---

## 1. What you need

| Item | Why | Size |
|---|---|---|
| Python 3.12 | the code is written for it | — |
| Git | to get the code | — |
| The data: `jo.zip` and `chroma.zip` | the legal database and the search index | ~1.4 GB extracted |
| Internet, first run only | downloads the embedding and reranking models from Hugging Face | ~5 GB |
| A model: a hosted API key **or** Ollama | the language model that writes answers | — |
| An NVIDIA GPU (optional) | faster embeddings; CPU works but is slower | — |

Without a GPU, a single question can take tens of seconds. The full task file has a
45-minute limit on the challenge, so use a GPU if you have one.

---

## 2. Put the data in place

The workbench reads two things from `data/`:

```
data/
  db/
    jo.sqlite            <- from jo.zip (the zip contains jo.sqlite at its root)
  chroma/                <- from chroma.zip (the zip contains a chroma/ folder)
    chroma.sqlite3
    VERSION.txt
    ...
```

Extract them with PowerShell:

```powershell
New-Item -ItemType Directory -Force data\db | Out-Null
Expand-Archive -Path data\jo.zip -DestinationPath data\db -Force
Expand-Archive -Path data\chroma.zip -DestinationPath data -Force
```

Check that the paths are right:

```powershell
Test-Path data\db\jo.sqlite
Test-Path data\chroma\chroma.sqlite3
```

Both must print `True`. If `Expand-Archive` complains about the zip, run `unzip -t data\chroma.zip`
(from Git Bash) first: a truncated download fails that test.

> `data/` is git-ignored. Do not commit it.

---

## 3. Install the Python environment

Create an isolated environment inside the repository, so nothing else on the machine is affected:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
```

Install **torch first**, for your machine:

```powershell
# CPU only (works everywhere):
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu

# or NVIDIA GPU, CUDA 12.6 (needs an NVIDIA driver >= 560):
# python -m pip install torch --index-url https://download.pytorch.org/whl/cu126

# or NVIDIA GPU with an older driver (e.g. 53x / 55x, CUDA <= 12.2): the CUDA 11.8 build
# python -m pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cu118
```

Check which CUDA your driver supports with `nvidia-smi` (top right, «CUDA Version»). The torch build must not
be newer than it. Test the GPU with:

```powershell
.\.venv\Scripts\python.exe -c "import torch; print(torch.__version__, torch.ones(1, device='cuda'))"
```

Then the pinned packages:

```powershell
python -m pip install -r requirements.txt
```

The versions in `requirements.txt` are the ones the Chroma index was built with. Do not upgrade
`chromadb` without rebuilding the index.

**Status:** not yet verified on a clean machine. Earlier on this machine the system `torch` failed with
`DLL load failed while importing _C`; a fresh install into `.venv` is the fix.

---

## 4. Configure the model and the keys

Create the file `.env` at the repository root (copy `.env.example`):

```powershell
Copy-Item .env.example .env
notepad .env
```

Fill in only the key you need:

```
AIGRID_API_KEY=your-key      # for MODEL=hosted
GEMINI_API_KEY=your-key      # for MODEL=gemini
```

Never commit `.env`. It is git-ignored.

### The one setting that picks the model

| `MODEL` | What it uses | Needs |
|---|---|---|
| `hosted` | the ai-grid API (Qwen3 thinking model) | `AIGRID_API_KEY` |
| `gemini` | Google Gemini 2.5 Flash, OpenAI-compatible endpoint | `GEMINI_API_KEY` |
| `local` | Ollama on this machine (`qwen3:8b`) | Ollama running |
| `mock` | no model: canned replies, for tests | nothing |

Set it for the current PowerShell window:

```powershell
$env:MODEL = "hosted"
```

Or pass it on each command with `--profile`:

```powershell
python run.py --profile local ask "ما هي مهام الوكالة الجزائرية لترقية الاستثمار؟"
```

If `MODEL` is not set, the `active` profile in `config/models.yaml` is used (currently `hosted`).

Other settings (all optional):

| Variable | Default | Meaning |
|---|---|---|
| `MODEL_FAST` | same as `MODEL` | a cheaper model for the planning step |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` | **must** be the model the index was built with; changing it breaks retrieval |
| `LLM_CACHE` | `.llm_cache/` | where answers are cached |
| `LLM_CONCURRENCY` | `8` | parallel model calls |
| `TASK_TIMEOUT` | `240` | seconds per model call |
| `JO_DEVICE` | auto | device of the embedding and reranking models, for Ask, Check and Draft: empty = GPU when it works, else CPU with a warning; `cuda` (or `gpu`) = GPU only, with a clear error if it cannot start; `cpu` |

### Local model with Ollama

```powershell
ollama pull qwen3:8b
ollama serve
```

Leave `ollama serve` running in its own window, then set `$env:MODEL = "local"`.

---

## 5. Check that everything works

```powershell
python run.py check
```

This prints the model in use, the embedding model, whether the database and index are present,
the Chroma version, the GPU, whether the model answers, and whether retrieval returns a result.
The last line is `all good` or `something is missing`.

To check without calling a model:

```powershell
python run.py --no-llm check
```

**Status:** not yet verified. This section will be updated with the real output.

---

## 6. Run the commands

### Ask a question

```powershell
python run.py ask "ما هي مهام الوكالة الجزائرية لترقية الاستثمار؟"
```

Prints the answer with its citations and a source table. Each citation links to the gazette page.

### Retrieval only (no model call)

```powershell
python run.py context "missions de l'agence …"
```

Shows the legal context the model would have received. Useful to check retrieval on its own.

### The challenge run: task file to answers

```powershell
python run.py tasks.json answers.json
```

- `tasks.json` is a list of tasks: `question`, `document` + `instruction`, or `brief` + `instruction`.
- Document paths are relative to the folder of `tasks.json`.
- `answers.json` is written atomically, so a crash never leaves a half-written file.
- To continue after an interruption, add `--resume`:

```powershell
python run.py tasks.json answers.json --resume
```

Try it with the sample file, which is in `eval/`:

```powershell
python run.py eval\samples.json eval\answers_hosted.json
```

**Status:** not yet verified on this machine.

Every run also saves a full record of each task in `outputs/` (the steps taken, the sources, the prompt and the answer).

---

## 7. Test without any model or network

```powershell
$env:MODEL = "mock"
python -m pytest tests\ -q
```

These tests replace the model, the embedding model and the retriever with fakes. They check the gateway's
retry, validation, caching and dimension rules, and the agentic layer (Ask, Check, Draft workflows, shared
components, tools). The list of test files is in [AGENTIC_SETUP.md](AGENTIC_SETUP.md).

**Status:** verified; see AGENTIC_SETUP.md section 4 for the current count.

`python run.py context` and `python run.py ask` with `MODEL=mock` still load the local embedding and
reranking models, so they need the data (section 2) and the models downloaded once. Only the tests
in this section are fully offline.

---

## 8. Where the model code lives

Everything that talks to a model is in `gateway/`:

| File | Job |
|---|---|
| `config.py` | reads `MODEL`, `MODEL_FAST`, `EMBEDDING_MODEL` and the other settings |
| `llm.py` | `acall(name, system, user, schema)`: the chat model, validated output |
| `embed.py` | `aembed(texts)`: the embedding model (local only) |
| `cache.py` | the disk cache shared by both |
| `usage.py` | counters: calls, cache hits, tokens |
| `errors.py` | `GatewayError`, `SchemaValidationError`, `ProviderError` |

The rest of the code imports only from `gateway`. The reranker
(`rag/retriever.py`) is a local model and is not behind the gateway.

---

## 9. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `jo.sqlite not found` | data not extracted to `data\db` | section 2 |
| `chroma folder not found` | `chroma.zip` not extracted to `data\chroma` | section 2 |
| `DLL load failed while importing _C` | a broken torch install | reinstall torch into `.venv` (section 3) |
| `collection … stores N-dim vectors but the embedding model gives M-dim` | `EMBEDDING_MODEL` does not match the index | unset `EMBEDDING_MODEL` (default `BAAI/bge-m3`) |
| `remote embeddings are not supported` | `EMBEDDING_MODEL` set to a provider model | use a local model |
| `set AIGRID_API_KEY in the environment or in .env` | key missing for the chosen `MODEL` | add it to `.env` |
| `LLM failed after 3 attempts` | the endpoint is down, or Ollama is not running | `ollama serve`, or check the network |
| `UnicodeEncodeError` in the console | Windows console encoding | `$env:PYTHONUTF8 = "1"` |
| `CUDA error: CUDA-capable device(s) is/are busy or unavailable` | the torch CUDA build is newer than the driver supports | install the cu118 build (section 3), update the NVIDIA driver, or `$env:JO_DEVICE = 'cpu'` |
| Very slow answers | CPU-only machine | use a GPU, or `$env:MODEL="hosted"` |

---

## 10. What is verified and what is not

**Verified on this machine:**
- The offline gateway tests (11 pass).
- The data archives pass the integrity test (`unzip -t`).

**Not yet verified (to be filled in after the checks):**
- `python run.py check` with the real index.
- The sample run, and that two runs give identical outputs from the cache.
- A hosted run and a local run.
- The cost of a full run.
