"""Executor: validate, then run, one approved tool. Never raises for a tool problem: returns a ToolResult.

    res = await execute(ToolCall(tool="create_docx", arguments={...}), ctx, allowed=["create_docx"])
    res.ok, res.output["path"], res.error

Checks, in order (any failure -> ToolResult(ok=False, error=...), nothing runs):
  1. the request is a ToolCall (or a dict that validates as one);
  2. the tool is registered (agentic/tools/registry.py) and, if `allowed` is given, in that list
     (a workflow restricts what the model may pick: Check never gets a write tool);
  3. the arguments validate against the tool's model (unknown fields rejected).
Then the tool's plain Python function runs in a worker thread, under the budget when one is given.
Its output must be a JSON-serialisable dict. Errors are reported as «Type: message», without traceback.

Path helpers for tool authors: output_path() keeps every written file inside ctx.out_dir; readable_path()
accepts only files inside ctx.read_roots.
"""
from __future__ import annotations

import asyncio
import datetime
import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..budget import Budget, BudgetExhausted
from ..shared._common import traced, within
from ..trace import Trace
from . import registry
from .schemas import ToolCall, ToolContext, ToolResult, safe_filename

TOOL_CAP_S = 30.0


class ToolPathError(PermissionError):
    """A tool tried to read or write outside its allowed folders."""


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def output_path(ctx: ToolContext, folder: str, filename: str, ext: str) -> Path:
    """ctx.out_dir/<folder>/<safe name>-<timestamp>.<ext>: never outside out_dir, never overwrites."""
    root = Path(ctx.out_dir) / safe_filename(folder, "files")
    root.mkdir(parents=True, exist_ok=True)
    stem = safe_filename(Path(filename).stem if filename.lower().endswith(f".{ext}") else filename)
    base = f"{stem}-{datetime.datetime.now():%Y%m%d-%H%M%S-%f}"
    p, n = root / f"{base}.{ext}", 1
    while p.exists():                    # the Windows clock ticks every ~16 ms: two writes can get the same time
        n += 1
        p = root / f"{base}-{n}.{ext}"
    if not _inside(p, Path(ctx.out_dir)):
        raise ToolPathError(f"refused to write outside {ctx.out_dir}")
    return p


def readable_path(ctx: ToolContext, path: str) -> Path:
    """An existing file inside one of ctx.read_roots (relative paths are taken from the first root)."""
    if not ctx.read_roots:
        raise ToolPathError("no folder is allowed for reading")
    p = Path(path)
    if not p.is_absolute():
        p = Path(ctx.read_roots[0]) / p
    if not any(_inside(p, Path(r)) for r in ctx.read_roots):
        raise ToolPathError(f"{Path(path).name}: outside the allowed folders")
    if not p.is_file():
        raise FileNotFoundError(f"{Path(path).name}: no such file")
    return p.resolve()


def _fail(tool: str, error: str) -> ToolResult:
    return ToolResult(tool=tool, ok=False, error=error)


def validate(call: ToolCall | dict, allowed: list[str] | None = None):
    """(spec, validated args) or a failed ToolResult. No code runs."""
    try:
        call = call if isinstance(call, ToolCall) else ToolCall.model_validate(call)
    except ValidationError as e:
        return _fail(str((call or {}).get("tool", "")) if isinstance(call, dict) else "", f"invalid tool call: {e}")
    spec = registry.get(call.tool)
    if spec is None:
        return _fail(call.tool, f"unknown tool «{call.tool}» (approved: {', '.join(registry.names())})")
    if allowed is not None and call.tool not in allowed:
        return _fail(call.tool, f"tool «{call.tool}» is not allowed here (allowed: {', '.join(allowed) or 'none'})")
    try:
        args = spec.args.model_validate(call.arguments)
    except ValidationError as e:
        errs = "; ".join(f"{'.'.join(map(str, x['loc'])) or 'arguments'}: {x['msg']}" for x in e.errors())
        return _fail(call.tool, f"invalid arguments: {errs}")
    return spec, args


def _run(spec, args, ctx: ToolContext) -> dict[str, Any]:
    out = spec.func(args, ctx)
    if not isinstance(out, dict):
        raise TypeError(f"tool returned {type(out).__name__}, not a dict")
    json.dumps(out, ensure_ascii=False)                  # must be serialisable (answers, API, trace)
    return out


async def execute(call: ToolCall | dict, ctx: ToolContext, *, allowed: list[str] | None = None,
                  budget: Budget | None = None, trace: Trace | None = None) -> ToolResult:
    v = validate(call, allowed)
    name = v.tool if isinstance(v, ToolResult) else v[0].name
    with traced(trace, f"tool:{name or '?'}") as s:
        if isinstance(v, ToolResult):
            s["rejected"] = v.error
            return v
        spec, args = v
        try:
            out = await within(asyncio.to_thread(_run, spec, args, ctx), "tool", budget, TOOL_CAP_S)
        except (BudgetExhausted, asyncio.TimeoutError) as e:
            s["failed"] = str(e)
            return _fail(spec.name, f"{type(e).__name__}: {e}")
        except Exception as e:                       # tool bug, bad file, permission: reported, never raised
            s["failed"] = f"{type(e).__name__}: {e}"
            return _fail(spec.name, f"{type(e).__name__}: {e}")
        s.update({"ok": True, **({"path": Path(out["path"]).name} if "path" in out else {})})
        return ToolResult(tool=spec.name, ok=True, output=out)


def execute_sync(call: ToolCall | dict, ctx: ToolContext, *, allowed: list[str] | None = None) -> ToolResult:
    """Same checks and result, for synchronous code (no budget, no trace)."""
    v = validate(call, allowed)
    if isinstance(v, ToolResult):
        return v
    spec, args = v
    try:
        return ToolResult(tool=spec.name, ok=True, output=_run(spec, args, ctx))
    except Exception as e:
        return _fail(spec.name, f"{type(e).__name__}: {e}")
