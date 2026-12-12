# API contract (interface ↔ backend)

This is the agreement between the interface (`web/`) and the backend (`api/`, which calls `agentic.Pipeline`).
The interface only talks to the functions in `web/js/api.js`. Each function calls one route below
when `API_MODE` is `"live"` in `web/js/config.js`. In `"mock"` mode it returns demo data with the same shape.

Base URL: `http://localhost:8080` (set in `web/js/config.js` as `API_BASE`).
All text is UTF-8 JSON. `lang` is `"fr"` or `"ar"`.

Rule for every answer: a legal claim must point to a passage from the JORADP collection.
If no passage supports an answer, the route says so (`refused: true` for ask).

---

## POST /ask

Request:

```json
{ "lang": "fr", "question": "Combien de temps peut durer une période d'essai ?" }
```

Response when a source is found:

```json
{
  "refused": false,
  "id": "trial",
  "question_translated": "كم يمكن أن تدوم الفترة التجريبية؟",
  "summary": "C'est la convention collective qui fixe la durée, sans dépasser la limite prévue par la loi.",
  "details": [
    { "text": "Un nouvel employé peut avoir une période d'essai.", "passage_id": "17" },
    { "text": "Sa durée dépend du poste et de la convention collective.", "passage_id": "18" }
  ],
  "passages": {
    "17": { "ref": "Loi 23-12 · art. 17", "text": "Le travailleur nouvellement recruté peut être soumis à une période d'essai." },
    "18": { "ref": "Loi 23-12 · art. 18", "text": "La durée de la période d'essai est fixée par la convention collective..." }
  }
}
```

Response when no source is found (the interface shows the "Pas de source" state):

```json
{ "refused": true }
```

Rules:
- Every `passage_id` in `details` must be a key of `passages`.
- `question_translated` is the same question in the other language (used by "Voir en arabe").
- `id` may be `null` in live mode.

## GET /passages/{passage_id}?lang=fr

Response (used by the article viewer):

```json
{ "ref": "Loi 23-12 · art. 18", "text": "La durée de la période d'essai ne peut dépasser..." }
```

## POST /check

Request: `multipart/form-data` with fields `file` (PDF, DOCX or TXT, at most 15 MB; absent = the sample contract
in `eval/files/`), `lang`, and `instruction` (optional: what to check; a default instruction is used when empty).
The file is saved under `outputs/uploads/` and checked by `agentic.Pipeline.check_document` (1 to 3 minutes).

Response (built by `agentic/check/view.py`):

```json
{
  "refused": false, "lang": "fr", "fallback": false, "document_name": "contrat.pdf",
  "summary": "Contrat de travail à durée indéterminée…",
  "stats": { "clauses": 12, "ok": 1, "bad": 3, "missing": 1, "verify": 1, "neutral": 6,
             "findings": { "illegal": 3, "missing": 1, "verify": 1, "ok": 1 } },
  "clauses": [
    { "n": "Article 3", "text": "Rémunération. …", "status": "bad", "findings": [0] },
    { "n": "Clause à ajouter", "text": null, "status": "missing", "findings": [1] }
  ],
  "findings": [
    {
      "type": "illegal", "title": "Article 3 · Contraire à la loi",
      "quote": "Rémunération. Conformément au décret …",
      "requirement": "Le salaire ne peut être inférieur au SNMG en vigueur.",
      "desc": "Le document cite un décret abrogé…",
      "fix": "Remplacer la référence par le décret n° 26-01…", "fix_text": "…",
      "clause_index": 7,
      "ref": "Décret présidentiel n° 26-01 · Article 1er", "passage_id": "fr-decret_presidentiel-26-01~a1",
      "refs": [{ "ref": "Décret présidentiel n° 26-01 · Article 1er", "passage_id": "fr-decret_presidentiel-26-01~a1" }]
    }
  ],
  "passages": { "fr-decret_presidentiel-26-01~a1": { "ref": "…", "text": "…", "url": "…pdf#page=8",
                                                     "journal": "Journal officiel n° 1 · 2026 · page 8" } },
  "recommendations": ["…"],
  "revision": { "title": "…", "markdown": "…the whole corrected document…", "refined": true, "applied": 5,
                "changes": ["Article 3 : …"], "notes": [], "file": "corrected-document-….docx" },
  "report_markdown": "## Résumé du document …"
}
```

Rules:
- `type` is `"illegal"`, `"missing"`, `"verify"` or `"ok"`; a clause's `status` is its worst finding
  (`"bad"`, `"missing"`, `"verify"`, `"ok"`), or `"neutral"` when no finding is about it (title, parties…).
- `clause_index` is the position of the clause in `clauses` (starting at 0). A missing clause (`text: null`) is
  added at the end of `clauses`, so every finding has a place in the document.
- Every `passage_id` in `refs` is a key of `passages` (the article viewer opens it without another request).
- A refusal or a failed run: `{ "refused": true, "message": "…" }`.

## GET /files/{name}

The corrected `.docx` of a check (`revision.file`), from `outputs/documents/` only.

## POST /draft

Request:

```json
{
  "lang": "fr",
  "request": "Un contrat de travail à durée déterminée pour un assistant administratif.",
  "answers": { "a1": "6", "a2": "none" }
}
```

`answers` may contain `null` values while the user has not answered. Missing parts stay as `[bracketed]` text.

Response:

```json
{
  "articles": [
    { "label": "Article 2 · Durée", "text": "Le présent contrat est conclu pour une durée de six (6) mois.", "ref": "art. 12", "passage_id": "12" }
  ]
}
```

## Errors

Any route can fail. The interface treats a non-2xx status as "Sanad n'arrive pas à répondre".
FastAPI's default `{ "detail": "..." }` body is fine.

## Status of each route

| Route | Owner | Status |
|---|---|---|
| `GET /health` | shared | works |
| `POST /ask` | retrieval + ask | works |
| `GET /passages/{id}` | retrieval | returns 501 until implemented |
| `POST /check` | check (agentic) | works |
| `GET /files/{name}` | check (agentic) | works |
| `POST /draft` | draft (agentic) | returns 501 until implemented |

The model itself is called only through the AI gateway (`gateway/`, `acall(...)`), never from `api/` directly.
