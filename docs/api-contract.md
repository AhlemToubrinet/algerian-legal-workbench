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

Request: `multipart/form-data` with fields `file` (PDF, DOC or DOCX; may be absent for the sample contract) and `lang`.

Response:

```json
{
  "clauses": [
    { "n": "Article 1", "text": "L'employeur engage le salarié...", "status": "ok" },
    { "n": "Article 3", "text": null, "status": "missing" },
    { "n": "Article 4", "text": "Le salarié est soumis à une période d'essai de douze (12) mois.", "status": "bad" }
  ],
  "findings": [
    {
      "type": "illegal",
      "title": "Période d'essai trop longue",
      "desc": "La clause 4 prévoit douze mois...",
      "fix": "Ramener la période d'essai à la durée légale.",
      "fix_text": "La période d'essai est de deux (2) mois.",
      "ref": "Loi 23-12 · art. 18",
      "passage_id": "18",
      "clause_index": 3
    }
  ]
}
```

Rules:
- `status` is `"ok"`, `"missing"` or `"bad"` (the colours in the interface follow it).
- `clause_index` is the position of the clause in `clauses` (starting at 0).
- `fix_text` replaces the clause text when the user accepts the finding.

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
| `POST /ask` | retrieval + ask | returns 501 until implemented |
| `GET /passages/{id}` | retrieval | returns 501 until implemented |
| `POST /check` | check (agentic) | returns 501 until implemented |
| `POST /draft` | draft (agentic) | returns 501 until implemented |

The model itself is called only through the AI gateway (`gateway/`, `acall(...)`), never from `api/` directly.
