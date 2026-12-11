"""Content-addressed disk cache shared by LLM and embedding calls.

The key is a sha256 of the inputs, so the same inputs always map to the same file and a
re-run with the same settings makes no provider call. Writes are atomic (temp file + rename).
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from . import config


def key(*parts: str) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def _path(namespace: str, k: str) -> Path:
    return config.cache_dir() / namespace / k[:2] / f"{k}.json"


def get(namespace: str, k: str) -> str | None:
    path = _path(namespace, k)
    return path.read_text(encoding="utf-8") if path.exists() else None


def put(namespace: str, k: str, value: str) -> None:
    path = _path(namespace, k)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(value, encoding="utf-8")
    os.replace(tmp, path)
