"""Deterministic answer metrics: citation precision and abstention precision/recall."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from niyam.evals.matching import GoldRef, MatchParams, covered_positions
from niyam.evals.text import normalize_ws, tokens


def quote_verifies(quote: str, chunk_text: str, min_token_share: float = 0.9) -> bool:
    """The quote occurs in the chunk: exact after whitespace/case normalisation, or (small fuzzy tolerance,
    mirroring the server) >= 90% of its tokens are covered by in-order runs of >= 3 tokens."""
    q, c = normalize_ws(quote).lower(), normalize_ws(chunk_text).lower()
    if not q:
        return False
    if q in c:
        return True
    n = len(tokens(q))
    return n > 0 and len(covered_positions(q, c, 3)) / n >= min_token_share


def chunk_is_relevant(document_id: str, text: str, gold: Sequence[GoldRef], params: MatchParams) -> bool:
    """For citations a chunk is relevant if it holds >= ``params.partial`` of some gold passage of its
    document: a passage straddling two chunks makes both pieces legitimate to cite."""
    for g in gold:
        if g.document_id != document_id:
            continue
        n = len(tokens(g.passage))
        if n and len(covered_positions(g.passage, text, params.min_run)) / n >= params.partial - 1e-12:
            return True
    return False


@dataclass(slots=True)
class CitationCheck:
    marker: int | None
    chunk_id: int
    verified: bool
    relevant: bool

    @property
    def good(self) -> bool:
        return self.verified and self.relevant


def check_citations(
    citations: Sequence[dict],
    chunk_lookup: dict[int, tuple[str, str]],
    gold: Sequence[GoldRef],
    params: MatchParams,
) -> list[CitationCheck]:
    """``citations``: [{marker, chunk_id, quote}]; ``chunk_lookup``: chunk_id -> (document_id, text)."""
    out: list[CitationCheck] = []
    for c in citations:
        cid = int(c["chunk_id"])
        doc, text = chunk_lookup.get(cid, ("", ""))
        verified = bool(text) and quote_verifies(c.get("quote", ""), text)
        relevant = bool(text) and chunk_is_relevant(doc, text, gold, params)
        out.append(CitationCheck(c.get("marker"), cid, verified, relevant))
    return out


@dataclass(slots=True)
class AbstentionStats:
    tp: int  # abstained on an unanswerable question
    fp: int  # abstained on an answerable question
    fn: int  # answered an unanswerable question
    tn: int  # answered an answerable question

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None

    @property
    def false_abstention_rate(self) -> float | None:
        return self.fp / (self.fp + self.tn) if self.fp + self.tn else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)

    def as_dict(self) -> dict[str, float | int | None]:
        return {
            "precision": _r(self.precision),
            "recall": _r(self.recall),
            "f1": _r(self.f1),
            "false_abstention_rate": _r(self.false_abstention_rate),
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "tn": self.tn,
        }


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 6)


def abstention_stats(abstained: Sequence[bool], unanswerable: Sequence[bool]) -> AbstentionStats:
    tp = fp = fn = tn = 0
    for a, u in zip(abstained, unanswerable, strict=True):
        if a and u:
            tp += 1
        elif a:
            fp += 1
        elif u:
            fn += 1
        else:
            tn += 1
    return AbstentionStats(tp, fp, fn, tn)
