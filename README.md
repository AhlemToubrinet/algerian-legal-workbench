# Algerian Legal Workbench

A bilingual (Arabic / French) legal workbench grounded only in the Journal Officiel
(JORADP), issues from 1 January 2020 to 30 November 2026. It answers questions (Ask),
checks documents against the law (Check) and drafts new ones (Draft). Every claim
is one click from the gazette page it comes from.

## Architecture

    gateway/   model access only: acall (LLM), aembed (embeddings)
    rag/       retrieval and legal context: retrieve, get_passage, build_index
    agentic/   ask / check / draft / verify workflows, Pipeline, TaskOutput
    api/       HTTP back end for web/          web/   front end

Dependencies point one way: gateway ← rag ← agentic ← api ← web.
rag uses the gateway only for embeddings; agentic calls the LLM through it.
The reranker (rag/retriever.py) is a local model and is not behind the gateway.

## Run command

```bash
python run.py tasks.json answers.json
```

## Setup

_TODO: prerequisites, install steps, rebuilding the collection._

## AI gateway

Model provider and model are selected by one environment variable, `MODEL`. Embeddings are selected by `EMBEDDING_MODEL`.

| Variable | Default | Meaning |
|---|---|---|
| `MODEL` | `config/models.yaml` `active` profile | a profile name (`hosted`, `local`, `gemini`) or `mock` (no network, for tests) |
| `MODEL_FAST` | unset (= `MODEL`) | optional cheaper model for the planning step; the gateway works without it |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` | must be the model the Chroma index was built with; remote embedding providers are refused |
| `LLM_CACHE` | `.llm_cache/` | content-addressed cache for LLM answers and embeddings |
| `LLM_CONCURRENCY` | `8` | parallel provider calls |
| `TASK_TIMEOUT` | `240` | seconds per provider call |

The gateway is the only place that calls a model: `gateway/` (`acall`, `aembed`). API keys are read from the environment or `.env` under the name each profile gives (`api_key_env`), never stored in the code.

**Hosted run** (the key goes in `.env`, see `.env.example`):

```powershell
$env:MODEL = "hosted"
python run.py tasks.json answers.json
```

**Local run** (Ollama):

```powershell
ollama pull qwen3:8b
ollama serve
$env:MODEL = "local"
python run.py tasks.json answers.json
```

Check the setup with `python run.py check`, which prints the model, the embedding model, and whether the endpoint answers.

**Re-runs.** LLM answers and embeddings are cached on disk by a hash of their inputs, so an identical re-run makes no provider call. A fresh run with a model at temperature above 0 may differ from the cached one.

**Cost.** Hosted runs used the profile's provider and model; the full `samples.json` run cost approximately `[TO FILL: measured cost]`. Local runs cost $0.

**What was run and what is only documented.** Run: the offline test suite (`python -m pytest tests/`, provider and encoder faked). Not yet run: the hosted run, the local run, and an end-to-end run against the full index. Those commands are documented above and stay documented until they have been run.

The reranker (`BAAI/bge-reranker-v2-m3`) is a local model used by retrieval, outside the gateway. `JO_DEVICE` sets the device for the embedding and reranking models.

## Repository layout

| Folder | Content | Owner |
|---|---|---|
| `collection/` | Scraper, PDF parsing, segmentation, FR/AR alignment, amendments | A |
| `rag/`, `agentic/ask`, `agentic/verify` | Hybrid retrieval, Ask, citation checks | B |
| `agentic/check`, `agentic/draft` | Agentic Check and Draft workflows | C |
| `web/`, `config/`, `gateway/` | Interface, AI gateway | D |
| `api/` | FastAPI serving the core to the UI | shared |
| `eval/`, `tests/` | Dev set, scoring harness, tests | shared |
| `docs/` | Architecture, solution document, video, screenshots | shared |

`data/` is git-ignored: PDFs and indexes are rebuilt by the scripts in `collection/`.

## Approach

See [APPROACH.md](APPROACH.md).

## License

MIT
