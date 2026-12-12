"""FastAPI app serving the workbench to the UI (routes: docs/api-contract.md).

Run from the repo root:   uvicorn api.main:app --port 8080
Serve the interface:      python -m http.server 8000 --directory web    ->  http://localhost:8000

POST /ask runs the same thing as `python run.py ask "..."` (agentic.Pipeline.ask) and returns its result in the
shape the interface expects (built by agentic/ask/view.py).
POST /check saves the uploaded file under outputs/uploads/, runs agentic.Pipeline.check_document on it and returns
the view built by agentic/check/view.py; GET /files/{name} serves the corrected .docx it wrote.
"""
from __future__ import annotations

import re
import threading
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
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


ROOT = Path(__file__).resolve().parent.parent
SAMPLES = [ROOT / "eval" / "files" / "d01_contrat_travail_test.pdf", ROOT / "eval" / "files" / "d01.txt"]
UPLOAD_TYPES = {".pdf", ".docx", ".txt"}         # what agentic/check/documents.py reads
MAX_UPLOAD = 15 * 1024 * 1024
DEFAULT_INSTRUCTION = {
    "fr": "Vérifie la conformité de ce document avec le droit algérien : trouve tout ce qui est contraire à la loi "
          "ou manquant, et propose une correction pour chaque point.",
    "ar": "تحقق من مطابقة هذه الوثيقة للقانون الجزائري: حدّد كل ما يخالف القانون أو ينقص، واقترح تصحيحًا لكل نقطة.",
}


def _safe_name(name: str) -> str:
    stem, suffix = Path(name or "document").stem, Path(name or "").suffix.lower()
    stem = re.sub(r"[^\w\-]+", "_", stem, flags=re.UNICODE).strip("_")[:60] or "document"
    return stem + suffix


@app.post("/check")
def check(file: UploadFile | None = File(None), lang: str = Form("fr"), instruction: str = Form("")) -> dict:
    """Check a document (the uploaded one, or the sample contract when no file is sent) against the law."""
    lang = lang if lang in ("fr", "ar") else "fr"
    if file is not None and file.filename:
        name = _safe_name(file.filename)
        if Path(name).suffix not in UPLOAD_TYPES:
            raise HTTPException(status_code=415, detail="send a PDF, Word (.docx) or text file")
        data = file.file.read(MAX_UPLOAD + 1)
        if not data:
            raise HTTPException(status_code=400, detail="the file is empty")
        if len(data) > MAX_UPLOAD:
            raise HTTPException(status_code=413, detail="the file is larger than 15 MB")
        folder = pipeline().cfg.out_dir / "uploads" / uuid.uuid4().hex[:12]
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_bytes(data)
    else:
        path = next((p for p in SAMPLES if p.exists()), None)
        if path is None:
            raise HTTPException(status_code=404, detail="no sample document in eval/files/")
        name = path.name
    with _lock:
        r = pipeline().check_document(path, instruction.strip() or DEFAULT_INSTRUCTION[lang], save=True)
    view = r.get("view") or {"refused": True, "message": r.get("answer", "")}   # a failed workflow has no view
    view["document_name"] = name
    view["report_markdown"] = r.get("final_markdown", "")
    return view


@app.get("/files/{name}")
def files(name: str) -> FileResponse:
    """A document written by the workbench (the corrected .docx of a check), from outputs/documents/ only."""
    if not re.fullmatch(r"[\w\-.]+\.docx", name) or ".." in name:
        raise HTTPException(status_code=400, detail="bad file name")
    path = pipeline().cfg.out_dir / "documents" / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="no such file")
    return FileResponse(path, filename=name,
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@app.post("/draft")
def draft(body: DraftBody) -> dict:
    # Owner: Draft (agentic/draft, through agentic.Pipeline.draft_brief)
    raise _not_implemented("/draft")
