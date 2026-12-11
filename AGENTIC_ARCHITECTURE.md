# Agentic architecture (shared layer)

This document describes the shared agentic layer **as implemented**. It is updated at the end of every
implementation phase. Anything not listed under "Implemented" does not exist yet.

Status: **all 6 phases done** (shared contracts; runtime and execution infrastructure; shared components;
backend tools; feature workflows and integration; setup, documentation and integration tests).
Setup for developers: [AGENTIC_SETUP.md](AGENTIC_SETUP.md).
Branch: `shared-agents` (local).

## End-to-end flow (as implemented)

```
run.py / notebook ──▶ Pipeline.solve / ask / check_document / draft_brief         (sync, public entry)
                          └─ run_sync(graph.run_workflow(task, base_dir, rt, use_llm))
graph.run_workflow ──▶ new_state(task): WorkflowState + Trace(state.steps) + Budget.interactive() (55 s)
                   ──▶ <feature>.agent.run(state, rt, use_llm)                        (feature's own composition)
                   ──▶ on exception: error entry (refused, no citations): the task is never lost
ask/agent.py    guard → research([question]) → write("answer") → verify → repair? → finalize
check/agent.py  tool:read_document → guard → split_clauses → make_plan → research → write_structured("analyze",
                CheckReport) → validate_findings → render_report → verify (document quotes allowed) → finalize
draft/agent.py  guard → make_plan → outline? → research → write("draft") → verify → repair? → finalize
                → tool:create_docx (outputs/documents/*.docx)
finalize        → state.output (TaskOutput) → answers.json entry {answer, refused, citations, passages}
```

## Layers

```
gateway/   the only code that calls a model      acall(name, system, user, Schema), aembed, MODEL / MODEL_FAST / mock
rag/       retrieval and legal context            Searcher, ContextBuilder (current_version, text_info, format_source)
agentic/   workflows                              Pipeline (public entry), graph, ask/ check/ draft/, verify/
           + shared layer (this document)         schemas.py, sources.py, state.py, runtime.py, budget.py, trace.py
```

How the shared pieces fit together (Phases 1–2):

```
sync entry (Pipeline / run.py) ── run_sync(coro) ──▶ async workflow (one event loop)
                                                        │  WorkflowState: pool, plan, answer, errors,
                                                        │                 trace ─▶ state.steps, budget
                                                        ├─ budget.run(acall("guard"|"plan"|…, Schema), step, cap)
                                                        │        └─ gateway: STEP_TIER picks MODEL_FAST / MODEL
                                                        └─ runtime.retrieve / build / add_evidence(pool, …)
                                                                 └─ worker thread + one lock ─▶ rag (blocking)
```

Dependencies point one way: `gateway ← rag ← agentic`. The shared layer reuses `gateway.acall` (no second LLM
client) and rag's `ContextBuilder` methods (no second retriever) and `agentic/verify/citations.py` (no second
citation checker).

## Implemented

### Phase 1: shared contracts

| File / Component | Kind | Purpose | Ask usage | Draft usage | Check usage |
|---|---|---|---|---|---|
| `agentic/schemas.py` (new) | shared | Pydantic models every feature exchanges with the model (through `acall`) and with the shared components. Re-exports `Plan`, `TextAnswer` from the gateway. | `Claim`, `ClaimVerdict`, `VerifyReport`, `GuardDecision` | `Requirement`, `DraftSection`, `Claim`/`VerifyReport`, `GuardDecision`, `ToolCall`/`ToolResult` (document output) | `Finding`, `Requirement`, `VerifyReport`, `GuardDecision` |
| `agentic/sources.py` (new) | shared | `SourcePool`: the sources of one workflow with **stable tags**, de-duplication, the **legal-version rule** (`applicable()`), quote material (`source_texts()`), prompt block. | Pool for the question's sources; `applicable()` to state the law in force | Pool across the requirement searches | Pool across the per-clause searches; `source_texts()` for quote checks |
| `agentic/state.py` (extended) | shared | `WorkflowState` gains the fields a run carries (task id, material, plan, pool, answer, refused, verification, artifacts, errors). `TaskOutput` (answers.json entry) **unchanged**. | carries question, pool, answer, verification | carries brief, plan, sections in `artifacts`, files | carries document text, clauses and findings in `artifacts` |
| `tests/fixtures/legal_sources.py` (new) | test | **Fictional** sources with rag's exact shape, and `FakeBuilder` = the real `ContextBuilder` with its two SQLite lookups served from dicts. | feature tests | feature tests | feature tests |
| `tests/test_schemas.py`, `tests/test_sources.py` (new) | test | Offline tests of the above. | | | |

