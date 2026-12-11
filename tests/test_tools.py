"""Backend tools (agentic/tools): registry, argument validation, approved execution, rejection, errors, paths."""
import asyncio
import json
from pathlib import Path

import pytest

from agentic.budget import Budget
from agentic.schemas import ToolCall
from agentic.trace import Trace
from agentic.tools import ToolContext, ToolSpec, execute, execute_sync, readable_path, registry
from agentic.tools.executor import ToolPathError, output_path
from agentic.tools.schemas import ToolArgs, safe_filename


@pytest.fixture
def ctx(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "contrat.txt").write_text("Clause 1 : La durée est de 99 ans.\n\n\n\nClause 2 : …",
                                                encoding="utf-8")
    (tmp_path / "secret.txt").write_text("not for tools", encoding="utf-8")
    return ToolContext(out_dir=tmp_path / "out", read_roots=(tmp_path / "in",))


def run(c):
    return asyncio.run(c)


# ---------------------------------------------------------------- registry
def test_only_the_built_in_tools_are_registered():
    assert registry.names() == ["create_docx", "read_document", "save_report"]
    cat = registry.catalog(["create_docx"])
    assert "create_docx" in cat and "markdown" in cat and "save_report" not in cat


def test_registry_refuses_duplicates_and_bad_names():
    spec = registry.get("save_report")
    with pytest.raises(ValueError):
        registry.register(spec)
    with pytest.raises(ValueError):
        registry.register(ToolSpec(name="rm -rf", description="", args=ToolArgs, func=lambda a, c: {}))


# ---------------------------------------------------------------- validation
@pytest.mark.parametrize("call,msg", [
    ({"tool": "os.system", "arguments": {"cmd": "dir"}}, "unknown tool"),
    ({"tool": "eval", "arguments": {}}, "unknown tool"),
    ({"tool": "create_docx", "arguments": {}}, "invalid arguments"),                               # markdown missing
    ({"tool": "create_docx", "arguments": {"markdown": "x", "shell": "x"}}, "invalid arguments"),  # unknown field
    ({"tool": "create_docx", "arguments": {"markdown": "x", "lang": "en"}}, "invalid arguments"),
    ({"tool": "save_report", "arguments": {"content": "x", "format": "exe"}}, "invalid arguments"),
    ({"tool": "create_docx", "arguments": "markdown"}, "invalid tool call"),
])
def test_invalid_calls_are_rejected_without_running(ctx, call, msg):
    res = run(execute(call, ctx))
    assert not res.ok and msg in res.error and res.output == {}
    assert not (ctx.out_dir).exists()                       # nothing was written


def test_allowed_list_restricts_the_tools(ctx):
    res = run(execute({"tool": "save_report", "arguments": {"content": "x"}}, ctx, allowed=["read_document"]))
    assert not res.ok and "not allowed here" in res.error


def test_filenames_cannot_escape(ctx):
    assert safe_filename("../../etc/passwd") == "passwd"
    assert safe_filename("C:\\Windows\\evil.docx") == "evil.docx" or "\\" not in safe_filename("C:\\Windows\\evil.docx")
    assert safe_filename("..") == "document" and safe_filename("طلب منح.docx") == "طلب منح.docx"
    res = run(execute({"tool": "save_report", "arguments": {"content": "x", "filename": "../../../pwned"}}, ctx))
    assert res.ok and Path(res.output["path"]).resolve().is_relative_to(ctx.out_dir.resolve())


# ---------------------------------------------------------------- approved execution
def test_create_docx_french_and_arabic(ctx):
    import docx
    md = ("# Demande d'octroi\n\n**Objet** : terrain [S1](https://x)\n- point un\n1. point deux\n"
          "| a | b |\n|---|---|\n| 1 | 2 |\nTexte final.")
    res = run(execute(ToolCall(tool="create_docx", arguments={"title": "Projet", "markdown": md,
                                                               "filename": "demande"}), ctx))
    assert res.ok and res.output["filename"].startswith("demande-") and res.output["filename"].endswith(".docx")
    d = docx.Document(res.output["path"])
    texts = [p.text for p in d.paragraphs]
    assert "Demande d'octroi" in texts and "Objet : terrain S1" in texts and "| 1 | 2 |" in texts
    assert any(r.bold for p in d.paragraphs for r in p.runs if r.text == "Objet")

    ar = run(execute({"tool": "create_docx", "arguments": {"markdown": "## الطلب\nنص الطلب", "lang": "ar"}}, ctx))
    xml = docx.Document(ar.output["path"]).paragraphs[0]._p.xml
    assert ar.ok and "w:bidi" in xml and "w:rtl" in xml


