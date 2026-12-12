"""FastAPI app serving the workbench to the UI.

Routes follow docs/api-contract.md. Until each feature is implemented, its route
answers 501 so the interface shows an error instead of fake results.

Run:  uvicorn api.main:app --reload --port 8080   (from the repo root)
"""
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="Algerian Legal Workbench API", version="0.1.0")

# The interface is served on another port (python -m http.server 8000).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8000", "http://127.0.0.1:8000"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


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
    # Owner: Ask (agentic/ask, through agentic.Pipeline.ask)
    raise _not_implemented("/ask")


@app.get("/passages/{passage_id}")
def passage(passage_id: str, lang: str = Query("fr")) -> dict:
    # Owner: retrieval (rag/)
    raise _not_implemented("/passages")


@app.post("/check")
async def check(file: UploadFile | None = File(None), lang: str = Form("fr")) -> dict:
    # Owner: Check (agentic/check, through agentic.Pipeline.check_document)
    raise _not_implemented("/check")


@app.post("/draft")
def draft(body: DraftBody) -> dict:
    # Owner: Draft (agentic/draft, through agentic.Pipeline.draft_brief)
    raise _not_implemented("/draft")
