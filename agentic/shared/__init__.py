"""Shared building blocks of the agentic workflows. Each feature (ask / check / draft) composes the ones it needs;
none of them runs automatically, and there is no fixed universal sequence.

    guard        is the request in scope, lawful, clear              (fast model; fails open)
    make_plan    legal questions to look up for a document / brief   (fast model; falls back to the instruction)
    research     retrieval via the runtime into the SourcePool       (no model)
    write        one generation call with the feature's prompts      (strong model; never raises)
    write_structured  same, validated against a schema               (None on failure)
    verify       deterministic citation checks + claim support       (fast model for the semantic part)
    repair       one controlled rewrite, kept only if better         (strong model)
    finalize     links, source table, answers.json entry, result     (no model)
"""
from .finalize import answer_entry, finalize, refuse, render, short_cite
from .guard import guard
from .planner import fallback_plan, make_plan
from .repair import Repaired, repair
from .researcher import ResearchResult, research
from .verifier import deterministic_issues, verify
from .writer import Written, strip_refusal, write, write_structured

__all__ = ["guard", "make_plan", "fallback_plan", "research", "ResearchResult", "write", "write_structured",
           "Written", "strip_refusal", "verify", "deterministic_issues", "repair", "Repaired", "finalize",
           "refuse", "render", "answer_entry", "short_cite"]