#### `agentic/schemas.py`

- Every field has a default, so every schema validates from `{}`: this is what the gateway's mock mode returns
  (`MODEL=mock`), so workflows run end to end offline.
- Tags are normalised (`"[s1]"` → `"S1"`); a non-list value raises a validation error so the gateway re-asks the
  model (up to 3 attempts, `gateway/llm.py`). Whether a tag *exists* is not checked here but against the pool.
- `VerifyReport.ok` is False when there is an issue or a claim is `partial`/`unsupported`: the signal to repair.
- `Finding.label`: `compliant | non_compliant | missing | to_verify` (the four assessments of `check/prompts.py`).
- `ToolCall` / `ToolResult`: the structured request and result of a backend tool (the tool system is Phase 4).
- Feature-only schemas go in `agentic/<feature>/schemas.py` (Phase 5), not here.

#### `agentic/sources.py`: why it exists

`ContextBuilder.complete()` numbers its results `S1..Sn` on every call and writes the tag into each text block
(and «see above [Sx]» cross-references). Merging two retrievals would give two `S1`s. The pool:

1. gives each new source the next free tag **once** and never renumbers; earlier blocks are never re-written;
2. de-duplicates by `part_id` (else `chunk_id`), keeping the first tag and the best retrieval probability;
3. builds blocks with rag's own `format_source`, keeping one `seen` map per workflow (a text's visas and annexes
   appear once, under the first tag that showed them);
4. accepts raw evidence (`add_evidence`, completed via `current_version` + `text_info`) or rag's completed
   sources (`add_sources`, re-tagged);
5. stores entries in `ContextBuilder`'s shape (`{tag, ev, cv, info, block}`), so `verify/citations.py`
   (`check`, `link`, `table`, `fallback_answer`, `citation_list`) works on `pool.sources` unchanged.

**Legal-version rule** (`pool.applicable(tag)`), in one place for all features:

| Source state | Applicable wording | Cite as | `historical` |
|---|---|---|---|
| in force | the published wording | `Sx` | False |
| amended | the newest wording (`cv.current_text`) | `Sx` | False |
| repealed, replacement found | the replacement's current wording | `Sx-R` | True |
| repealed, no replacement | none (`text=None`) | `Sx` (as history only) | True |

`cv.current_text` of a repealed article (the last wording before repeal) is never returned as applicable law.

Blocking note: `add_evidence` queries SQLite through the builder. Async code must call it through the runtime
adapter (Phase 2), not directly on the event loop.

#### `agentic/state.py`

