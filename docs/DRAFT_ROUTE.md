# Draft tool route: how it works

This document explains the **Draft tool route** (`agentic/draft/tool_route.py` and its helpers). It covers what
the route does, why it is built this way, how it uses the shared agents and the RAG system, and where its limits
are.

> Status: the route is complete and tested offline, but **not yet wired into `agentic/graph.py`**. Today
> `graph._feature("draft")` still points to `draft.agent` (the prose route). Switching it to `draft.tool_route`
> is a one-line change that waits for the graph owner's approval. Until then, the route runs from the tests and
> from `tests/manual_draft.py`.

---

## 1. What problem it solves

The challenge's **Draft** task gives a client *brief* and an *instruction* (for example: "a PME wants a plot of
economic land in Blida; draft the request"). It expects a document grounded in the Journal Officiel (2020-2026),
where every legal statement cites its text and article and is one click from the gazette page.

The existing **prose route** (`agentic/draft/agent.py`) asks a strong model to write the whole document in one go
and then verifies and repairs it. That works, but:

- the model writes legal sentences freely, so it can paraphrase a rule loosely or attach a citation to a sentence
  the source does not support;
- facts the brief does not give (an amount, a delay) can be invented;
- the structure of the document changes from run to run.

The **tool route** changes who does what:

| Who | Does what |
|---|---|
| **The model** (one call) | Decides the *plan*: which sections, which clause templates, which parameter values the brief really states, and which sources support each legal clause |
| **The code** | Builds the plan with typed tools, enforces every limit, fills fixed clause templates, writes the "Fondement juridique" list from the database, marks what is missing or unconfirmed |
| **The shared agents** | Guard, search planning, research, verification and final formatting, exactly as the other features use them |

The model **never writes clause text**. Every legal sentence in the output comes from a reviewed template in
`clauses.json`, filled with values from the brief and tagged with sources the model chose from the pool.

---

## 2. Files

| File | Role |
|---|---|
| `agentic/draft/tool_route.py` | The orchestrator: `run(state, rt, *, use_llm=True) -> dict`, plus the router, plan executor, validator and verdict matching |
| `agentic/draft/plan_tools.py` | The tools that build a `DocumentPlan`: plain Python, no model |
| `agentic/draft/render.py` | `DocumentPlan` → markdown, deterministic |
| `agentic/draft/clauses.json` | The clause library (templates in French and Arabic) |
| `agentic/draft/schemas_tool.py` | `DocumentPlan` dataclasses and the `PlanOut` model the planner returns |
| `agentic/draft/prompts_tool.py` | The `DRAFT_PLAN` system prompt and the user message builder |
| `agentic/draft/tool_config.py` | Limits, routing tables, keywords, placeholder marks |
| `agentic/shared/critic.py` | Stub for a teammate's consistency critic; raises `NotImplementedError` for now |

Files **not** modified: `agent.py`, `prompts.py`, `schemas.py` (the prose route), `graph.py`, everything in
`rag/`, `gateway/` and the other features' `agentic/shared/*` modules.

---

## 3. The pipeline at a glance

```mermaid
flowchart TD
    A[brief + instruction] --> G{shared.guard}
    G -- out_of_scope / unlawful --> R[draft_route = refused<br/>shared.refuse]
    G -- allowed --> L[language: guard or detect_lang]
    L --> C{classify_doc_type<br/>keywords, no model}
    C -- memo / avis / contrat_travail / unknown<br/>or use_llm=False --> F[draft_route = prose_fallback<br/>agent.run, unchanged]
    C -- demande_foncier --> T[draft_route = tool]
    T --> P[shared.make_plan<br/>search queries]
    P --> Q[research_queries:<br/>templates' grounding queries first]
    Q --> S[shared.research<br/>RAG -> SourcePool S1..Sn]
    S -- no source --> FN0[shared.finalize, empty answer]
    S --> W[write_structured 'draft.plan'<br/>ONE model call -> PlanOut]
    W -- empty / None --> F2[prose_fallback:<br/>plan builder returned no plan]
    W --> X[execute_plan: plan_tools<br/>no model]
    X -- PlanTooLarge / GroundingError /<br/>TemplateNotFound / IncompletePlan --> F3[prose_fallback with reason]
    X --> V{validate_plan}
    V -- problems --> F4[prose_fallback: invalid plan]
    V --> RD[render: markdown]
    RD --> VF[shared.verify]
    VF --> M[unsupported clauses -> mark À VÉRIFIER<br/>re-render, no LLM repair]
    M --> CR[critic stub -> skipped]
    CR --> FN[shared.finalize<br/>tags -> links, citations, passages]
    FN --> D[agent.make_docx -> .docx]
```

---

## 4. Step by step

### 4.1 Guard (shared agent)

