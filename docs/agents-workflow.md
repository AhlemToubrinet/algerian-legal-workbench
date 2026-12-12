# How the agents work

Sanad answers three kinds of requests about Algerian law, always grounded in the Journal officiel (JORADP,
2020-01-01 to 2026-11-30):

| Feature | In the interface | Input | Output |
|---|---|---|---|
| **Ask** | Demander | a question | a short answer in IRAC form, each claim tied to an article, or a refusal |
| **Check** | Vérifier | a document (PDF, Word, text) + an optional instruction | findings clause by clause, each with its article and a fix, plus one corrected version (.docx) |
| **Draft** | Rédiger | a short brief | a new document where every legal obligation points to its source (.docx) |

The rule behind all three: **no source, no answer.** A legal claim that no retrieved article supports is
removed, marked "to verify", or the whole answer is refused.

---

## 1. The layers

```mermaid
flowchart LR
    UI["web/ (interface)"] -->|HTTP| API["api/main.py"]
    CLI["run.py (batch, ask, check)"] --> P
    API --> P["agentic.Pipeline"]
    P --> G["agentic/graph.py<br/>router"]
    G -->|question| ASK["agentic/ask"]
    G -->|document| CHK["agentic/check"]
    G -->|brief| DRF["agentic/draft"]
    ASK & CHK & DRF --> SH["agentic/shared<br/>guard · plan · research · write · verify · repair · finalize"]
    SH --> RAG["rag/<br/>Chroma + SQLite + reranker"]
    SH --> GW["gateway/<br/>the only access to the models"]
```

| Layer | Role | Why it is separate |
|---|---|---|
| `gateway/` | the **only** place that calls a model (`acall(step, system, user, schema)`), plus embeddings, cache, mock mode | one place to change the model, cache answers, count calls; the agents never talk to a provider directly |
| `rag/` | retrieval: Chroma (`jo_ar`, `jo_fr`, bge-m3) + SQLite (`jo.sqlite`) + bge-reranker-v2-m3; `ContextBuilder` makes each article legally complete | retrieval stays plain, synchronous and testable; it knows nothing about agents |
| `agentic/shared/` | the building blocks every feature reuses | one tested implementation of guard, verify, finalize… instead of three copies |
| `agentic/ask`, `check`, `draft` | each feature composes the blocks its own way | a feature can change its flow without touching the others; a test forbids features from importing each other |
| `api/`, `web/` | the interface and its API (`docs/api-contract.md`) | the screens never know whether the data is live or mock |

Each task gets one shared **state** (request, language, sources, findings…), one **trace** (every step, its
duration, its model calls) and one **budget** (time left). Everything is saved in `outputs/<time>.json`.

---

## 2. The shared building blocks

| Block | Model | What it does | Safety rule |
|---|---|---|---|
| **guard** | fast | is the request about Algerian law, lawful, clear? Detects the language | fails **open**: if the model is down, the request goes on (the grounding rules still refuse unsupported answers), so a task is never lost |
| **make_plan** | fast | turns a document or brief into the legal questions and search queries to look up | falls back to the instruction itself |
| **research** | none | runs the queries through the retriever and adds the results to the **SourcePool** | never cut by the budget (retrieval cannot be stopped once started) |
| **SourcePool** | none | gives each source a stable tag (`S1`, `S2`, `S2-R` for the replacement of a repealed article) that never changes during the task | a citation written early stays valid after a later search |
| **write / write_structured** | strong | one generation call; the structured version validates the answer against a schema (pydantic) | never raises: returns nothing, and the feature falls back |
| **verify** | code + fast | 1) deterministic: unknown tags, quotes not verbatim, a repealed article cited as the law in force; 2) semantic: each cited sentence judged *supported / partial / unsupported* against the articles it cites | the deterministic part is never skipped |
| **repair** | strong | one controlled rewrite of what verify flagged | kept only if it validates better; never more than one round |
| **finalize** | none | builds the links to the gazette PDF page, the source table and the answer entry, from the database | links are built by code, so a citation link cannot be invented |

**What `rag/` adds to every retrieved article** (`rag/context.py`): is it still the law? its amendments with
the new wording, the version in force, and if it was repealed, the article that replaced it (up to 2 hops);
plus its legal basis (visas), annexes, signers, page link, and its French/Arabic twin.

---

## 3. Ask (Demander), step by step

File: `agentic/ask/agent.py`.

```mermaid
flowchart TD
    Q[question] --> GU{guard}
    GU -->|out of scope / unlawful| R1[refusal]
    GU --> PL[1. plan: issues + queries] & S1[2. search the question itself]
    PL --> S2[2. search the plan's queries]
    S1 & S2 --> GR{3. grade the sources}
    GR -->|incorrect| CO[4. correct: new queries, search, grade again]
    CO -->|still incorrect| R2["refusal: pas de source, pas de réponse"]
    GR -->|correct / ambiguous| EX[5. expand + order]
    CO --> EX
    EX --> AN[6. answer: IRAC JSON, each claim with its tags]
    AN --> VE[7. verify each claim]
    VE --> VA[8. validate by code]
    VA -->|flagged claims| RE[9. repair once]
    VA --> FI[finalize]
    RE --> FI
```

