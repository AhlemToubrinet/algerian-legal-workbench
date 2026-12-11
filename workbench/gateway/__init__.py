"""AI gateway: the only code that talks to a model provider or an embedding model.

Callers import from here and nothing else model-related:

    from workbench.gateway import acall, aembed, Plan, TextAnswer

The gateway never imports the workbench; the dependency is one-way.
Model choice: the MODEL environment variable (see config.py and config/models.yaml).
"""
from .embed import aembed
from .errors import GatewayError, ProviderError, SchemaValidationError
from .llm import Plan, TextAnswer, acall, describe, extract_json, list_models, split_thinking
from .usage import cost_estimate, snapshot

__all__ = [
    "acall", "aembed", "Plan", "TextAnswer", "describe", "list_models",
    "extract_json", "split_thinking", "snapshot", "cost_estimate",
    "GatewayError", "ProviderError", "SchemaValidationError",
]
