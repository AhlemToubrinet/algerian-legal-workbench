"""Final integration checks, offline.

1. The challenge command (`run.py tasks.json answers.json`) on the repository's own eval/samples.json, with a
   fake retriever (fictional sources) and the mock model: every task gets an answers.json entry.
2. The layering the team relies on: gateway <- rag <- agentic, features independent of each other,
   no heavy library loaded just by importing the agentic layer.
"""
import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

import agentic
from agentic.runtime import Runtime
from fixtures.legal_sources import RetrievingBuilder
from gateway import config

ROOT = Path(__file__).resolve().parents[1]


def imports_of(folder: Path) -> set[str]:
    """Top-level modules imported (absolutely) by the .py files of a folder; relative imports are resolved to
    the package they belong to."""
    pkg = folder.relative_to(ROOT).parts[0]
    out = set()
    for f in folder.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                out |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                out.add(pkg if node.level else (node.module or "").split(".")[0])
    return out


def feature_imports(feature: str) -> set[str]:
    """Sibling features a feature package imports (relative «..ask» style included)."""
    found = set()
    for f in (ROOT / "agentic" / feature).rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if node.level >= 2:
                    found.add(mod.split(".")[0])
                elif mod.startswith("agentic."):
                    found.add(mod.split(".")[1])
    return found & ({"ask", "check", "draft"} - {feature})


def test_layering():
    assert not imports_of(ROOT / "gateway") & {"rag", "agentic", "api"}
    assert not imports_of(ROOT / "rag") & {"agentic", "api"}
    for feature in ("ask", "check", "draft"):
        assert feature_imports(feature) == set(), feature


def test_importing_the_agentic_layer_loads_no_heavy_library():
    code = ("import sys, agentic, agentic.shared, agentic.tools, agentic.graph; "
            "print(any(m in sys.modules for m in ('torch', 'chromadb', 'sentence_transformers')))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "False"


def test_the_challenge_command_on_the_sample_tasks(monkeypatch, tmp_path):
    """python run.py --profile mock eval/samples.json answers.json, with the retriever faked."""
    import run as runpy

    monkeypatch.setattr(config, "load_dotenv", lambda path: None)
    monkeypatch.setenv("LLM_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("JO_OUT_DIR", str(tmp_path / "outputs"))
    monkeypatch.delenv("MODEL_FAST", raising=False)
    original = agentic.Pipeline

    def fake_pipeline(cfg, use_llm=True):
        return original(cfg, use_llm=use_llm, runtime=Runtime(settings=cfg, context=RetrievingBuilder()))

    monkeypatch.setattr(agentic, "Pipeline", fake_pipeline)
    monkeypatch.setenv("MODEL", "mock")            # run.py sets MODEL itself: restored after the test
    answers = tmp_path / "answers.json"
    import logging
    try:
        runpy.main(["--profile", "mock", str(ROOT / "eval" / "samples.json"), str(answers)])
    finally:                                       # run.py opened a log file in tmp: close it
        for h in list(logging.getLogger("workbench").handlers):
            h.close()
            logging.getLogger("workbench").removeHandler(h)

    tasks = json.loads((ROOT / "eval" / "samples.json").read_text(encoding="utf-8"))
    out = json.loads(answers.read_text(encoding="utf-8"))
    assert [a["id"] for a in out] == [t["id"] for t in tasks]
    for a in out:
        assert set(a) == {"id", "answer", "refused", "citations", "passages"}, a["id"]
        assert isinstance(a["refused"], bool) and a["answer"]
        assert all(set(c) == {"text", "article"} for c in a["citations"])
        assert not a["answer"].startswith("Error:"), a["answer"]       # the document task found its file
    assert not (tmp_path / "answers.json.part").exists()
    saved = list((tmp_path / "outputs").glob("*.json"))
    assert len(saved) == len(tasks)                                      # one full record per task
    docs = list((tmp_path / "outputs" / "documents").glob("*.docx"))
    assert len(docs) == sum(1 for t in tasks if t.get("brief"))         # the brief produced its .docx