```python
d = await guard(instruction, material=brief, budget=b, trace=t)
```

`agentic.shared.guard` is the same screen Ask and Check use: one fast-model call that says whether the request is
about Algerian law and lawful. If it returns `out_of_scope` or `unlawful`, the route records
`draft_route = refused` and returns `shared.refuse(...)`, the standard refusal answer. The guard also gives the
language. When it is missing, `rag.retriever.detect_lang` decides between `ar` and `fr`.

Only the guard refuses. A document type the tool route cannot build is **never refused**; it goes to the prose
route.

### 4.2 Routing: `classify_doc_type` (code, no model)

The instruction and brief are normalised: lower case, French accents removed, Arabic diacritics and tatweel
removed (hamza letters are kept). Then they are matched against keyword lists in `tool_config.py`, in this order:

1. **Analytical documents**, from the instruction only: `memo`, `avis` (for example "note juridique", "مذكرة").
2. **Contracts**, from instruction and brief: `contrat_travail` (for example "contrat de travail", " cdi",
   "عقد عمل").
3. **Economic-land request**: a land word (`terrain`, `foncier`, `العقار الاقتصادي`, `قطعة أرض`…) **and** a request
   word (`demande`, `octroi`, `طلب`…) → `demande_foncier`.
4. Otherwise `unknown`.

`route_reason(doc_type)` then decides:

| doc_type | Route | Reason recorded in the trace |
|---|---|---|
| `demande_foncier` | **tool** | `doc_type=demande_foncier` |
| `contrat_travail` | prose_fallback | `doc_type=contrat_travail, no in-scope templates` |
| `memo`, `avis` | prose_fallback | `doc_type=memo, analytical document` |
| `unknown` | prose_fallback | `doc_type=unknown, no templates` |
| any, with `use_llm=False` | prose_fallback | `use_llm=False` |

The prose fallback calls Ahlem's `agent.run(state, rt, use_llm=...)` unchanged, so a fallback always produces an
answer in the same `TaskOutput` shape.

### 4.3 Search planning (shared agent)

```python
state.plan = await make_plan("brief", instruction, brief, state.lang, max_queries=cfg.max_queries, ...)
```

`shared.make_plan` turns the brief into up to `max_queries` (5) search queries with the fast model. When the model
is unavailable it uses `fallback_plan`, which builds the queries from the text itself.

### 4.4 Research: how the route uses the RAG system

The route does **not** search by itself. It builds a query list and hands it to `shared.research`, which is the
single entry point to RAG for every feature.

**Query list (`research_queries`).** Each template in `clauses.json` that states a legal rule carries
`grounding_queries`, queries known (from a read-only probe of the collection) to find the article that grounds
it. The route puts these first, deduplicated, then the planner's queries, capped at `MAX_RESEARCH_QUERIES = 7`.
For the French economic-land library that is 6 template queries plus 1 planner query. This makes the pool
predictable: the articles the templates need are searched on purpose, not by luck.

**What happens inside `shared.research`** (owned by the shared layer, unchanged):

1. For each query, `Runtime.retrieve(query, lang, n)` calls the RAG context builder (`rag/context.py`), which
   calls the searcher (`rag/retriever.py`). The searcher looks up the indexed Journal Officiel passages (ChromaDB
   vectors plus the SQLite database `data/jo.sqlite`; on the HPC about 56,300 French and 50,800 Arabic passages)
   and returns ranked **evidence** records. Each one holds a `part_id` (for example `fr-loi-23-17~a13`), the
   citation, the article quote, the gazette `page_url` and a calibrated score `prob`.
2. Up to `per_query` (3) new results per query are kept, and at most `max_new` overall. The tool route passes
   `MAX_POOL_SOURCES = 10` instead of the default 6, because the land templates need about ten distinct articles.
3. Each kept evidence is **completed** by the context builder:
   - `current_version` gives the article's legal state (`in_force`, `amended`, `repealed`), its amendment
     history with the new wordings, and, for a repealed article, its replacement;
   - `text_info` gives the text's metadata (authority, visas, signers, annexes).
4. The completed source is added to the **`SourcePool`** (`agentic/sources.py`) under a tag `S1`, `S2`… A
   repealed article that has a replacement also gets a `S2-R` tag for the replacement wording.

**The legal-version rule** lives in one place, `SourcePool.applicable(tag)`:

- in force: the current wording (the amended one if it was amended), cited under the same tag;
- repealed with a replacement: the replacement's wording, cited as `Sx-R`;
- repealed with no replacement: no applicable text (historical only).

The tool route relies on that rule in two places. `_cite_as` replaces any tag the planner picks with the tag of
the wording in force, so a repealed `S2` becomes `S2-R` automatically. And `render.basis_lines` builds the
"Fondement juridique" list from `applicable(...).citation`.

