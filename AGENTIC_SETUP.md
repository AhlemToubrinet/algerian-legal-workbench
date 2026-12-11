# Agentic development setup

How every team member sets up the same environment and works on Ask, Draft or Check on top of the shared
agentic layer. For running the whole workbench (data, models, the challenge command) see [RUN.md](RUN.md);
for what each file does see [AGENTIC_ARCHITECTURE.md](AGENTIC_ARCHITECTURE.md).

## 1. Python

- **Python 3.12** is the reference version (RUN.md).
- The code and tests also run on 3.11 (the school HPC image) and 3.13 (tested on Windows).
- Do not use 3.10 or older: the pinned numpy 2.4 needs 3.11+.

```powershell
python --version
```

## 2. Virtual environment and dependencies

From the repository root (the folder with `run.py`):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
```

- **torch first.** Use the CPU build above, or the GPU build:
  `--index-url https://download.pytorch.org/whl/cu126`.
- `requirements.txt` pins the versions the Chroma index was built with. Do not upgrade `chromadb`.
- `requirements-dev.txt` adds `pytest` only.

Linux / HPC: `source .venv/bin/activate` instead of `Activate.ps1`.

## 3. Configuration

```powershell
Copy-Item .env.example .env
```

| Variable | When you need it |
|---|---|
| `MODEL` | `mock` for development (no key, no network); `hosted` / `gemini` / `local` for real runs |
| `AIGRID_API_KEY` / `GEMINI_API_KEY` | only for `MODEL=hosted` / `MODEL=gemini` |
| `MODEL_FAST` | optional: a cheaper profile for the fast steps (guard, plan, verify, extract, outline…) |
| `AGENT_TIME_BUDGET` | optional: seconds per interactive request (default 55) |
| `AGENT_TASK_BUDGET` | optional: seconds per task in the batch run (default 150) |
| `JO_DEVICE` | optional: `cpu` to force the CPU (e.g. when the GPU is full) |

- `.env` is git-ignored. Never commit it and never paste keys in code, issues or chat.
- Feature code never names a model. It names a **step** (`acall("analyze", …)`), and `gateway/config.py`
  `STEP_TIER` decides which model that step uses.

## 4. Tests (offline)

```powershell
$env:MODEL = "mock"
python -m pytest tests -q
```

- No GPU, API key, index or network is needed.
- The retrieval tests use **fictional** sources (`tests/fixtures/legal_sources.py`).
- They check plumbing, contracts and rules, not legal quality.
- Run them before every commit.

| File | Covers |
|---|---|
| `tests/test_gateway.py` | gateway: retries, schemas, cache, mock, embeddings |
| `tests/test_schemas.py` | shared schemas |
| `tests/test_sources.py` | SourcePool: stable tags, de-duplication, repealed / amended rule |
| `tests/test_runtime.py` | async runtime over rag |
| `tests/test_budget_trace.py` | time budget, trace and redaction |
| `tests/test_model_policy.py` | step → model policy |
| `tests/test_shared.py` | guard, planner, researcher, writer, verifier, repair, finalize, citation checks |
| `tests/test_tools.py` | backend tools: registry, validation, paths, DOCX |
| `tests/test_features.py` | Ask, Check, Draft end to end, Pipeline, original entry points |
| `tests/test_integration.py` | the sample task file end to end, answers.json format, isolation |

## 5. Running the application

These need the data in `data/` (RUN.md section 2):

```powershell
python run.py --profile mock --no-llm check            # data, packages, retrieval (no model)
python run.py --profile mock ask "ما هي مهام الوكالة الجزائرية لترقية الاستثمار؟"
python run.py --profile hosted tasks.json answers.json   # the challenge run (needs the key)
```

- Options go **before** the command: `--profile`, `--device cpu`, `--no-llm`, `-v`.
- On a CPU-only laptop, loading the retriever takes 1–6 minutes and one search several minutes. Use the HPC or a
  GPU for real runs, and `MODEL=mock` with the offline tests for development.
- Every run saves a full record of each task in `outputs/`. `.docx` drafts go to `outputs/documents/`.

## 6. Using the shared RAG in feature code

Never call `rag` directly from async code. Its search calls `asyncio.run` internally and blocks. Go through
the runtime, which runs it in a worker thread:

```python
from agentic.runtime import Runtime            # given to your agent as `rt`
pool = rt.new_pool(state.lang)                  # SourcePool: stable tags S1, S2…, de-duplicated
found = await research(queries, pool, rt, per_query=3, max_new=6, budget=state.budget, trace=state.trace)
pool.applicable("S2")                           # the wording in force; repealed -> its replacement (S2-R)
```

Rules:
- Legal content comes **only** from the pool's sources, cited by tag `[S1]`.
- A repealed article is never the law in force: use `pool.applicable(tag)`.
- The user's document or brief is never a legal source.

## 7. Where each person works

| Person | Owns (edits freely) | Reads, does not edit |
|---|---|---|
| Ahlem | shared layer (below) + `agentic/ask/` | — |
| Member 2 | `agentic/draft/` (`agent.py`, `prompts.py`, `schemas.py`) + its tests | shared layer |
| Member 3 | `agentic/check/` (`agent.py`, `clauses.py`, `prompts.py`, `schemas.py`) + its tests | shared layer |
| Retrieval owner | `rag/` | — |

**Shared files: do not modify independently.** Ask the shared-layer owner, because a change affects all
three features:

- `agentic/schemas.py`, `sources.py`, `state.py`, `runtime.py`, `budget.py`, `trace.py`
- `agentic/shared/*`, `agentic/tools/*`, `agentic/graph.py`, `agentic/pipeline.py`, `agentic/prompts.py`,
  `agentic/verify/citations.py`
- `gateway/*`, `config/models.yaml`, `run.py`, `tests/fixtures/*`

**Working in your feature:**
- Change the composition in your `agent.py`. Each feature calls the shared components its own way, and there is
  no common sequence to follow.
- Put feature-only models in your `schemas.py` and prompts in your `prompts.py`.
- Name new model steps so `STEP_TIER` picks the right tier (e.g. `check.extract` is fast). If you need a new
  tier entry, ask.
- Keep `run(state, rt, *, use_llm=True, **options) -> dict` and return `finalize(...)`'s result: that keeps the
  answers.json format and the trace.
- Add tests in `tests/test_<feature>_*.py` using `tests/fixtures/legal_sources.py`. Use fictional legal text
  only.

## 8. Git

- Work on a branch per feature, created from the shared-layer branch once it is merged.
- Don't commit `.env`, `data/`, `outputs/`, `.llm_cache/` or `.venv/`; `.gitignore` already excludes them.
- Don't commit from the HPC copy. Its files have Windows line-ending changes; edit on your machine and pull
  on the HPC.
