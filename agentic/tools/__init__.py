"""Backend tools: deterministic operations (writing a DOCX, saving a report, reading a document) run by code.

    from agentic.tools import execute, ToolCall, ToolContext, registry
    ctx = ToolContext.default(read_roots=[task_folder])
    res = await execute(ToolCall(tool="create_docx", arguments={"markdown": md, "lang": "ar"}), ctx,
                        allowed=["create_docx"], budget=b, trace=t)

A workflow either calls a tool directly (code decides) or lets the model choose one: the model answers
`acall(..., ToolCall)` from a prompt that lists `registry.catalog(allowed)`, and `execute` validates the
choice before anything runs. Only the tools registered in definitions/ exist.
"""
from . import registry
from .executor import ToolPathError, execute, execute_sync, output_path, readable_path, validate
from .schemas import ToolCall, ToolContext, ToolResult, ToolSpec

registry._load_definitions()

__all__ = ["registry", "execute", "execute_sync", "validate", "output_path", "readable_path", "ToolPathError",
           "ToolCall", "ToolContext", "ToolResult", "ToolSpec"]