`pool.prompt_block()` formats every source (citation, state, current wording, history, page link) as the SOURCES
section of the planner's prompt.

If research finds nothing, the route returns `shared.finalize(state, rt, Written())`, the standard "no grounded
answer" result.

### 4.5 The plan builder: the only drafting model call

```python
out = await write_structured("draft.plan", DRAFT_PLAN, draft_plan_prompt(...), PlanOut, budget=b, trace=t)
```

`shared.write_structured` calls the gateway (`gateway.acall`) and validates the JSON against `PlanOut`. The step
name `draft.plan` is not in the gateway's fast-step table, so it gets the **strong** model.

The user message contains:

- the instruction and the brief (brief capped at 8,000 characters);
- the **clause library** for this doc type and language: template id, title, parameters, `requires_source`, and
  what the template is about. The template **text is not shown**, so the model has nothing to rewrite;
- the **SOURCES** block from the pool.

The `DRAFT_PLAN` prompt's rules:

1. Use only template ids from the library; never write clause text.
2. If no template fits, use `"obligation"` with a short text that only restates a cited source (rare, at most 10).
3. Give a parameter value **only if the brief states it**; otherwise `missing: true` with a reason. "There is no
   score for guessing."
4. Every template with `requires_source` cites at least one tag from SOURCES that supports it; use `Sx-R` for
   replacements; never cite a tag outside SOURCES; if nothing supports a clause, leave it out and add an
   assumption.
5. Every section has a clause; at most 12 sections and 15 clauses per section.
6. Assumptions are listed separately and are never legal rules.
7. Titles in the instruction's language.

Output (`PlanOut`):

```json
{"title": "...",
 "sections": [{"title": "...", "clauses": [
   {"template_id": "fe_bien_sollicite",
    "parameters": [{"name": "superficie", "value": "5 000 m²", "missing": false, "missing_reason": ""},
                   {"name": "zone", "value": null, "missing": true, "missing_reason": "non précisé dans le brief"}],
    "source_tags": ["S3"], "text": ""}]}],
 "assumptions": ["..."]}
```

Every `PlanOut` field has a default, so in `MODEL=mock` the call returns an empty plan. The route then falls back
to prose with the reason `plan builder returned no plan`; it never crashes.

### 4.6 Executing the plan: the tools (code, no model)

`execute_plan` walks the `PlanOut` and calls the tools in `plan_tools.py`:

| Tool | What it enforces |
|---|---|
| `create_document(doc_type, title, language)` | language is `ar` or `fr` |
| `add_section(plan, title, position)` | at most `MAX_SECTIONS_PER_DOC = 12` |
| `add_clause(plan, section_id, template_id, parameters, source_passage_ids, …)` | the template exists in this language **and** for this doc type (`TemplateNotFound`); a template that states a rule cites at least one **valid pool tag** (`GroundingError`); at most 15 clauses per section and 60 per document; template parameters the planner did not give are added as missing and recorded |
| `add_obligation(plan, section_id, text, source_passage_ids)` | always needs a valid tag; at most 10 free-text obligations |
| `flag_missing(plan, field, reason, …)` | each field once; more than `MAX_MISSING_FIELDS = 30` means the brief is unusable (`PlanTooLarge`) |
| `set_preamble`, `add_definition`, `cross_reference`, `add_signature_block` | secondary tools; a preamble states law, so it needs a tag |
| `finalize(plan)` | at least one section, no empty section, at least one clause citing a source (`IncompletePlan`); freezes the plan |

**Every** tool call counts towards `MAX_TOTAL_TOOL_CALLS_PER_DRAFT = 100`, which guards against a runaway
executor.

Before a clause is added, `execute_plan`:

- normalises the tags (`[S1]` → `S1`), keeps only those in `pool.valid_tags()`, and maps each one to its
  applicable tag (`_cite_as`);
- converts parameters with the invariant *a value, or missing with a reason*. Parameters the template does not
  have are dropped. `ClauseParameter` raises if the invariant is broken, so an invented-but-empty value cannot
  pass;
- if the template has a `todo` field (no in-scope grounding), appends a grounding gap
  `{"template_id", "grounding": "none_in_scope", "reason"}`.

Any `DraftPlanError` (`TemplateNotFound`, `GroundingError`, `PlanTooLarge`, `IncompletePlan`, or `LLMLimit`) stops
the tool route. A **second** `draft_route = prose_fallback` step is recorded with the exception as the reason, and
`agent.run` writes the answer.

### 4.7 Validation

`validate_plan(plan, pool)` re-checks the finished plan independently of the tools: no empty section, at least one
**grounded legal clause**, every tag in the pool, missing fields within the limit. Any problem → prose fallback
with `invalid plan: …`.

### 4.8 Rendering (code)

`render(plan, pool, lang)` produces the same layout `SYSTEM_DRAFT` asks of the prose route:

