"""The explicit list of approved backend tools. Only what is registered here can ever run.

    from agentic.tools import registry
    registry.names()                    # ['create_docx', 'read_document', 'save_report']
    registry.catalog()                  # text for a prompt: name, description, JSON schema of the arguments

There is no dynamic loading, no plugin discovery, no import by name from the model's output: the model
can only pick a name from this dict, and the executor validates it against the spec.
"""
from __future__ import annotations

import json

from .schemas import ToolSpec

_TOOLS: dict[str, ToolSpec] = {}


def register(spec: ToolSpec) -> ToolSpec:
    if not spec.name.isidentifier():
        raise ValueError(f"invalid tool name {spec.name!r}")
    if spec.name in _TOOLS:
        raise ValueError(f"tool {spec.name!r} is already registered")
    _TOOLS[spec.name] = spec
    return spec


def get(name: str) -> ToolSpec | None:
    return _TOOLS.get(name)


def names() -> list[str]:
    return sorted(_TOOLS)


def catalog(only: list[str] | None = None) -> str:
    """The tools, for a prompt that asks the model to choose one (it answers with a ToolCall)."""
    lines = []
    for n in names():
        if only is not None and n not in only:
            continue
        s = _TOOLS[n]
        schema = s.args.model_json_schema()
        props = {k: {kk: vv for kk, vv in v.items() if kk in ("type", "enum", "description", "default")}
                 for k, v in schema.get("properties", {}).items()}
        lines.append(f"- {n}: {s.description}\n  arguments: {json.dumps(props, ensure_ascii=False)}"
                     f"\n  required: {schema.get('required', [])}")
    return "\n".join(lines)


def _load_definitions() -> None:
    """Register the built-in tools (called once when agentic.tools is imported)."""
    from .definitions import document_tools, file_tools  # noqa: F401  (they call register())
