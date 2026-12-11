"""Ask: question -> grounded answer. The flow is Pipeline.ask (workbench/pipeline.py)."""
from .prompts import SYSTEM_ASK, ask_prompt

__all__ = ["SYSTEM_ASK", "ask_prompt"]