```
## Projet                                   ## المسودة
**<title>**
### <section>
<clause text from the template, parameters filled, [S1] [S3]>

## Fondement juridique                      ## السند القانوني المعتمد
1. Loi n° 23-17 …, Art. 14 [S2]
2. Décret exécutif n° 23-487 …, Art. 2 [S3]

## Points à compléter ou à vérifier         ## نقاط يجب استكمالها أو التحقق منها
- [À COMPLÉTER : superficie] — non précisé dans le brief
- Point à vérifier : le décret présidentiel n° 26-326 … (art. 46) …
- Pièces jointes : aucun article du Journal officiel 2020-2026 ne fonde cette clause ; à vérifier.
- Hypothèse : …

## Avertissement                            ## تنبيه
<fixed disclaimer>
```

Rules:

- `{param}` is replaced by the value, or `[À COMPLÉTER : param]` / `[يُستكمل: param]` when missing.
- `{cite}` is replaced by the clause's tags. Tags stay as `[Sx]` because `shared.finalize` turns them into links.
- "Fondement juridique" lists every cited tag in order of first use, with the citation **taken from the pool**.
  The model never writes a citation string.
- "Points à compléter ou à vérifier" collects missing fields, template notes (the `lt_destinataire` note on
  DP 26-326 art. 46), grounding gaps, unconfirmed clauses and assumptions.
- The text never uses «guillemets» of its own, because the verifier reads «…» as a verbatim quote.

### 4.9 Verification (shared agent), and marking instead of repairing

```python
state.verification = await verify(rendered, state.pool, material=brief, semantic=..., budget=b, trace=t)
```

`shared.verify` is the same verifier Ask and Check use:

1. **Deterministic checks** (always): unknown tags, no citation, «quotes» not verbatim in the source, a repealed
   article cited as law in force.
2. **Semantic check** (one fast-model call, when time and the LLM counter allow): each cited sentence is judged
   `supported`, `partial` or `unsupported` against the applicable wording of the sources it cites.

`unsupported_clauses(report, clause_texts(plan))` matches each `unsupported` sentence to the clause whose rendered
text contains it. Those clauses are re-rendered with **`[À VÉRIFIER]`** appended, and a line is added under
"Points à vérifier". There is **no LLM repair** in this route: the clause text is never rewritten, it is only
flagged for the reader.

### 4.10 Critic (stub)

```python
await critic.run(state, rt, budget=..., trace=...)   # agentic/shared/critic.py
```

The cross-section consistency critic belongs to a teammate. Until it exists it raises `NotImplementedError`, and
the route records `trace.skip("critic", reason="not implemented")`.

### 4.11 Finalize (shared agent) and the .docx

```python
result = await finalize(state, rt, Written(answer=rendered))
await agent.make_docx(state, rt, result["final_markdown"])
```

`shared.finalize` is the common last step. It checks the tags against the pool, turns each `[Sx]` into
`[Sx](gazette page link)` (one click to the page), appends the sources table, and fills the `answers.json` entry
`{answer, refused, citations, passages}` from the database, never from the model. `make_docx` (imported from the
prose route, unchanged) writes the `.docx` with the backend `create_docx` tool. It reads its title from
`artifacts["outline"]["title"]`, so the tool route stores the plan's title and section titles there.

Artifacts left on the result: `doc_type`, `draft_route`, `outline`, `rendered`, `document_plan` (the full plan as a
dict) and `files`.

---

## 5. How the shared agents are used: summary

| Shared component | Where | How the tool route uses it |
|---|---|---|
| `guard` | 4.1 | unchanged; the only source of refusals |
| `make_plan` | 4.3 | unchanged; its queries come after the templates' grounding queries |
| `research` + `SourcePool` | 4.4 | unchanged; called with the route's own query list and `max_new=10` |
| `write_structured` | 4.5 | one call, step `draft.plan`, schema `PlanOut` |
| `verify` | 4.9 | unchanged; its verdicts are mapped to clauses |
| `repair` | — | **not used**: unsupported clauses are marked, not rewritten |
| `critic` | 4.10 | stub; skipped while not implemented |
| `finalize` / `refuse` | 4.1, 4.11 | unchanged |
| `agent.run`, `agent.make_docx` | fallback, 4.11 | imported from the prose route, unchanged |

The route contains **no retrieval loop, no verification loop and no consistency checker** of its own (rule R4).

---

## 6. Budgets and limits

