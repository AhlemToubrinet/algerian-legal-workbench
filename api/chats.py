"""Chat history kept by the backend: one JSON file per conversation under <out_dir>/chats/.

    cid = chats.ensure(root, None, "fr", "draft", "Un contrat CDD…")     # a new conversation (or the given one)
    chats.add(root, cid, "user", "draft", "Un contrat CDD…")
    chats.add(root, cid, "assistant", "draft", "Contrat…", draft_id="ab12…", refused=False)
    chats.get(root, cid) -> {"conversation_id", "title", "lang", "created", "updated", "turns": [...]}
    chats.recent(root) -> [{"conversation_id", "title", "kind", "updated", "turns"}]

Files survive a restart (outputs/ is on the home disk). Draft states for follow-ups do not (agentic/graph.py keeps
them in memory): after a restart a draft's history is still readable, but revising it needs a new draft.
"""
from __future__ import annotations

import datetime
import json
import re
import threading
import uuid
from pathlib import Path

ID_RX = re.compile(r"[0-9a-f]{12}")
MAX_TURNS = 200
_lock = threading.Lock()


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _file(root: Path, cid: str) -> Path:
    if not ID_RX.fullmatch(cid or ""):
        raise ValueError("bad conversation id")
    return Path(root) / "chats" / f"{cid}.json"


def get(root: Path, cid: str) -> dict | None:
    try:
        f = _file(root, cid)
    except ValueError:
        return None
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def _save(root: Path, conv: dict) -> None:
    f = _file(root, conv["conversation_id"])
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(conv, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def ensure(root: Path, cid: str | None, lang: str, kind: str, title: str) -> str:
    """The given conversation if it exists; otherwise a new one, under the given id when it is a valid one."""
    with _lock:
        if cid and get(root, cid) is not None:
            return cid
        new_id = cid if cid and ID_RX.fullmatch(cid) else uuid.uuid4().hex[:12]   # the interface makes the id
        conv = {"conversation_id": new_id, "title": (title or "").strip()[:120], "lang": lang,
                "kind": kind, "created": _now(), "updated": _now(), "turns": []}
        _save(root, conv)
        return conv["conversation_id"]


def add(root: Path, cid: str, role: str, kind: str, text: str, **meta) -> None:
    with _lock:
        conv = get(root, cid)
        if conv is None:
            return
        conv["turns"].append({"role": role, "kind": kind, "text": text or "", "at": _now(),
                              **{k: v for k, v in meta.items() if v is not None}})
        conv["turns"] = conv["turns"][-MAX_TURNS:]
        conv["updated"] = _now()
        _save(root, conv)


def recent(root: Path, limit: int = 50) -> list[dict]:
    folder = Path(root) / "chats"
    out = []
    for f in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit] if folder.is_dir() else []:
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({"conversation_id": c["conversation_id"], "title": c.get("title", ""), "kind": c.get("kind"),
                    "lang": c.get("lang"), "updated": c.get("updated"), "turns": len(c.get("turns", []))})
    return out


def find_by_draft(root: Path, draft_id: str) -> str | None:
    """The conversation a draft belongs to (its last assistant turn carries the draft_id)."""
    folder = Path(root) / "chats"
    if not draft_id or not folder.is_dir():
        return None
    for f in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if any(t.get("draft_id") == draft_id for t in c.get("turns", [])):
            return c["conversation_id"]
    return None
