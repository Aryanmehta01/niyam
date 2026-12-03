"""Passage-to-chunk relevance.

Gold passages are anchored by verbatim text, not chunk ids, so they survive re-chunking. A passage token
counts as *covered* by a chunk when it sits inside a contiguous run of at least ``min_run`` tokens that the
chunk shares with the passage, in order (difflib alignment). Requiring runs, not bag-of-words overlap,
stops a long chunk on the same topic from "covering" a passage just by sharing words like *bank* and *the*.

* chunk coverage   = covered passage tokens / passage tokens
* relevant chunk   = same ``document_id`` and coverage >= ``threshold`` (default 0.60, SPEC §7)
* passage found at rank k = the first k at which the *union* of covered tokens over the top-k retrieved
  chunks of that document reaches ``threshold``. A passage that straddles two chunks (50/50) is therefore
  found at the rank of the second piece, while neither piece alone is a "relevant chunk".
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache

from niyam.evals.text import tokens

DEFAULT_THRESHOLD = 0.60
DEFAULT_MIN_RUN = 3
# a chunk holding at least this share of a passage is a legitimate thing to cite (straddling passages)
DEFAULT_PARTIAL = 0.25


@dataclass(frozen=True, slots=True)
class MatchParams:
    threshold: float = DEFAULT_THRESHOLD
    min_run: int = DEFAULT_MIN_RUN
    partial: float = DEFAULT_PARTIAL


@lru_cache(maxsize=65536)
def _tok(text: str) -> tuple[str, ...]:
    return tuple(tokens(text))


@lru_cache(maxsize=262144)
def covered_positions(passage: str, chunk_text: str, min_run: int = DEFAULT_MIN_RUN) -> frozenset[int]:
    """Indices of passage tokens covered by the chunk (see module docstring)."""
    p, c = _tok(passage), _tok(chunk_text)
    if not p or not c:
        return frozenset()
    run = min(min_run, len(p))  # a 2-token passage can still be matched whole
    sm = SequenceMatcher(None, p, c, autojunk=False)
    out: set[int] = set()
    for blk in sm.get_matching_blocks():
        if blk.size >= run:
            out.update(range(blk.a, blk.a + blk.size))
    # SequenceMatcher finds one in-order alignment; a passage whose pieces appear out of order in the chunk
    # (rare: re-ordered table rows) gets a second chance at the uncovered remainder.
    if len(out) < len(p):
        rest = [i for i in range(len(p)) if i not in out]
        for start, end in _runs(rest):
            seg = p[start:end]
            if len(seg) >= run and _contains(c, seg):
                out.update(range(start, end))
    return frozenset(out)


def _runs(idx: list[int]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for i in idx:
        if spans and spans[-1][1] == i:
            spans[-1] = (spans[-1][0], i + 1)
        else:
            spans.append((i, i + 1))
    return spans


def _contains(hay: tuple[str, ...], needle: tuple[str, ...]) -> bool:
    n = len(needle)
    return any(hay[i : i + n] == needle for i in range(len(hay) - n + 1))


def coverage(passage: str, chunk_text: str, min_run: int = DEFAULT_MIN_RUN) -> float:
    n = len(_tok(passage))
    return len(covered_positions(passage, chunk_text, min_run)) / n if n else 0.0


@dataclass(frozen=True, slots=True)
class GoldRef:
    document_id: str
    passage: str


@dataclass(frozen=True, slots=True)
class RetrievedRef:
    chunk_id: int
    document_id: str
    text: str


@dataclass(slots=True)
class Judged:
    """Relevance of one ranked list against one question's gold passages."""

    found_ranks: list[int | None]  # per gold passage, 1-based rank at which it is found, None if never
    chunk_relevant: list[bool]  # per retrieved chunk: covers >= threshold of some gold passage
    chunk_partial: list[bool]  # per retrieved chunk: covers >= partial of some gold passage
    best_coverage: list[float]  # per retrieved chunk: max coverage over gold passages of its document


def judge_ranking(
    gold: Sequence[GoldRef],
    retrieved: Sequence[RetrievedRef],
    params: MatchParams = MatchParams(),
    *,
    any_doc: bool = False,
) -> Judged:
    """``any_doc=True`` drops the same-document requirement: a chunk from ANY document counts if it covers
    the passage text (RBI issues near-identical Directions per entity type, so the gold paragraph can exist
    verbatim in a twin document). Coverage pieces may then come from different documents."""
    found: list[int | None] = [None] * len(gold)
    union: list[set[int]] = [set() for _ in gold]
    rel: list[bool] = []
    part: list[bool] = []
    best: list[float] = []
    plen = [len(_tok(g.passage)) for g in gold]
    for rank, ch in enumerate(retrieved, start=1):
        b = 0.0
        for gi, g in enumerate(gold):
            if (not any_doc and g.document_id != ch.document_id) or plen[gi] == 0:
                continue
            pos = covered_positions(g.passage, ch.text, params.min_run)
            b = max(b, len(pos) / plen[gi])
            if found[gi] is None and pos:
                union[gi] |= pos
                if len(union[gi]) / plen[gi] >= params.threshold - 1e-12:
                    found[gi] = rank
        best.append(b)
        rel.append(b >= params.threshold - 1e-12)
        part.append(b >= params.partial - 1e-12)
    return Judged(found_ranks=found, chunk_relevant=rel, chunk_partial=part, best_coverage=best)