| Limit | Value | Enforced by | On overflow |
|---|---|---|---|
| `MAX_SECTIONS_PER_DOC` | 12 | `add_section` | `PlanTooLarge` → prose |
| `MAX_CLAUSES_PER_SECTION` | 15 | `add_clause` / `add_obligation` | `PlanTooLarge` → prose |
| `MAX_CLAUSES_PER_DOC` | 60 | same | `PlanTooLarge` → prose |
| `MAX_FREE_TEXT_OBLIGATIONS` | 10 | `add_obligation` | `PlanTooLarge` → prose |
| `MAX_MISSING_FIELDS` | 30 | `flag_missing`, `validate_plan` | `PlanTooLarge` → prose |
| `MAX_TOTAL_TOOL_CALLS_PER_DRAFT` | 100 | every tool | `PlanTooLarge` → prose |
| `MAX_TEMPLATE_ID_LENGTH` | 64 | `resolve_template` | `TemplateNotFound` → prose |
| `MAX_LLM_CALLS_PER_DRAFT` | 6 | `LLMCounter` | required call → `LLMLimit` → prose; optional (semantic verify) → skipped with a warning |
| `MAX_RESEARCH_QUERIES` | 7 | `research_queries` | extra queries dropped |
| `MAX_POOL_SOURCES` | 10 | `research(max_new=...)` | no more sources added |

A normal tool-route run makes **4 model calls**: guard, make_plan, draft.plan and the semantic verify. Time is
governed by the shared `Budget` (`batch_task()` 150 s, `interactive()` 55 s): every shared agent checks it, and the
semantic verify runs only if at least `VERIFY_MIN_S = 8` s remain. On the HPC's CPU one retrieval takes about
15 s, so 7 queries take about 105 s. That fits the batch budget but not the interactive one.

---

## 7. The trace: what a run records

Every decision is a trace step, in `result["steps"]`:

```text
guard            ok
draft_route      ok   route=tool  reason=doc_type=demande_foncier
plan             ok
research         ok   (one retrieval per query)
draft.plan       ok
draft_tools      ok   tool_calls=… sections=8 clauses=9 missing=… llm_calls=3
grounding        ok   template_id=lt_pieces_jointes grounding=none_in_scope
verify           ok
mark_unverified  ok   clauses=[…]               (only when verify found unsupported clauses)
critic           skipped  reason=not implemented
finalize         ok
create_docx      ok
```

A fallback after the decision adds a second step, for example:

```text
draft_route  route=tool            reason=doc_type=demande_foncier
draft_route  route=prose_fallback  reason=PlanTooLarge: more than 12 sections
```

---

## 8. The clause library

Each entry in `clauses.json`:

```json
{"template_id": "fe_mode_octroi", "lang": "fr", "doc_types": ["demande_foncier"],
 "title": "Mode d'octroi sollicité",
 "text": "La société sollicite l'octroi du terrain par voie de concession de gré à gré convertible en cession, conformément au cahier des charges type {cite}.",
 "parameters": [], "requires_source": true,
 "grounding_queries": ["concession de gré à gré convertible en cession foncier économique …"],
 "expected_refs": ["Loi n° 23-17, Art. 14", "Décret exécutif n° 23-487, Article 1er"]}
```

Optional fields: `note` (added to "Points à vérifier") and `todo` (marks a grounding gap).

**Economic-land request (`demande_foncier`, built by the tool route)**, each in French and Arabic:

| Template | Parameters | Expected grounding |
|---|---|---|
| `lt_entete` | raison_sociale, forme_juridique, adresse, registre_commerce, nif, contact | none needed |
| `lt_destinataire` | wilaya | Loi 23-17 art. 14, plus a note on DP 26-326 art. 46 |
| `lt_objet` | — | none needed |
| `fe_enregistrement` | reference_enregistrement | Loi 23-17 arts. 12–13 |
| `fe_projet` | objet_projet, montant_investissement, emplois_prevus | DE 23-487 art. 7 as amended by DE 26-154 art. 2 |
| `fe_bien_sollicite` | superficie, zone, wilaya | DE 23-487 art. 2 |
| `fe_mode_octroi` | — | Loi 23-17 art. 14; DE 23-487 art. 1 |
| `fe_redevance` | — | Loi 23-17 art. 16; DE 23-487 art. 10 |
| `fe_engagements` | delai_realisation | model specifications arts. 10 and 21; DE 23-487 art. 12 |
| `lt_pieces_jointes` | liste_pieces | **gap** (see below) |
| `lt_signature` | lieu, date, signataire, qualite | none needed |

`expected_refs` are documentation and test oracles. The route never inserts them into the output; only pool tags
reach the document.

**Employment contract (`contrat_travail`)**: `ct_parties`, `ct_duree_cdi`, `ct_duree_cdd`, `ct_essai`,
`ct_remuneration`, `ct_lieu_travail`, `ct_preavis`, `ct_resiliation`, `ct_confidentialite`, `ct_signatures`. They
are built and tested, but the doc type is **not** in `TOOL_DOC_TYPES`, so these briefs go to the prose route.

---

## 9. Grounding gaps

