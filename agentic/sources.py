"""SourcePool: the legal sources of one workflow, with stable tags.

ContextBuilder.complete() (rag/context.py) numbers its results S1..Sn every time it is called, and
writes those tags into each source's text block. Two retrievals would both start at S1. The pool
gives each new source the next free tag once and never renumbers, so a citation written early in a
workflow (e.g. before a repair-time retrieval) stays valid to the end.

It reuses rag's own methods and adds no retrieval logic:
    builder.current_version(ev)   is it still the law? amendments, replacement
    builder.text_info(text_id)    visas, annexes, signers, twin
    builder.format_source(...)    the text block given to the model

Entries have the same shape as ContextBuilder output ({tag, ev, cv, info, block}), so
agentic/verify/citations.py (check, link, table, fallback_answer) works on `pool.sources` unchanged.

The pool is plain synchronous code. It may query SQLite through the builder (add_evidence), so async
code calls it through agentic.runtime (Phase 2), never directly from the event loop.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Protocol

from .verify import citations


class SourceBuilder(Protocol):
    """What the pool needs from rag.ContextBuilder."""
    def current_version(self, ev: dict) -> dict: ...
    def text_info(self, text_id: str) -> dict: ...
    def format_source(self, tag: str, ev: dict, cv: dict, info: dict, lang: str, seen: dict) -> str: ...


def source_key(ev: dict) -> str:
    """Stable identity of an evidence: its article (part_id), else its chunk."""
    return str(ev.get("part_id") or ev.get("chunk_id") or ev.get("citation") or id(ev))


@dataclass(frozen=True)
class Applicable:
    """Which wording applies today for one tag, and how to cite it.

    state         in_force | amended | repealed
    tag           the tag to cite for the applicable wording ("S2", or "S2-R" for a replacement)
    text          the wording in force, or None when the article is repealed and no replacement is known
    citation      the citation of the text that holds that wording
    historical    True when the tagged article itself is no longer the law
    note          a short explanation (for prompts, logs and the UI)
    """
    state: str
    tag: str
    text: str | None
    citation: str
    historical: bool
    note: str


class SourcePool:
    def __init__(self, builder: SourceBuilder, lang: str, max_sources: int | None = None):
        if lang not in ("ar", "fr"):
            raise ValueError(f"lang must be 'ar' or 'fr', not {lang!r}")
        self.builder = builder
        self.lang = lang
        self.max_sources = max_sources
        self._entries: list[dict] = []
        self._by_key: dict[str, dict] = {}
        self._seen: dict = {}              # text_id -> first tag that showed its visas/annexes (format_source)

    # ------------------------------------------------------------ adding
    def add(self, ev: dict, cv: dict, info: dict) -> str | None:
        """Add one completed source. Returns its tag (the existing tag if already present), or None
        when the pool is full. A duplicate keeps its first tag; its best retrieval probability is kept."""
        key = source_key(ev)
        if key in self._by_key:
            old = self._by_key[key]
            if (ev.get("prob") or 0) > (old["ev"].get("prob") or 0):
                old["ev"] = {**old["ev"], "prob": ev.get("prob"), "score": ev.get("score", old["ev"].get("score"))}
            return old["tag"]
        if self.max_sources is not None and len(self._entries) >= self.max_sources:
            return None
        tag = f"S{len(self._entries) + 1}"
        block = self.builder.format_source(tag, ev, cv, info, self.lang, self._seen)
        entry = {"tag": tag, "ev": ev, "cv": cv, "info": info, "block": block}
        self._entries.append(entry)
        self._by_key[key] = entry
        return tag

    def add_sources(self, sources: Iterable[dict]) -> list[str | None]:
        """Add the output of ContextBuilder.complete()/build(). Their own S1..Sn tags are ignored:
        each source gets the pool's tag and a block re-formatted with it."""
        return [self.add(s["ev"], s["cv"], s["info"]) for s in sources]

    def add_evidence(self, evidences: Iterable[dict]) -> list[str | None]:
        """Add raw evidence (Searcher results): the builder makes each one legally complete.
        Already-present evidence is not completed again. Blocking: queries SQLite."""
        tags = []
        for ev in evidences:
            key = source_key(ev)
            if key in self._by_key:
                tags.append(self.add(ev, {}, {}))         # only refreshes prob; cv/info are not used
                continue
            if self.max_sources is not None and len(self._entries) >= self.max_sources:
                tags.append(None)
                continue
            cv = self.builder.current_version(ev)
            info = self.builder.text_info(ev["text_id"])
            tags.append(self.add(ev, cv, info))
        return tags

    # ------------------------------------------------------------ reading
    @property
    def sources(self) -> list[dict]:
        """Entries in tag order, in ContextBuilder's shape (a copy of the list; entries are shared)."""
        return list(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, tag: str) -> bool:
        return tag in self.valid_tags()

    def get(self, tag: str) -> dict | None:
        """The entry for «S2», or for «S2-R» the entry of S2 (its replacement is inside cv)."""
        base = tag[:-2] if tag.endswith("-R") else tag
        for e in self._entries:
            if e["tag"] == base:
                if tag.endswith("-R") and not (e["cv"] or {}).get("replacement"):
                    return None
                return e
        return None

    def valid_tags(self) -> dict[str, str]:
        """tag -> page link, including «Sx-R» only when a replacement exists (same rule as citations)."""
        return citations.valid_tags(self._entries)

    def evidence_for(self, tag: str) -> dict | None:
        """The evidence a tag points to: the article itself, or for «Sx-R» its replacement article."""
        e = self.get(tag)
        if e is None:
            return None
        return e["cv"]["replacement"]["ev"] if tag.endswith("-R") else e["ev"]

    def source_texts(self, tag: str) -> list[str]:
        """Every wording a tag legitimately covers (published, amended, replacement), for quote checks."""
        e = self.get(tag)
        if e is None:
            return []
        if tag.endswith("-R"):
            r = e["cv"]["replacement"]
            return [t for t in (r["ev"].get("quote"), r["cv"].get("current_text")) if t]
        cv = e["cv"]
        out = [e["ev"].get("quote"), cv.get("current_text")]
        out += [h.get("new_wording") for h in cv.get("history", [])]
        return [t for t in out if t]

    def applicable(self, tag: str) -> Applicable | None:
        """The legal-version rule, in one place:
        - in force: the current wording (the amended one if it was amended) under the same tag;
        - repealed with a replacement: the replacement's current wording, cited as «Sx-R»;
          cv.current_text (the last wording before repeal) is NEVER returned as applicable law;
        - repealed with no replacement found: no applicable text, historical=True."""
        e = self.get(tag)
        if e is None:
            return None
        ev, cv = e["ev"], e["cv"]
        if tag.endswith("-R"):
            r = cv["replacement"]
            return Applicable(r["cv"]["state"], tag, r["cv"].get("current_text") or r["ev"]["quote"],
                              r["ev"]["citation"], r["cv"]["state"] == "repealed",
                              f"replaces the repealed {ev['citation']}")
        state = cv.get("state", ev.get("status", {}).get("state", "in_force"))
        if state == "repealed":
            r = cv.get("replacement")
            if r:
                return Applicable("repealed", f"{e['tag']}-R", r["cv"].get("current_text") or r["ev"]["quote"],
                                  r["ev"]["citation"], True,
                                  f"{ev['citation']} is repealed; the law in force is {r['ev']['citation']}")
            return Applicable("repealed", e["tag"], None, ev["citation"], True,
                              f"{ev['citation']} is repealed; no replacement article was found")
        text = cv.get("current_text") or ev["quote"]
        note = f"amended by {cv['current_from']}" if cv.get("current_from") else "not amended"
        return Applicable(state, e["tag"], text, ev["citation"], False, note)

    def prompt_block(self, tags: Iterable[str] | None = None) -> str:
        """The sources as one prompt section (same layout as agentic.prompts.sources_block)."""
        chosen = self._entries if tags is None else [e for e in self._entries if e["tag"] in set(tags)]
        sep = "\n\n" + "=" * 60 + "\n\n"
        return "\n\n" + sep.join(e["block"] for e in chosen)

    def summary(self) -> list[dict[str, Any]]:
        """One small dict per source, for traces and the UI (no full text)."""
        out = []
        for e in self._entries:
            a = self.applicable(e["tag"])
            out.append({"tag": e["tag"], "citation": e["ev"]["citation"], "state": a.state if a else None,
                        "cite_as": a.tag if a else e["tag"], "page_url": e["ev"].get("page_url"),
                        "prob": e["ev"].get("prob")})
        return out
