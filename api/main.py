"""FastAPI app serving the workbench to the UI (routes: docs/api-contract.md).

Run from the repo root:   uvicorn api.main:app --port 8080
Serve the interface:      python -m http.server 8000 --directory web    ->  http://localhost:8000

POST /ask runs the same thing as `python run.py ask "..."` (agentic.Pipeline.ask) and returns its result in the
shape the interface expects (built by agentic/ask/view.py).
"""
from __future__ import annotations

import threading

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="Algerian Legal Workbench API", version="0.2.0")

# The interface is served on another port (python -m http.server 8000, or an editor's live server).
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

_pipeline = None
_lock = threading.Lock()          # one question at a time: they share one GPU


def pipeline():
    """The Pipeline, loaded once (the first question waits for the models, like run.py)."""
    global _pipeline
    if _pipeline is None:
        from agentic import Pipeline
        _pipeline = Pipeline()
    return _pipeline


class AskBody(BaseModel):
    lang: str  # "fr" or "ar"
    question: str


class Answers(BaseModel):
    a1: str | None = None
    a2: str | None = None


class DraftBody(BaseModel):
    lang: str
    request: str = ""
    answers: Answers = Answers()


def _not_implemented(feature: str) -> HTTPException:
    return HTTPException(status_code=501, detail=f"{feature} is not implemented yet")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/ask")
def ask(body: AskBody) -> dict:
    question = body.question.strip()
    if not question:
        return {"refused": True}
    with _lock:
        r = pipeline().ask(question, save=True)
    view = r.get("view") or {"refused": True}
    if view.get("refused"):
        return {"refused": True}
    return {"refused": False, "id": None, "question_translated": question,
            "summary": view["summary"], "details": view["details"], "passages": view["passages"]}


@app.get("/passages/{passage_id}")
def passage(passage_id: str, lang: str = Query("fr")) -> dict:
    # Owner: retrieval (rag/). Not used by Ask: its passages come with the /ask answer.
    raise _not_implemented("/passages")


@app.post("/check")
async def check(file: UploadFile | None = File(None), lang: str = Form("fr")) -> dict:
    # Owner: Check (agentic/check, through agentic.Pipeline.check_document)
    raise _not_implemented("/check")


@app.post("/draft")
def draft(body: DraftBody) -> dict:
    # Owner: Draft (agentic/draft, through agentic.Pipeline.draft_brief)
    raise _not_implemented("/draft")