The route never fabricates a source. Where the collection has no in-scope article, the template has
`expected_refs: []` and a `todo`, and the trace records `grounding: none_in_scope`.

- **Employment contracts (CDI/CDD).** The labour-relations law (Loi 90-11) dates from 1990, outside the 2020-2026
  collection. The only in-scope articles found (DP 23-143 arts. 214, 218, 220, 228, 229) cover *public civil
  contractual staff* and must not be applied to a private employee. Result: `contrat_travail` →
  `prose_fallback`, reason `doc_type=contrat_travail, no in-scope templates`.
- **`lt_pieces_jointes`.** No in-scope article lists the documents required with an economic-land request. The
  clause renders the list as `[À COMPLÉTER : liste_pieces]`, and "Points à vérifier" says no article grounds it.

### 9.1 Registration on the investor platform: Loi 23-17, art. 12 (fixed 2026-12-12)

`fe_enregistrement` used to point at art. 13. Art. 13 covers how the Agency *processes* requests that are already
registered. The registration duty itself is in art. 12: the request must be registered on the investor's digital
platform. The Arabic text calls the platform «السبيل الأوحد للإيداع», the only channel for filing. Both language
entries now point at art. 12, each in its own wording:

| lang | `expected_refs` | `grounding_queries` |
|---|---|---|
| fr | `Loi n° 23-17, Art. 12` | `enregistrement demande plateforme numérique investisseur article 12` |
| ar | `قانون رقم 23-17، المادة 12` | `تسجيل الطلب المنصة الرقمية المستثمر المادة 12` |

Test: `tests/test_draft_tools.py::test_fe_enregistrement_cites_art_12`. FR art. 12 had never come back in the
earlier test runs. With the new query, the `use_llm=False` b01 run on the real corpus does retrieve it (as `S3`).

### 9.2 Amended sources are flagged, not hidden (fixed 2026-12-12)

`SourcePool.applicable()` gives an amended article its **own** tag (no `-R`; that suffix is only for repealed
articles) and the note `amended by X`. Until this fix, nothing about the amendment reached the document. Now
`render.py` adds a visible note in two places:

- after each clause that cites the article: `[S1 — article modifié par <X>, vérifier la version applicable]`
  (ar: `[S1 — مادة معدّلة بموجب <X>، يجب التحقق من الصيغة السارية]`);
- on the article's "Fondement juridique" line: `(modifié par <X> ; vérifier la version applicable)`.

The text of the amending act is not fetched. The reader is told to check which version applies. Test:
`tests/test_render.py::test_amended_source_is_flagged`.

---

## 10. Failure modes

| Situation | What happens |
|---|---|
| Out-of-scope or unlawful request | `draft_route=refused`, `shared.refuse` |
| Memo, legal opinion, untyped "document" | `prose_fallback` before research |
| Employment contract brief | `prose_fallback`, `doc_type=contrat_travail, no in-scope templates` |
| `use_llm=False` | `prose_fallback`, `use_llm=False` (the prose route quotes the closest sources, no file) |
| `MODEL=mock` or the planner fails | empty `PlanOut` → `prose_fallback`, `plan builder returned no plan` |
| No sources found | standard empty `finalize` |
| Planner invents a template id | `TemplateNotFound` → `prose_fallback` |
| Planner cites a tag outside the pool | tag dropped → `GroundingError` → `prose_fallback` |
| Planner cites a repealed article | silently re-cited as its `Sx-R` replacement |
| 50 sections / runaway plan | `PlanTooLarge` → `prose_fallback` |
| Any late failure above with < 90 s left and sources in the pool | `sources_only`: finalize on the pool, no prose restart |
| Brief missing a fact | `[À COMPLÉTER : field]` in the text, listed with its reason |
| Verify finds a clause unsupported | clause kept, `[À VÉRIFIER]` added, listed; no rewrite |
| Critic not implemented | `critic` step skipped |
| `.docx` creation fails | error recorded in `state.errors`; the answer is kept |

---

## 11. Known limitations

- **`verify(rendered_text, pool)` is sentence-level, not per-fact.** A clause with several facts gets one verdict
  for its sentence, and mapping a verdict to a clause is a text match. A partially wrong clause can pass as
  `partial`. This is a property of the shared verifier and is deliberately not fixed in this route.
- **A fallback after the route decision starts the prose route from scratch** (its own guard, plan and research),
  so a late fallback costs time. Avoiding it would mean changing `agent.py`. With less than 90 s left the route
  now answers `sources_only` instead (§11.1).
- **One bad clause sends the whole draft to prose.** A `GroundingError` or `TemplateNotFound` on any clause stops
  the tool route (strict by design).
- **Routing is keyword-based.** Unusual wording can classify as `unknown`. That is safe (prose fallback) but loses
  the tool route.
