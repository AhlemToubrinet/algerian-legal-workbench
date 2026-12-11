"""Verifier: are the generated text's citations real and its claims supported by them?

    report = await verify(answer, pool, material=doc_text, budget=b, trace=t)
    report.ok        # False -> a repair is worth trying
    report.issues    # deterministic findings (always computed, no model)
    report.verdicts  # per-claim judgement by the fast model ("verify" step), when semantic=True

1. Deterministic (agentic/verify/citations.py, no model, never skipped):
   unknown tags, a non-refused answer with no citation, «quotes» not verbatim in the cited source (or in the
   user's material), a repealed article cited as the law in force without its replacement [Sx-R].
2. Semantic (one fast-model call for up to `max_claims` cited sentences): supported / partial / unsupported,
   judged only against the applicable wording of the sources each sentence cites.
   If the model fails or time is short, verdicts are "not_checked" and the report says so in the trace.
"""
from __future__ import annotations

import asyncio

from gateway import GatewayError, acall

from ..budget import Budget, BudgetExhausted
from ..prompts import VERIFY_PROMPT, verify_prompt
from ..schemas import ClaimVerdict, Issue, VerifyReport
from ..sources import SourcePool
from ..trace import Trace
from ..verify import citations
from ._common import traced, within

MAX_SOURCE_CHARS = 2500


def deterministic_issues(answer: str, pool: SourcePool, material: str | None = None,
                         refused: bool = False) -> list[Issue]:
    raw = citations.tag_issues(answer, pool, refused) + citations.quote_issues(answer, pool, material) + \
        citations.repealed_issues(answer, pool)
    return [Issue(**i) for i in raw]


def _source_texts_for(tags: list[str], pool: SourcePool) -> dict[str, str]:
    """tag -> the wording to judge a claim against (the applicable one, plus the published one for context)."""
    out = {}
    for tag in tags:
        if tag not in pool:
            continue
        a = pool.applicable(tag)
        ev = pool.evidence_for(tag)
        txt = (a.text if a and a.text else ev.get("quote", "")) if ev else ""
        if a and a.historical and not tag.endswith("-R"):
            txt = f"(REPEALED: {a.note}) {ev.get('quote', '')}"
        out[tag] = txt[:MAX_SOURCE_CHARS]
    return out


async def verify(answer: str, pool: SourcePool, *, material: str | None = None, refused: bool = False,
                 semantic: bool = True, max_claims: int = 8, budget: Budget | None = None,
                 trace: Trace | None = None) -> VerifyReport:
    with traced(trace, "verify") as s:
        issues = deterministic_issues(answer, pool, material, refused)
        cited = citations.check(answer, pool.sources)["cited"]
        claims = [(c, [t for t in tags if t in pool]) for c, tags in citations.cited_sentences(answer)]
        claims = [(c, t) for c, t in claims if t][:max_claims]
        verdicts = [ClaimVerdict(claim=c, tags=t) for c, t in claims]          # not_checked by default
        if semantic and claims and not refused:
            texts = _source_texts_for(sorted({t for _, ts in claims for t in ts}), pool)
            try:
                rep = await within(acall("verify", VERIFY_PROMPT, verify_prompt(claims, texts), VerifyReport),
                                   "verify", budget)
                for v in rep.verdicts:                     # the model refers to claims by number
                    i = int(v.claim) - 1 if str(v.claim).strip().isdigit() else None
                    if i is not None and 0 <= i < len(verdicts):
                        verdicts[i] = verdicts[i].model_copy(update={"verdict": v.verdict, "reason": v.reason})
                s["semantic"] = "checked"
            except (GatewayError, BudgetExhausted, asyncio.TimeoutError) as e:
                s["semantic"] = f"not checked ({type(e).__name__})"
        else:
            s["semantic"] = "off" if not semantic else "nothing to check"
        for v in verdicts:
            if v.verdict == "unsupported":
                issues.append(Issue(kind="unsupported_claim", tag=v.tags[0] if v.tags else None,
                                    detail=f"{v.claim[:160]} — {v.reason}"))
        report = VerifyReport(cited=cited, verdicts=verdicts, issues=issues)
        s.update({"ok": report.ok, "issues": [f"{i.kind}:{i.tag}" for i in issues], "claims": len(claims)})
        return report
