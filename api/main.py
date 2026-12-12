"""FastAPI app serving the workbench to the UI (routes: docs/api-contract.md).

Run from the repo root:   uvicorn api.main:app --port 8080
Serve the interface:      python -m http.server 8000 --directory web    ->  http://localhost:8000

POST /ask runs the same thing as `python run.py ask "..."` (agentic.Pipeline.ask) and returns its result in the
shape the interface expects (built by agentic/ask/view.py).
POST /draft runs agentic.Pipeline.draft_brief on the request and the interface's answers (draft_view).
POST /check saves the uploaded file under outputs/uploads/, runs agentic.Pipeline.check_document on it and returns
the view built by agentic/check/view.py; GET /files/{name} serves the corrected .docx it wrote.
POST /draft runs agentic.Pipeline on a brief (the request plus the interface's answers) and returns the view built
by agentic/draft/view.py, with a draft_id; POST /draft/{draft_id}/revise applies a follow-up instruction to it
(agentic.graph.revise_workflow). GET /files/{name} also serves the draft's .docx.
Chat history (api/chats.py): when a request carries a conversation_id, its question and answer are kept under
outputs/chats/; GET /history lists the conversations and GET /history/{id} returns one.
"""
from __future__ import annotations

import re
import threading
import uuid
from collections import OrderedDict
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

from api import chats, context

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
    conversation_id: str | None = None   # chat history: the interface sends one per conversation


class Answers(BaseModel):
    a1: str | None = None
    a2: str | None = None


class DraftBody(BaseModel):
    lang: str
    request: str = ""
    answers: Answers = Answers()
    brief: str = ""          # optional facts beyond the answers (the interface does not send it)
    conversation_id: str | None = None


class ReviseBody(BaseModel):
    lang: str = "fr"
    instruction: str = ""
    conversation_id: str | None = None


def _chat_root() -> Path:
    """Where the chat history is kept: <out_dir>/chats (the Pipeline's out_dir, or the settings' before it loads)."""
    cfg = getattr(_pipeline, "cfg", None)
    if cfg is not None and getattr(cfg, "out_dir", None):
        return Path(cfg.out_dir)
    from rag.settings import Settings
    return Path(Settings.from_env().out_dir)


