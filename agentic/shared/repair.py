"""Repair: one controlled rewrite of a generated text to fix the verifier's issues (strong model, "repair" step).

    new = await repair(SYSTEM_ASK, prompt, w, report, pool, budget=b, trace=t)
    w, report = new.written, new.report

Controls:
- runs only when the report is not ok and the budget can afford it (`min_seconds`), otherwise it is
  recorded as skipped and the original text is kept;
- one round per call; the feature decides whether to call it again (the shared default is one round);
- the rewrite is re-checked deterministically and kept ONLY if it has fewer issues than the original
  (a repair can never make the citations worse); an empty or refused rewrite is never kept.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..budget import Budget
from ..prompts import repair_prompt
from ..schemas import Issue, VerifyReport
from ..sources import SourcePool
from ..trace import Trace
from .verifier import deterministic_issues
from .writer import Written, write

MIN_SECONDS = 20.0


@dataclass
class Repaired:
    written: Written
    report: VerifyReport
    changed: bool
    reason: str


def _issue_lines(report: VerifyReport) -> list[str]:
    lines = [f"{i.kind}{f' [{i.tag}]' if i.tag else ''}: {i.detail}" for i in report.issues]
    lines += [f"partially supported [{', '.join(v.tags)}]: {v.claim[:200]} — {v.reason}"
              for v in report.verdicts if v.verdict == "partial"]
    return lines


async def repair(system: str, original_prompt: str, written: Written, report: VerifyReport, pool: SourcePool, *,
                 material: str | None = None, step: str = "repair", min_seconds: float = MIN_SECONDS,
                 budget: Budget | None = None, trace: Trace | None = None) -> Repaired:
    if report.ok:
        reason = "verification ok"
    elif written.refused or not written.answer:
        reason = "nothing to repair (refused or empty answer)"
    elif budget is not None and not budget.can_afford(min_seconds):
        reason = f"not enough time left ({budget.usable():.0f}s < {min_seconds:.0f}s)"
    else:
        reason = ""
    if reason:
        if trace is not None:
            trace.skip(step, reason=reason)
        return Repaired(written, report, False, reason)

    new = await write(step, system, repair_prompt(original_prompt, written.answer, _issue_lines(report)),
                      budget=budget, trace=trace)
    if new.error or not new.answer or new.refused:
        why = new.error or ("refused" if new.refused else "empty rewrite")
        if trace is not None:
            trace.event(f"{step}_rejected", reason=why)
        return Repaired(written, report, False, f"rewrite not kept: {why}")
    before = len(report.issues)
    after_issues: list[Issue] = deterministic_issues(new.answer, pool, material)
    if len(after_issues) >= before and before > 0:
        if trace is not None:
            trace.event(f"{step}_rejected", reason=f"{len(after_issues)} issues after vs {before} before")
        return Repaired(written, report, False, "rewrite not better")
    new_report = VerifyReport(cited=report.cited, verdicts=[], issues=after_issues)
    if trace is not None:
        trace.event(f"{step}_kept", issues_before=before, issues_after=len(after_issues))
    return Repaired(new, new_report, True, "repaired")