def test_files_are_never_overwritten(ctx):
    a = run(execute({"tool": "save_report", "arguments": {"content": "one", "filename": "r"}}, ctx))
    b = run(execute({"tool": "save_report", "arguments": {"content": "two", "filename": "r"}}, ctx))
    assert a.output["path"] != b.output["path"]
    assert Path(a.output["path"]).read_text(encoding="utf-8") == "one"


def test_save_report_json_must_be_valid(ctx):
    ok = run(execute({"tool": "save_report", "arguments": {"content": json.dumps({"a": 1}), "format": "json"}}, ctx))
    assert ok.ok and ok.output["path"].endswith(".json")
    bad = run(execute({"tool": "save_report", "arguments": {"content": "{not json", "format": "json"}}, ctx))
    assert not bad.ok and "JSONDecodeError" in bad.error


def test_read_document_inside_allowed_folders_only(ctx, tmp_path):
    ok = run(execute({"tool": "read_document", "arguments": {"path": "contrat.txt"}}, ctx))
    assert ok.ok and "99 ans" in ok.output["text"] and "\n\n\n" not in ok.output["text"]
    for p in ("../secret.txt", str(tmp_path / "secret.txt")):
        res = run(execute({"tool": "read_document", "arguments": {"path": p}}, ctx))
        assert not res.ok and "ToolPathError" in res.error and "not for tools" not in (res.error or "")
    missing = run(execute({"tool": "read_document", "arguments": {"path": "nope.pdf"}}, ctx))
    assert not missing.ok and "FileNotFoundError" in missing.error
    with pytest.raises(ToolPathError):
        readable_path(ToolContext(out_dir=tmp_path), "contrat.txt")       # no read root at all


def test_output_path_stays_in_out_dir(ctx):
    p = output_path(ctx, "../..", "x", "md")
    assert p.resolve().is_relative_to(ctx.out_dir.resolve())


# ---------------------------------------------------------------- errors, budget, trace, sync
def test_a_crashing_tool_is_reported_not_raised(ctx, monkeypatch):
    spec = registry.get("save_report")

    def boom(args, c):
        raise OSError("disk full")

    monkeypatch.setitem(registry._TOOLS, "save_report", ToolSpec(spec.name, spec.description, spec.args, boom))
    res = run(execute({"tool": "save_report", "arguments": {"content": "x"}}, ctx))
    assert not res.ok and res.error == "OSError: disk full"


def test_non_dict_output_is_an_error(ctx, monkeypatch):
    spec = registry.get("save_report")
    monkeypatch.setitem(registry._TOOLS, "save_report",
                        ToolSpec(spec.name, spec.description, spec.args, lambda a, c: ["not", "a dict"]))
    assert "not a dict" in run(execute({"tool": "save_report", "arguments": {"content": "x"}}, ctx)).error


def test_tools_respect_the_budget_and_are_traced(ctx):
    import time
    b = Budget(0.001, reserve=0)
    time.sleep(0.01)
    t = Trace()
    res = run(execute({"tool": "save_report", "arguments": {"content": "x"}}, ctx, budget=b, trace=t))
    assert not res.ok and "BudgetExhausted" in res.error and not ctx.out_dir.exists()
    ok = run(execute({"tool": "save_report", "arguments": {"content": "secret contract text"}}, ctx, trace=t))
    assert ok.ok and t.steps[-1]["step"] == "tool:save_report" and t.steps[-1]["ok"] is True
    assert "secret contract text" not in json.dumps(t.steps)              # content is never traced
    rej = run(execute({"tool": "nope", "arguments": {}}, ctx, trace=t))
    assert not rej.ok and "rejected" in t.steps[-1]


def test_execute_sync(ctx):
    assert execute_sync({"tool": "save_report", "arguments": {"content": "x"}}, ctx).ok
    assert not execute_sync({"tool": "nope"}, ctx).ok


def test_the_model_can_choose_a_tool_through_the_gateway(ctx, monkeypatch, tmp_path):
    """Tool selection reuses the gateway's structured output (ToolCall); the executor still validates it."""
    from gateway import acall, config, llm
    monkeypatch.setattr(config, "load_dotenv", lambda path: None)
    monkeypatch.setenv("LLM_CACHE", str(tmp_path / "c"))
    monkeypatch.setenv("MODEL", "local")

    async def _chat(p, messages):
        return '{"tool": "create_docx", "arguments": {"markdown": "# Projet", "lang": "fr"}}', "", {}

    monkeypatch.setattr(llm, "_chat", _chat)
    call = run(acall("format", "Choose a tool:\n" + registry.catalog(["create_docx"]), "write it", ToolCall))
    assert run(execute(call, ctx, allowed=["create_docx"])).ok
    assert not run(execute(call, ctx, allowed=["save_report"])).ok
