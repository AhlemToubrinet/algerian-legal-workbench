"""FastAPI app serving the workbench to the UI (routes: docs/api-contract.md).

Run from the repo root:   uvicorn api.main:app --port 8080
Serve the interface:      python -m http.server 8000 --directory web    ->  http://localhost:8000

POST /ask runs the same thing as `python run.py ask "..."` (agentic.Pipeline.ask) and returns its result in the
shape the interface expects (built by agentic/ask/view.py).
POST /draft runs agentic.Pipeline.draft_brief on the request and the interface's answers (draft_view).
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
from fastapi.responses import FileResponse, RedirectResponse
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


@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    """Opening the API in a browser leads to the interface (served on port 8000), not to a 404."""
    return RedirectResponse("http://localhost:8000")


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


ANSWER_TEXT = {   # the interface's two questions (web/js/i18n.js draft.q1 / q2), added to the brief in words
    "fr": {"a1": "Durée du contrat : {} mois.", "a2": {"none": "Pas de période d'essai.",
                                                       "cc": "Période d'essai selon la convention collective."}},
    "ar": {"a1": "مدة العقد: {} أشهر.", "a2": {"none": "بدون فترة تجريبية.", "cc": "فترة تجريبية وفق الاتفاقية الجماعية."}},
}
TAG_RX = re.compile(r"\s*\[(S\d+(?:-R)?)\]")
HEAD_RX = re.compile(r"^#{1,4}\s+(.*)$")


def draft_view(result: dict, lang: str) -> dict:
    """The Draft result as the interface shows it: one article per section of the document, with the source of
    its first citation; the sources themselves come with it (the article viewer needs no second request)."""
    from agentic.shared.passages import journal, short_ref
    if result.get("refused"):
        return {"refused": True, "message": result.get("answer", ""), "articles": []}
    passages, by_tag = {}, {}
    for c in result.get("citations") or []:
        pid = str(c.get("part_id") or c.get("tag"))
        by_tag[c.get("tag")] = pid
        passages.setdefault(pid, {"ref": short_ref(c.get("citation", "")), "text": c.get("quote", ""),
                                  "url": c.get("page_url"), "journal": journal(c.get("page_url"), lang)})
    articles, label, lines = [], "", []

    def flush():
        text = "\n".join(lines).strip()
        if not text and not label:
            return
        tags = TAG_RX.findall(text)
        pid = next((by_tag[t] for t in tags if t in by_tag), None)
        articles.append({"label": label, "text": TAG_RX.sub("", text).strip(),
                         "ref": passages[pid]["ref"] if pid else "", "passage_id": pid})

    for line in (result.get("answer") or "").splitlines():
        m = HEAD_RX.match(line.strip())
        if m:
            flush()
            label, lines = TAG_RX.sub("", m.group(1)).strip(" *"), []
        else:
            lines.append(line)
    flush()
    files = (result.get("artifacts") or {}).get("files") or []
    return {"refused": False, "articles": [a for a in articles if a["text"] or a["label"]], "passages": passages,
            "file": next((f.get("filename") for f in files if f.get("filename")), None),
            "markdown": TAG_RX.sub("", result.get("answer") or ""), "draft_id": result.get("draft_id")}


@app.post("/draft")
def draft(body: DraftBody) -> dict:
    """Write a document from the request (+ the interface's two answers) with the Draft agent."""
    lang = body.lang if body.lang in ("fr", "ar") else "fr"
    request = body.request.strip()
    if not request:
        raise HTTPException(status_code=400, detail="describe the document to write")
    t = ANSWER_TEXT[lang]
    extra = []
    if body.answers.a1:
        extra.append(t["a1"].format(body.answers.a1))
    if body.answers.a2 in t["a2"]:
        extra.append(t["a2"][body.answers.a2])
    brief = " ".join([request] + extra)
    with _lock:
        r = pipeline().draft_brief(brief, request, save=True)
    return draft_view(r, lang)
