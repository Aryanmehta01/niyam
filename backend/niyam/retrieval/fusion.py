"""Reciprocal rank fusion (Cormack, Clarke & Büttcher, 2009)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence


def rrf(rankings: Mapping[str, Sequence[int]], k: int = 60) -> list[tuple[int, float]]:
    """Fuse ranked id lists. score(d) = sum over lists containing d of 1 / (k + rank), rank from 1.

    An id repeated inside one list counts once, at its best rank. Ties are broken by the best single
    rank, then by id, so the output is deterministic.
    """
    scores: dict[int, float] = {}
    best_rank: dict[int, int] = {}
    for ids in rankings.values():
        seen: set[int] = set()
        for rank, item in enumerate(ids, start=1):
            if item in seen:
                continue
            seen.add(item)
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
            best_rank[item] = min(best_rank.get(item, rank), rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], best_rank[kv[0]], kv[0]))