| # | Step | Model | Detail |
|---|---|---|---|
| — | guard | fast | stops out-of-scope and unlawful requests |
| 1 | plan | fast | legal issues, search queries, explicit references (law numbers…) |
| 2 | search | code | the question itself, then the plan's queries (run at the same time as the plan) |
| 3 | grade | fast, one batch | are the sources *correct*, *ambiguous* or *incorrect* for this question? what is missing? |
| 4 | correct | fast, once | only if *incorrect*: new queries, search, grade again. Still incorrect → **refusal** |
| 5 | expand + order | code | amendments, replacements, twins (from `rag/`); best evidence first and last in the prompt |
| 6 | answer | strong | **IRAC** JSON: issue, rules, application, conclusion; each claim lists the tags it relies on |
| 7 | verify | fast | supported / partial / unsupported, claim by claim |
| 8 | validate | code | tags exist, quotes are verbatim, no repealed article cited as the law in force |
| 9 | repair | strong, once | rewrite or drop each flagged claim; a rewrite is kept only if it validates. Every claim dropped → **refusal** |
| — | finalize | code | markdown, links, source table; `view.py` builds what the interface shows |

**Limits enforced by code:** at most 8 model calls per question (`ASK_MAX_CALLS`), a 55 s interactive budget,
one correction round and one repair round, never more. The search stays in the question's language, so every
cited source can be quoted in that language.

---

## 4. Check (Vérifier), step by step

File: `agentic/check/agent.py` (+ `revise.py`, `view.py`).

```mermaid
flowchart TD
    D[document + instruction] --> RD[read_document tool]
    RD --> GU{guard}
    GU -->|refused| R[refusal]
    GU --> SP[split into clauses, by code]
    SP --> PL[plan legal questions]
    PL --> RS[research]
    RS --> AN["analyze: one finding per clause<br/>compliant / non_compliant / missing / to_verify"]
    AN --> VF[validate findings, by code]
    VF --> CB[combine every correction into one document, by code]
    CB --> RV["revise: the model restructures it once"]
    RV --> VR{validate the revision}
    VR -->|rejected| FB[keep the code-combined version]
    VR -->|accepted| OK[refined version]
    FB & OK --> RP[render the report + the corrected version]
    RP --> VE[verify] --> FI[finalize] --> DX[create_docx: corrected-*.docx]
```

| # | Step | Model | Detail |
|---|---|---|---|
| 1 | read | tool | `read_document` reads PDF / DOCX / TXT, only inside the task's folder |
| 2 | guard | fast | in scope? which language? |
| 3 | split clauses | code | cut at «Article 3», «المادة 5», «1.», «- »…; the text before the first marker is the preamble |
| 4 | plan | fast | the legal questions the document raises, as search queries |
| 5 | research | code | retrieval into the SourcePool |
| 6 | analyze | strong, structured | for each clause: the requirement of the law, a label (*compliant*, *non_compliant*, *missing*, *to_verify*), an explanation, a suggested fix, the source tags |
| 7 | validate findings | code | unknown tags dropped; *non_compliant* / *missing* **without a valid source becomes *to_verify***; a quoted clause that is not the document's own words is replaced by the real clause |
| 8 | combine | code | the original clauses in order, each followed by its correction, plus a "clauses to add" section for what is missing |
| 9 | revise | strong, once | the model turns that into one clean document: corrections applied, missing clauses inserted at their place, other clauses kept word for word, unknown facts as `[placeholders]` |
| 10 | validate revision | code | rejected if empty, if an uncorrected article was changed, or if it cites none of the corrections' sources; then the code-combined version is used instead |
| 11 | render + verify | code + fast | the report (summary, findings, recommendations, corrected version), then the shared verify |
| 12 | finalize + .docx | code | links and table; the corrected version saved as a **new** `.docx` in `outputs/documents/` |

The original document is **never modified**: the corrected version is a new text and a new file. Check has no
workflow deadline, because retrieval for a whole document can take longer than the interactive 55 s.

In the interface (`agentic/check/view.py`), each clause is coloured by its worst finding, every finding opens
the exact article of the gazette, and the corrected version can be downloaded as Word or PDF.

---

## 5. Draft (Rédiger), step by step

Files: `agentic/draft/tool_route.py` (the route in use), `plan_tools.py`, `clauses.json`, `render.py`;
`agent.py` is the prose fallback.