`WorkflowState(kind, request, lang, steps, output)` keeps its original fields and order, plus:
`task_id`, `material`, `material_name`, `plan`, `pool`, `answer`, `refused`, `verification`, `artifacts`
(feature-specific intermediate results), `errors` (`add_error(step, exc)` records without raising),
`feature` (`question→ask`, `document→check`, `brief→draft`), `sources` (the pool's sources).

### Phase 2: runtime and execution infrastructure

| File / Component | Kind | Purpose | Ask usage | Draft usage | Check usage |
|---|---|---|---|---|---|
| `agentic/runtime.py` (new) | shared | Async adapter over the existing rag service: one `Searcher`/`ContextBuilder` per process, every rag call in a worker thread behind one lock; `run_sync` for sync entry points. | `retrieve`/`build` for the question, `add_evidence` into its pool | one `retrieve` per requirement, merged in one pool | one `retrieve` per clause/requirement, merged in one pool |
| `agentic/budget.py` (new) | shared | One deadline for the whole workflow; each step runs with `budget.run(aw, step, cap)`; `can_afford` decides optional steps. | 55 s interactive; skip repair when short | sub-budgets per section (`child`) | sub-budgets per clause (`child`) |
| `agentic/trace.py` (new) | shared | Step records (status, duration, LLM calls, metadata) written into `WorkflowState.steps`, sanitised. | shown in the UI / saved result | same | same |
| `gateway/config.py` (modified) | shared | `STEP_TIER`: the single step → fast/strong model table; `profile_for_step` applies it; `describe_policy()`. | `answer` strong, `guard`/`plan`/`verify` fast | `outline` fast, `draft` strong | `extract` fast, `analyze` strong |
| `agentic/state.py` (modified again) | shared | adds `trace` and `budget` fields to `WorkflowState` | | | |
| `tests/test_runtime.py`, `tests/test_budget_trace.py`, `tests/test_model_policy.py` (new) | test | Offline tests of the above. | | | |

#### `agentic/runtime.py`

Why: rag is synchronous, and `Searcher._vector` itself calls `asyncio.run(aembed(...))`
(`rag/retriever.py`). On a running event loop that fails. The runtime:

- runs each rag call with `asyncio.to_thread` (no loop in the worker thread, so rag's own `asyncio.run` works);
- holds **one lock** for all rag calls: one reranker, encoder and SQLite connection are shared, so calls run one
  at a time while LLM calls (async, in the gateway) still run concurrently;
- owns **one** `Searcher` + `ContextBuilder`, loaded on first use (`ensure_loaded()` to load at start-up);
  `Runtime(searcher=…)` / `Runtime(context=…)` reuse already-loaded objects (Phase 5: `Pipeline` shares its own
  instead of loading a second copy); `get_runtime()` / `set_runtime()` manage the process-wide one;
- turns rag failures into `RetrievalError` (the original error chained); missing data is reported as
  `FileNotFoundError` → `RetrievalError`;
- `new_pool(lang)` gives a `SourcePool` bound to the shared builder (loaded lazily);
- `run_sync(coro)` starts a workflow from sync code and **never nests** event loops: if the caller's thread
  already runs one (Jupyter, an async server), the workflow runs on its own loop in another thread (Phase 5).

Operations: `retrieve(query, lang, n)`, `build(question, n, lang)`, `add_evidence(pool, evs)`,
`add_sources(pool, sources)`, `text_row(text_id)`, `blocking(fn, …)` (any other rag call).

Limit: a timeout stops the *wait*, not the worker thread; the abandoned rag call finishes in the background
and the next call waits for the lock. Retrieval itself is not made faster.

#### `agentic/budget.py`

- `Budget(seconds)`; `Budget.interactive()` = `AGENT_TIME_BUDGET` seconds, default **55** (UI / CLI request,
  under 1 minute). The 45-minute batch keeps run.py's 42-min guard; per-task budgets for the batch come with the
  parallel batch (not in this work's scope).
- `reserve` (default 3 s) is kept for finalisation and never given to steps.
- `await budget.run(aw, "step", cap=…)`: timeout = min(cap, usable time); raises `BudgetExhausted(step)`
  (a `TimeoutError`) and cancels the step; if no time is left, the step is never started.
- `can_afford(s)`, `check(step)`, `remaining()`, `usable()`, `child(seconds|fraction)` (never outlives the
  parent), `as_dict()`.

#### `agentic/trace.py`

- `Trace(state.steps)` writes into the existing `steps` list (so `result["steps"]` keeps working).
- `with trace.step("name", **meta) as s:` records `status` (`ok`/`error`/`timeout`), `start_s`, `duration_s`,
  the gateway calls made during the step (`llm`: calls, cache hits, tokens; approximate when tasks run
  concurrently), the metadata, and the error; the exception is re-raised. `skip()` and `event()` for
  non-executed steps and decisions.
- `sanitize()`: keys such as `api_key`, `token`, `prompt`, `system`, `messages`, `material`, `document`,
  `brief`, `reasoning` are redacted; values that look like keys (`sk-…`, `AIza…`, `hf_…`, `Bearer …`, JWTs)
  are redacted; strings are cut at 300 chars, lists at 30 items. Metadata cannot overwrite the record fields.

#### Model selection: `gateway/config.py`

One table, `STEP_TIER`; feature code names a **step**, never a model:

| Tier | Steps | Model used |
|---|---|---|
| fast | `guard`, `classify`, `plan`, `grade`, `verify`, `extract`, `format`, `outline` | `MODEL_FAST` if set, else `MODEL` |
| strong | `answer`, `analyze`, `draft`, `repair`, and any unknown step | `MODEL` |

- Dotted names use their last part (`check.extract` → fast).
- `MODEL=mock` wins over `MODEL_FAST` (an offline run never reaches a provider).
- `acall(..., model="x")` still overrides the policy explicitly.
- Change from before: the fast set was `{plan, grade, verify}`; the new fast steps (`guard`, `classify`,
  `extract`, `format`, `outline`) were not used by any existing code, so existing behaviour is unchanged.
- Without `MODEL_FAST` (the current setup), every step uses `MODEL`.

### Phase 3: shared components (`agentic/shared/`)

Building blocks, **not** a fixed pipeline: each feature composes the ones it needs (Phase 5). None runs by
itself. Every component takes optional `budget=` and `trace=`; with them it runs within the workflow deadline
and records a step.

| File / Component | Model step (tier) | Purpose | On failure | Ask | Draft | Check |
|---|---|---|---|---|---|---|
| `guard.py` `guard()` | `guard` (fast) | in scope / out of scope / unlawful / unclear, + language | **fails open** (allowed, reason "not screened"); empty request refused without a call | before retrieval | on the brief | on instruction + start of document |
| `planner.py` `make_plan()` | `plan` (fast) | search queries for a document / brief (`PLAN_PROMPT`, same as `Pipeline._plan`) | instruction used as the only query | optional (multi-part questions) | requirements → queries | clauses → queries |
| `researcher.py` `research()` | none | queries → rag (via runtime) → best distinct articles into the `SourcePool` (same selection as `Pipeline._task`) | failed query skipped and recorded; stops when time is out | `research([q], per_query=n, max_new=n)` | per requirement | per clause / requirement |
| `writer.py` `write()` / `write_structured()` | caller's step (`answer`/`draft`/`analyze`: strong) | one generation with the feature's prompts; strips reasoning; detects `[REFUSED]` | `write`: empty answer + `error` (never raises); `write_structured`: `None` | answer | sections | findings (structured) |
| `verifier.py` `verify()` | `verify` (fast) | deterministic checks (always) + claim support by the cited sources (≤ 8 claims, one call) | semantic part `not_checked`; deterministic part always done | yes | yes | yes (document quotes allowed) |
| `repair.py` `repair()` | `repair` (strong) | one rewrite fixing the reported issues | original kept; skipped when ok / no time (`MIN_SECONDS` 20) / refused; rewrite kept **only if it has fewer issues** | optional | optional | optional |
| `finalize.py` `finalize()`, `render()`, `answer_entry()`, `short_cite()` | none | page links, source table, answers.json entry, `state.output`, result dict | no answer → `fallback_answer` from the sources | yes | yes | yes |
| `_common.py` | — | `within()` (budget with per-step caps `CAPS`), `traced()` | | | | |

Per-step caps (seconds, the workflow budget can only shorten them): guard 10, plan 15, retrieve 30,
answer 45, verify 15, repair 30, finalize 10.

#### Verification (`agentic/verify/citations.py`, extended, no second verifier)

New deterministic functions next to the existing `check` / `link` / `table`:

| Function | Flags | Notes |
|---|---|---|
| `tag_issues` | `unknown_tag` (tag not in the pool, e.g. rag's dangling `[S1-R]`), `no_citation` (non-refused answer citing nothing) | uses the existing `check()` |
| `quote_issues` | `quote_mismatch`: a «quote» (≥ 12 chars) in a cited sentence that is not verbatim in any wording of the cited sources | wordings = published, amended, replacement (`pool.source_texts`); a quote found in the user's document (`material`) is accepted; whitespace and Arabic diacritics folded |
| `repealed_issues` | `repealed_as_current`: a repealed `Sx` cited without `Sx-R` and without saying it is repealed | uses `pool.applicable()` |
| `sentences` / `cited_sentences` | — | split at line breaks and `. ! ? ؟ ؛` + letter (`Art. 5`, `n° 22-298` stay whole); tags written after the full stop are kept with their sentence |

`verifier.verify()` adds the semantic verdicts (`supported` / `partial` / `unsupported`) and turns
`unsupported` into an `unsupported_claim` issue. `VerifyReport.ok` is the repair signal.

#### `finalize.py` and `Pipeline`

`answer_entry` and `short_cite` moved from `Pipeline` to `agentic/shared/finalize.py` (identical logic).
`Pipeline.answer_entry` / `Pipeline.short_cite` keep their signatures and call them, so `run.py` output is
unchanged (tested: same entry from both). `finalize()` reads SQLite in the runtime thread and does not load the
retriever when there are no sources (a refusal before retrieval stays instant).

#### Prompts (`agentic/prompts.py`, extended)

`GUARD_PROMPT`, `VERIFY_PROMPT`, `REPAIR_PROMPT` and their user-message builders `guard_prompt`,
`verify_prompt`, `repair_prompt`, next to the existing `COMMON_RULES` and `PLAN_PROMPT`. Feature prompts stay in
`ask/`, `check/`, `draft/prompts.py`.

#### Composition example (what a feature writes in Phase 5)

```python
st.budget, st.trace = Budget.interactive(), Trace(st.steps)
d = await guard(st.request, budget=st.budget, trace=st.trace)
if not d.allowed: return await finalize(st, rt, Written(answer=d.reason, refused=True))
st.pool = rt.new_pool(d.language)
await research([st.request], st.pool, rt, per_query=4, max_new=4, budget=st.budget, trace=st.trace)
w = await write("answer", SYSTEM_ASK, prompt, budget=st.budget, trace=st.trace)
st.verification = await verify(w.answer, st.pool, refused=w.refused, budget=st.budget, trace=st.trace)
fixed = await repair(SYSTEM_ASK, prompt, w, st.verification, st.pool, budget=st.budget, trace=st.trace)
return await finalize(st, rt, fixed.written)
```

### Phase 4: backend tools (`agentic/tools/`)

Deterministic operations are run by code, never "done" by the model. Minimal: three tools, the ones Draft and
Check need.

| File / Component | Kind | Purpose | Ask | Draft | Check |
|---|---|---|---|---|---|
| `tools/registry.py` | shared | the explicit dict of approved tools; `register`, `get`, `names`, `catalog(allowed)` (text listing for a prompt) | — | — | — |
| `tools/executor.py` | shared | `execute(call, ctx, allowed=, budget=, trace=)` / `execute_sync`: validate, then run in a worker thread; always returns a `ToolResult`; `output_path` / `readable_path` path guards | optional `save_report` | `create_docx` | `read_document`, optional `save_report` |
| `tools/schemas.py` | shared | `ToolSpec`, `ToolContext` (where tools may write/read, set by the workflow), argument models (`extra="forbid"`), `safe_filename`; re-exports `ToolCall`/`ToolResult` from `agentic/schemas.py` | | | |
| `tools/definitions/document_tools.py` | shared tool | `create_docx`: markdown → `.docx` in `outputs/documents/`; headings, bullets, bold, link labels; **right-to-left** paragraphs for Arabic (`w:bidi`, `w:rtl`) | — | final document | — |
| `tools/definitions/file_tools.py` | shared tool | `save_report` (`.md` / valid `.json` in `outputs/reports/`); `read_document` (PDF/DOCX/TXT through the **existing** `check/documents.py` reader, only inside `ctx.read_roots`) | report export | — | reading the uploaded document |

Execution checks, in order; any failure returns `ToolResult(ok=False, error=…)` and **nothing runs**:

1. the request validates as a `ToolCall`;
2. the tool is registered, and is in the workflow's `allowed` list when one is given;
3. the arguments validate against the tool's model (unknown arguments are rejected).

Then:
- the tool runs in a worker thread, capped at 30 s and by the workflow budget;
- its output must be a JSON-serialisable dict;
- exceptions come back as `"Type: message"` with no traceback.

Safety:
- no `eval`, no dynamic import, no shell;
- file names are reduced to a bare name;
- every write stays inside `ctx.out_dir`, with a timestamped name, so nothing is ever overwritten;
- reads only inside `ctx.read_roots`, and none at all when no root is given;
- the trace records the tool name and the output file name, never the content.

Tool choice by the model reuses the gateway's structured output. With `acall(step, prompt + registry.catalog(allowed), …, ToolCall)`, the executor still validates the choice. Most workflows call tools directly from code: for example, Draft always ends with `create_docx`.

Not provided: PDF export (Arabic right-to-left layout is not reliable with the available libraries); no new
dependency was added (`python-docx`, `pymupdf` were already required).

### Phase 5: feature workflows and integration

| File / Component | Kind | Purpose | Ask | Draft | Check |
|---|---|---|---|---|---|
| `agentic/graph.py` (rewritten) | shared | coordinator: `new_state` (state, trace, budget), routing by task kind, `run_workflow(task, base_dir, rt=, use_llm=, budget=, **options)` → result dict, `run_task` → `TaskOutput` (original API kept), error entry on exception | routes `question` | routes `brief` | routes `document` |
| `agentic/pipeline.py` (rewritten) | shared, public | same public methods and result keys as before (`ask`, `check_document`, `draft_brief`, `solve`, `short_cite`, `answer_entry`, `save`; `context`, `searcher`, `cfg`); now delegates to `graph`; loads the retriever once and shares it with the runtime (`set_runtime`); `Pipeline(runtime=…)` for tests | `ask()` | `draft_brief()` | `check_document()` |
| `agentic/ask/agent.py` (new) | Ask (Ahlem) | Ask composition | ✔ | | |
| `agentic/ask/schemas.py` (new, empty) | Ask | place for Ask-only models | ✔ | | |
| `agentic/check/agent.py` (new) | Check (Member 3) | Check composition; `read_material`, `validate_findings`, `render_report` | | | ✔ |
| `agentic/check/clauses.py` (new) | Check | `split_clauses`: clauses by code (article/clause markers, else paragraphs; max 15) | | | ✔ |
| `agentic/check/schemas.py` (new) | Check | `Clause`, `CheckReport(summary, findings: list[Finding], recommendations)` | | | ✔ |
| `agentic/check/prompts.py` (extended) | Check | adds `SYSTEM_CHECK_JSON` + `check_prompt` (clause by clause, JSON) | | | ✔ |
| `agentic/draft/agent.py` (new) | Draft (Member 2) | Draft composition; `make_docx` | | ✔ | |
| `agentic/draft/schemas.py` (new) | Draft | `DraftOutline(title, sections: list[DraftSection])` | | ✔ | |
| `agentic/draft/prompts.py` (extended) | Draft | adds `OUTLINE_PROMPT`, `outline_prompt`, `outline_block` | | ✔ | |
| `agentic/{ask,check,draft}/__init__.py` (modified) | feature | expose `agent`; the original `run(...) -> TaskOutput` entry points now go through `graph.run_task` | ✔ | ✔ | ✔ |
| `agentic/shared/finalize.py` (extended) | shared | `refuse(state, rt, decision)`: localised refusal from the guard | ✔ | ✔ | ✔ |
| `agentic/prompts.py` (extended) | shared | `REFUSAL_TEXT` (out of scope / unlawful / unclear, ar + fr) | ✔ | ✔ | ✔ |
| `agentic/runtime.py` (modified) | shared | `run_sync` now runs the workflow in its own thread when the caller already has an event loop (Jupyter, an async server), instead of refusing | ✔ | ✔ | ✔ |
| `agentic/verify/citations.py` (modified) | shared | public `normalize_text` | | | ✔ |
| `tests/fixtures/legal_sources.py` (extended) | test | `RetrievingBuilder` (fake retrieval by query) | | | |
| `tests/test_features.py` (new) | test | end-to-end, offline | | | |

#### Composition choices per feature (baseline; the owners change them in their own `agent.py`)

| | Ask | Check | Draft |
|---|---|---|---|
| guard | refuses `out_of_scope` / `unlawful` only; `unclear` continues | same, on instruction + document start | same, on instruction + brief |
| planning | none (the question is the query) | `make_plan` (≤ 5 queries) | `make_plan` + `outline` (fast, if ≥ 30 s left) |
| research | `n_sources` (4) | `per_query` 3, `task_sources` 6 | same as Check |
| generation | `write("answer")` free text | `write_structured("analyze", CheckReport)`: one call, one finding per clause | `write("draft")` following the outline |
| checks | `verify` (semantic if ≥ 8 s left) | `validate_findings` (code) + `verify` with the document as allowed quote source | `verify` (brief allowed as quote source) |
| repair | once, if needed and ≥ 20 s left | none (structured findings are corrected by code) | once, if needed and ≥ 20 s left |
| output | answer + sources table | report: summary, findings with assessment, recommendations, disclaimer | draft + sources table + `.docx` (tool) |
| no model (`use_llm=False`) | closest sources, quoted | same | same, no file |

Check rules enforced by code: `non_compliant`/`missing` without a valid tag → `to_verify`; unknown tags dropped;
a `clause_text` that is not verbatim in the document is replaced by the clause itself; the original file is only
read (through the `read_document` tool, restricted to the task's folder) and never modified.

#### Public contracts preserved

- answers.json entry `{"id", "answer", "refused", "citations": [{"text", "article"}], "passages"}`: unchanged
  (built by the same `answer_entry`).
- `Pipeline` result keys used by `run.py` (`final_markdown`, `reasoning`, `saved_to`, `entry`, `steps`, `timing`,
  `refused`, `citations`, `check`, `prompt`) are still present. New keys: `feature`, `verification`, `errors`,
  `artifacts` (clauses, findings, outline, files), `budget`, `trace`. `prompt` is in the saved result file only,
  never in `steps`.
- `run.py` is unchanged: batch still runs tasks one after the other with its 42-minute guard; each task now also
  has the 55-s workflow budget (`AGENT_TIME_BUDGET`).
- `ask.run`, `check.run`, `draft.run`, `graph.run_task` keep their signatures.

## Not changed in Phases 1–5

`rag/`, `gateway/llm.py`, `run.py`, `api/`, `web/`, `collection/`.

### Phase 6: setup, documentation, integration tests

| File | Purpose |
|---|---|
| `AGENTIC_SETUP.md` (new) | Python version, venv, dependencies, `.env`, offline tests, running the app, how feature code consumes RAG, who edits which files |
| `AGENTIC_ARCHITECTURE.md` (this file) | the implemented architecture |
| `requirements-dev.txt` (new) | `pytest` (tests only; no runtime dependency was added by this work) |
| `.env.example` (modified) | `MODEL_FAST` explained with the step policy; `AGENT_TIME_BUDGET`, `JO_DEVICE` added; no secrets |
| `.gitignore` (modified) | adds `*.json.part`, `*.tmp`, `.ipynb_checkpoints/` (`.env`, `.venv/`, `__pycache__/`, `.pytest_cache/`, `outputs/`, `data/`, `.llm_cache/` were already ignored) |
| `README.md` (modified) | Setup section pointing to RUN.md / AGENTIC_SETUP.md / this file; ownership table; `MODEL_FAST`, `AGENT_TIME_BUDGET` |
| `RUN.md` (modified, section 7 only) | the offline tests now cover the agentic layer |
| `tests/test_integration.py` (new) | `run.py` on `eval/samples.json` end to end (fake retriever, mock model); layering (gateway ← rag ← agentic, features independent); importing the agentic layer loads no torch / chromadb |

### Fix from the real-index run (Phase 6)

One Ask on the real index, CPU-only laptop, `MODEL=mock`: the search took longer than the 30-s step cap, so
it was cut. The answer was then refused with an **empty** text, and `finalize` waited about 16 minutes for the rag
lock still held by the abandoned search. Changes:

- `shared/researcher.py`: retrieval is **never** timed out, because a thread cannot be stopped. The budget only
  decides whether to *start* further queries; the first query always runs.
- `shared/_common.py`: `CAPS` only for short optional model steps (guard, plan, outline, verify). Generation
  steps are limited by the workflow budget alone.
- `shared/finalize.py`: without sources it never touches the rag lock, and the answer is a clear localised
  "no source found" text (`REFUSAL_TEXT["no_sources"]`).
- `budget.py` / `pipeline.py`: batch tasks (`Pipeline.solve`, i.e. `run.py tasks.json answers.json`) get
  `Budget.batch_task()` (150 s, `AGENT_TASK_BUDGET`); interactive requests keep 55 s.

Consequence: on a slow CPU the time limit can be exceeded by the duration of one search. Real runs need the HPC
or a GPU.

## Tests

```powershell
$env:MODEL = "mock"
python -m pytest tests -q
```

Offline: no GPU, API key, index or network. The fixtures are fictional; these tests check plumbing and rules,
not legal quality. Per-file coverage: AGENTIC_SETUP.md section 4.

## Still to verify with the real index and a real model

- answer / finding / draft **quality**, and the guard, verify and repair prompts with the hosted model;
- time per request on the HPC or a GPU against the 55-s budget; the batch against the 45-min limit;
- how the `.docx` looks when opened in Word (content and right-to-left markers are tested).