def _conv(cid: str | None) -> str | None:
    return cid if cid and chats.ID_RX.fullmatch(cid) else None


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
    cid = _conv(body.conversation_id)
    asked = question                     # what the Ask agent answers: the follow-up made standalone (api/context.py)
    if cid:
        prior = chats.get(_chat_root(), cid)
        asked, rewritten = context.standalone(question, prior, body.lang,
                                              use_llm=bool(getattr(pipeline(), "llm_ready", False)))
        chats.ensure(_chat_root(), cid, body.lang, "ask", question)
        extra = {"standalone": asked} if rewritten else {}
        chats.add(_chat_root(), cid, "user", "ask", question, **extra)
    with _lock:
        r = pipeline().ask(asked, save=True)
    view = r.get("view") or {"refused": True}
    if view.get("refused"):
        if cid:
            chats.add(_chat_root(), cid, "assistant", "ask", "", refused=True)
        return {"refused": True}
    if cid:
        chats.add(_chat_root(), cid, "assistant", "ask", view["summary"], refused=False,
                  details=[d.get("text", "") for d in view["details"]][:12])
    return {"refused": False, "id": None, "question_translated": asked,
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


# The interface's two questions (web/js/i18n.js, draft.q1 / q2) as sentences of the brief.
ANSWER_TEXT = {
    "fr": {"a1": "Durée du contrat : {v} mois.", "a1_text": "Durée du contrat : {v}.",
           "a2": {"none": "Aucune période d'essai.", "cc": "Période d'essai fixée selon la convention collective."}},
    "ar": {"a1": "مدة العقد: {v} أشهر.", "a1_text": "مدة العقد: {v}.",
           "a2": {"none": "لا توجد فترة تجريبية.", "cc": "تحدد الفترة التجريبية حسب الاتفاقية الجماعية."}},
}
DRAFT_CACHE = 16                    # finished draft responses kept by request: the interface asks twice
_draft_cache: "OrderedDict[tuple, dict]" = OrderedDict()   # (preview, then «Rédiger») for the same answers
DRAFT_ID_RX = re.compile(r"[0-9a-f]{12}")


def _draft_brief(body: DraftBody, lang: str) -> str:
    """The brief the workflow reads: the request, then each answer given, then any extra facts."""
    t, a = ANSWER_TEXT[lang], body.answers
    parts = [body.request.strip()]
    if a.a1:
        parts.append((t["a1"] if a.a1.strip().isdigit() else t["a1_text"]).format(v=a.a1.strip()))
    if a.a2:
        parts.append(t["a2"].get(a.a2, a.a2))
    parts.append(body.brief.strip())
    return "\n".join(x for x in parts if x)


def _docx_name(result: dict) -> str | None:
    """The draft's .docx, if it was written under outputs/documents/ (what GET /files/{name} serves)."""
    for f in (result.get("artifacts") or {}).get("files") or []:
        path = Path(str(f.get("path", "")))
        if path.suffix == ".docx" and path.parent.name == "documents":
            return path.name
    return None


def _draft_response(result: dict) -> dict:
    view = dict(result.get("view") or {"refused": True, "message": result.get("answer", "")})
    view.setdefault("articles", [])
    view["draft_id"] = result.get("draft_id")
    view["markdown"] = result.get("final_markdown", "")
    view["file"] = _docx_name(result)
    return view


def _draft_summary(view: dict) -> str:
    if view.get("refused"):
        return view.get("message", "")
    return (view.get("title") or "") + "\n" + "\n".join(a.get("label", "") for a in view.get("articles", []))


@app.post("/draft")
def draft(body: DraftBody) -> dict:
    """A draft from the request and the answers. While the interface still has unanswered questions (an answer is
    null) nothing runs: {"pending": true, "articles": []}. A body without `answers` runs on the request alone."""
    lang = body.lang if body.lang in ("fr", "ar") else "fr"
    request = body.request.strip()
    if not request:
        return {"refused": True, "message": "", "articles": []}
    a = body.answers
    if any(k in a.model_fields_set and getattr(a, k) is None for k in ("a1", "a2")):
        return {"refused": False, "pending": True, "lang": lang, "articles": []}
    key = (lang, request, a.a1, a.a2, body.brief.strip())
    cid = _conv(body.conversation_id)
    with _lock:
        if key in _draft_cache:                  # the preview already wrote it (checked again under the lock)
            _draft_cache.move_to_end(key)
            return _draft_cache[key]
        r = pipeline()._run({"brief": _draft_brief(body, lang), "instruction": request, "lang": lang}, ".",
                            True, True, request=f"[brief] {request}")
    response = _draft_response(r)
    if not response.get("refused"):
        _draft_cache[key] = response
        while len(_draft_cache) > DRAFT_CACHE:
            _draft_cache.popitem(last=False)
    if cid:
        root = _chat_root()
        chats.ensure(root, cid, lang, "draft", request)
        chats.add(root, cid, "user", "draft", _draft_brief(body, lang))
        chats.add(root, cid, "assistant", "draft", _draft_summary(response), draft_id=response.get("draft_id"),
                  refused=bool(response.get("refused")), route=response.get("route"))
    return response


@app.post("/draft/{draft_id}/revise")
def draft_revise(draft_id: str, body: ReviseBody) -> dict:
    """A follow-up instruction on a draft (only tool-route drafts have a draft_id; the server keeps the last
    graph.DRAFT_MEMORY of them in memory). If the revision fails, the current draft comes back unchanged."""
    from agentic import graph
    from agentic.runtime import run_sync
    if not DRAFT_ID_RX.fullmatch(draft_id):
        raise HTTPException(status_code=400, detail="bad draft id")
    instruction = body.instruction.strip()
    if not instruction:
        raise HTTPException(status_code=400, detail="the instruction is empty")
    if graph.draft_state(draft_id) is None:
        raise HTTPException(status_code=404, detail="unknown or expired draft")
    p = pipeline()
    with _lock:
        r = run_sync(graph.revise_workflow(draft_id, instruction, rt=p.rt, use_llm=p.llm_ready))
        r["saved_to"] = str(p.save(r))
    for k in [k for k, v in _draft_cache.items() if v.get("draft_id") == draft_id]:
        del _draft_cache[k]                       # the cached first version is no longer the current draft
    response = _draft_response(r)
    root = _chat_root()
    cid = _conv(body.conversation_id) or chats.find_by_draft(root, draft_id)
    if cid:
        chats.ensure(root, cid, body.lang, "draft", instruction)
        chats.add(root, cid, "user", "revise", instruction, draft_id=draft_id)
        chats.add(root, cid, "assistant", "revise", _draft_summary(response), draft_id=response.get("draft_id"),
                  refused=bool(response.get("refused")))
    return response


@app.get("/history")
def history_list(limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    """The most recent conversations: [{conversation_id, title, kind, lang, updated, turns}]."""
    return chats.recent(_chat_root(), limit)


@app.get("/history/{conversation_id}")
def history(conversation_id: str) -> dict:
    """One conversation: {conversation_id, title, lang, kind, created, updated, turns: [{role, kind, text, at, …}]}."""
    if not chats.ID_RX.fullmatch(conversation_id):
        raise HTTPException(status_code=400, detail="bad conversation id")
    conv = chats.get(_chat_root(), conversation_id)
    if conv is None:
        return {"conversation_id": conversation_id, "turns": []}
    return conv
