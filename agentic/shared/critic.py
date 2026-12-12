"""Critic: a consistency review of a generated document across its sections. Owner: teammate (not written yet).

The Draft tool route calls run() after verify and records a skipped "critic" step while it raises
NotImplementedError.
"""


async def run(state, rt, *, budget=None, trace=None) -> dict:
    raise NotImplementedError("critic: to be implemented by teammate")