- **Only one doc type is built by the tool route** (`demande_foncier`). New types need templates *and* in-scope
  grounding.
- **Interactive budget.** On a CPU-only machine, 7 retrievals do not fit in 55 s.
- **Missing-field reasons are fixed text.** Every `[À COMPLÉTER : …]` is listed with
  `tool_config.MISSING_REASON[lang]`: `non mentionné dans le brief` / `غير مذكور في الملخص`. A reason the
  planner writes is used only inside the plan. The list is always in the document's language, never English.
- **The amended note repeats.** A clause that cites an amended article gets the note every time, so a draft resting
  on one amended article repeats it on several clauses. That is noisy but safe.

### 11.1 Fixed on 2026-12-12

- **`draft.plan` has its own 40-second cap; a long brief no longer fails.** Before the fix, the step had no
  explicit cap. It inherited the shared `plan` cap from `agentic/shared/_common.py` (`CAPS`, looked up by the last
  word of the step name): 15 s. A long brief (t1) timed out there and fell back to prose. `tool_route.py` now
  passes `cap=tool_config.DRAFT_PLAN_CAP_S` (40 s). The gateway and the step name are unchanged. Test:
  `test_draft_plan_has_its_own_cap`.
- **A late fallback without time left answers from the pool (`sources_only`).** If the tool route fails *after*
  research (no plan, `DraftPlanError`, invalid plan, any other error), there are sources, and less than
  `PROSE_FALLBACK_MIN_S` (90 s) remains, the route records `draft_route=sources_only` with the reason
  `<error>; <n>s left < 90s for the prose route`. It then finalizes on the existing pool, listing the closest
  articles, instead of restarting the prose route and running out of time. Test:
  `test_late_fallback_without_time_answers_from_the_pool`.
- **`objet_projet` is lowercased mid-sentence** ("porte sur usine de meubles"). Only this parameter, and only when
  it starts with a capital followed by a lowercase letter, so names and acronyms ("SPA", "Blida") are untouched.

### 11.2 Proposed, not applied: E1 (smaller research budget)

Research runs up to **7 queries** and keeps up to **10 sources** in the pool. Going to **5 queries / 8 sources**
would save about two CPU retrievals per run (helps the interactive budget) and shorten the planner prompt. It needs
the owner's approval because it changes how much the planner sees. Not applied.

---

## 11b. Known limitations of the prose fallback

These were seen in the 2026-12-12 test runs on drafts that went to the prose route (`agentic/draft/agent.py`, not
owned by this route). They are documented only; this route does not change that code.

