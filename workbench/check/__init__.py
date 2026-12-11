"""Check: document + instruction -> findings. The flow is Pipeline.check_document (plan -> retrieve -> write)."""
from .documents import read_document
from .prompts import SYSTEM_CHECK

__all__ = ["SYSTEM_CHECK", "read_document"]