```mermaid
flowchart TD
    B[brief] --> GU{guard}
    GU --> CL{classify the document type}
    CL -->|no template fits| PR["prose fallback (agent.py):<br/>plan, research, write, verify, repair once"]
    CL --> RS[make_plan + research<br/>templates' grounding queries first]
    RS --> PL["draft.plan: ONE model call<br/>returns a document plan"]
    PL --> EX[execute the plan with plan_tools, no model]
    EX --> VP[validate the plan]
    VP --> RE[render, by code]
    RE --> VE[verify]
    VE --> MK["mark unsupported clauses «À VÉRIFIER»"]
    MK --> FI[finalize] --> DX[.docx]
    PR --> FI
```

| # | Step | Model | Detail |
|---|---|---|---|
| 1 | guard + classify | fast | in scope? which kind of document (a land request, a contract…)? No template fits → prose route |
| 2 | make_plan + research | fast + code | the templates' own grounding queries run first, so their legal clauses find their sources |
| 3 | draft.plan | strong, **once** | the model only *plans*: which sections, which template clauses (from the 42 in `clauses.json`), which parameters, which facts are missing |
| 4 | execute | code | `create_document`, `add_section`, `add_clause`, `flag_missing`: plain Python, no model |
| 5 | validate | code | a clause that states a legal rule **needs a valid source tag**, else it is rejected; a missing fact is flagged with a reason, never guessed |
| 6 | render | code | the text comes from the templates, filled with the parameters |
| 7 | verify | fast | unsupported clauses are marked «À VÉRIFIER» by code (no model rewrite) |
| 8 | finalize + .docx | code | links, table, Word file |

**Limits enforced by code** (`tool_config.py`): at most 12 sections, a cap on clauses per section and per
document, on free-text obligations and on missing fields (too many → prose fallback), on model calls and on
tool calls (stops a runaway plan).

---

## 6. Why this workflow: the good points

### Trust: every answer can be checked
- **No source, no answer.** Ask refuses when the sources are wrong after one correction; Check turns an
  unsourced violation into "to verify"; Draft rejects a legal clause without a source.
- **Citations cannot be invented.** The model only writes tags like `S3`; the links to the gazette page, the
  article names and the source table are produced by code from the database.
- **The law in force, not an old version.** `rag/` follows amendments and repeals; citing a repealed article
  as the law is caught by validation, and its replacement (`S2-R`) is offered.
- **Quotes are checked word for word**, against the sources and against the user's own document.
- **Two checks, not one:** deterministic rules (always on) plus a semantic check claim by claim.

### Robustness: a task is never lost
- Every model step has a fallback: guard fails open, a failed answer falls back to the closest sources quoted,
  a rejected revision falls back to the code-combined corrections, a failed Draft plan falls back to prose.
- The router guarantees an entry for every task, even when a feature crashes.
- Loops are bounded: one correction, one repair, one revision. No agent can loop forever or burn the budget.

### Speed and cost under control
- **Budgets in code, not in prompts:** time (55 s interactive, 150 s per batch task, 42 min for the whole
  batch), number of model calls (8 for Ask), tool calls and plan sizes for Draft.
- **The right model for each step:** a fast model for guard, plan, grade and verify; the strong model only for
  answer, analyze, revise and repair (`gateway/config.py`, `STEP_TIER`).
- Optional steps start only if they fit in the time left; plan and first search run at the same time.
- Answers are cached by the gateway; the local models run on the GPU when it works, else on the CPU.

### Code where code is better, the model where it is needed
- Splitting clauses, combining corrections, filling templates, building links, validating: **code**,
  so it is exact, fast, free and testable.
- Understanding a question, judging a clause against the law, restructuring a document: **the model**, with
  structured outputs (pydantic schemas) instead of free text.

### Safe with the user's files
- The user's document is only read (inside its own folder), never modified; outputs are new files.
- Files are written by backend tools (`create_docx`), not by the model.
- Uploads are limited in type and size; downloads come only from `outputs/documents/`.

### Easy to build as a team, easy to evolve
- One shared toolbox, three features that compose it their own way and never import each other.
- Every step is traced (`outputs/*.json`: steps, durations, model calls, errors), so a bad answer can be
  explained step by step.
- A mock model and fictional sources let the 260+ tests run offline in seconds.
- Bilingual by design: Arabic and French collections, twins linked, answers in the request's language.

---

## 7. Where to look

| You want to… | Open |
|---|---|
| change a step of a feature | `agentic/<feature>/agent.py` |
| change a prompt | `agentic/<feature>/prompts.py`, `agentic/prompts.py` |
| change which model a step uses | `gateway/config.py` (`STEP_TIER`), `config/models.yaml` |
| change a budget | `.env` (`AGENT_TIME_BUDGET`, `AGENT_TASK_BUDGET`, `ASK_MAX_CALLS`), `agentic/draft/tool_config.py` |
| see what happened in a run | `outputs/<time>.json` (`steps`, `artifacts`, `errors`) |
| change what the interface receives | `agentic/ask/view.py`, `agentic/check/view.py`, `docs/api-contract.md` |
| run it | `RUN.md` |