| # | What happens | Would be fixed by |
|---|---|---|
| B2 | The 33-year concession term is cited to DE 23-487 art. 16. It is actually in Loi 23-17 art. 14. | checking each figure against the tagged passage before writing (claim-level verify) |
| B3 | "Article 9 bis [S3]" while S3 is art. 16: the article number in the text doesn't match the cited tag | writing article numbers from pool metadata, not from the model |
| D1 | A brief for an SPA is drafted as an SAS (a company form that doesn't exist in Algerian law) | copying the company form verbatim from the brief, or a closed list of Algerian forms |
| D2 | A private-sector CDI is built on public-sector statutes (DP 23-143, civil contractual staff) | excluding public-service texts for private-employer briefs (the tool route's contract templates leave them out; see §9) |
| D3 | An off-topic section on real-estate development (promotion immobilière) appears in a land-request draft | an outline restricted to sections the brief asks for |
| D4 | "API" is used for the agency instead of "AAPI" (Agence algérienne de promotion de l'investissement) | a fixed glossary of institution names in the prose prompt |

---

## 12. How it is tested

All offline. The model is a scripted fake or the gateway's mock mode, and retrieval uses the **fictional**
fixtures in `tests/fixtures/legal_sources.py`.

```bash
MODEL=mock pytest tests/test_draft_tools.py tests/test_render.py tests/test_draft_end_to_end.py -q
```

- `test_draft_tools.py`: library integrity (both languages, parameters match placeholders, gaps marked), every tool
  error, every limit, the router, the LLM counter.
- `test_render.py`: layout in both languages, placeholders, sources list from the pool, `Sx-R`, `[À VÉRIFIER]`,
  matching verdicts to clauses.
- `test_draft_end_to_end.py`: brief b01 through the full tool route (4 model calls, `.docx` written, critic skipped,
  grounding gap traced) and every fallback and refusal in section 10.

Manual run on the real index (read-only), with no real model:

```bash
MODEL=mock python tests/manual_draft.py eval/samples.json b01
```

It replaces only the `draft.plan` call with a deterministic stand-in that cites the pool sources matching each
template's `expected_refs`, and prints which templates the real collection grounds.

---

## 13. Hooking it up

When approved, the change is one line in `agentic/graph.py`:

```python
return {"ask": ask.agent, "check": check.agent, "draft": draft.tool_route}[KIND_TO_FEATURE[kind]]
```

`tool_route.run` has the same contract as `agent.run` (`run(state, rt, *, use_llm=True) -> dict`) and falls back to
it for everything it does not build, so `run.py`, the `Pipeline`, `answers.json` and the API keep working.

---

## 14. Follow-up revision (`tool_route.revise`)

`revise(state, rt, instruction)` changes a finished tool-route draft from a follow-up instruction, for example
"la superficie est de 8 000 m²" or "supprimez la clause de redevance". `state` is the `WorkflowState` of the
finished run (it needs `document_plan`, `pool` and `rendered`).

1. The current plan is converted back to the plan builder's schema (`plan_to_out`).
2. One model call, `draft.revise` (`REVISE_PLAN`, 40-second cap), gets the current plan, the instruction, the same
   clause library and the same sources. The model must return the **whole** plan and change only what the
   instruction asks. Rule 8: if the instruction is ambiguous, it writes the ambiguity into `assumptions` and
   changes nothing.
3. Code checks the model's revision (`enforce_revision`). A parameter that has a value is never left missing
   (rule 6). A clause that didn't change gets back any source tag the model dropped from it (rule 7). The diff
   (`kept / changed / added / removed / tags_restored`) is recorded.
4. The same tools run on the same pool, with no new research, and then the same validation. After that the draft
   is rendered, verified and finalized, and a new `.docx` is written, as in `run()`.

If the revision fails (no plan, unknown template, tag outside the pool, invalid plan, no change), **the current
draft is kept**. The draft never goes to the prose route on a follow-up. Trace: `draft_revise` with `status=applied`
or `status=kept` and the reason; each attempt is also listed in `artifacts["revisions"]`.

Wired in `agentic/graph.py`: a tool-route draft's result carries a `draft_id` (the last `DRAFT_MEMORY` = 32 drafts are kept in memory); `revise_workflow(draft_id, instruction)`, or a task `{"follow_up_of": draft_id, "instruction": ...}` through `run_workflow`, revises it with a new budget and its own trace. An unknown or expired id gives an error entry. Prose drafts get no `draft_id`. The `/draft` API endpoint is still not implemented (501). Tests: `tests/test_draft_followup.py`.
Tests: `tests/test_draft_end_to_end.py`, the 7 tests from `test_plan_to_out_round_trips` to
`test_revise_prompt_carries_plan_and_instruction`.

## 15. Diagnosis of the sources_only fallback (2026-12-12)

**Symptom.** Every brief routed to the tool route (`doc_type=demande_foncier`: t1_replay, t2_arabic, t3_vague,
t7_berber in `tests/run_verification.py`) ended with routes `["tool", "sources_only"]`: no draft, only the list of
closest texts. Score 1/10 (MODEL=gemini) and 2/10 (MODEL=hosted).

**Two causes, found from the trace of each task.**

1. *No model key* (the MODEL=gemini run): `draft.plan` had `fallback_reason: ProviderError: set GEMINI_API_KEY`.
   Every model call failed. Fixed by the key in `.env` (not in the repository).
2. *The time budget* (the MODEL=hosted run, key present): the trace read
   `draft.plan:ok … plan builder returned no plan; 0s left < 90s for the prose route`. A draft ran on the
   interactive budget (`AGENT_TIME_BUDGET`, 55 s, sized for Ask). On the HPC CPU one search takes 10-25 s; the tool
   route ran up to 7 of them (`MAX_RESEARCH_QUERIES`), so retrieval spent the whole budget (61.6 s measured) and
   `draft.plan` started with no time left. `write_structured` returned None, and with 0 s left the route could not
   restart in prose: sources_only.

**Fix (Draft files only).** A draft has no time limit by default, as Check: `tool_route.draft_budget()` replaces
the interactive budget with `Budget.no_deadline()` at the start of `run()` and `revise()`
(`tool_config.DRAFT_TIME_BUDGET_S = None`; `DRAFT_TIME_BUDGET=<seconds>` sets one again). When a limit is set,
`query_limit()` cuts the number of searches so that `PLAN_RESERVE_S` (draft.plan cap + verify + 10 s) stays for
the plan (`DRAFT_SECONDS_PER_QUERY`, 15 s on the CPU). With no limit the draft.plan / draft.revise model calls have no cap either (`plan_cap()`, one day); the guard,
query-plan and verify calls keep the shared caps of `agentic/shared` (10-15 s, another owner's code).
Tests: `tests/test_draft_budget.py`.

**Consequence.** On the CPU a tool-route draft takes about 2-3 minutes (7 searches + plan + verify); the interface
waits for it (the draft page shows its progress). On a GPU the searches take ~2 s each.
