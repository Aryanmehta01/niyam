"""Offline diagnosis of false abstentions in a saved run (no LLM calls).

For every answerable question the system refused in ``config``: why (abstain_reason), whether the gold
passage was in the generation context and at what rank (strict = gold document; any_doc = also an entity
twin's copy), where it ranked in the raw top-10 retrieval, and the top rerank score.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from niyam.evals.corpus import DbCorpus
from niyam.evals.golden import GoldenSet
from niyam.evals.matching import GoldRef, MatchParams, RetrievedRef, judge_ranking


def false_abstentions(
    run: dict[str, Any], golden: GoldenSet, corpus: DbCorpus, config: str = "hybrid_rerank"
) -> dict[str, Any]:
    s = run.get("settings") or {}
    params = MatchParams(
        threshold=s.get("match_threshold", 0.6),
        min_run=s.get("match_min_run", 3),
        partial=s.get("citation_partial_coverage", 0.25),
    )
    gq = {q.id: q for q in golden.questions}
    rows: list[dict[str, Any]] = []
    for q in run["per_question"]:
        e = q["per_config"].get(config) or {}
        a = e.get("answer")
        if q["type"] == "unanswerable" or not a or not a.get("abstained") or q["id"] not in gq:
            continue
        gold = [GoldRef(g.document_id, g.passage) for g in gq[q["id"]].gold]
        ids = list(a.get("context_chunk_ids") or [])
        texts = corpus.chunks_by_ids(ids)
        refs = [RetrievedRef(i, texts[i].document_id, texts[i].text) for i in ids if i in texts]
        strict = judge_ranking(gold, refs, params).found_ranks
        anyd = judge_ranking(gold, refs, params, any_doc=True).found_ranks
        if any(r is not None for r in strict):
            where = "gold in context"
        elif any(r is not None for r in anyd):
            where = "only a twin document's copy in context"
        else:
            where = "gold not in context"
        rows.append(
            {
                "id": q["id"],
                "type": q["type"],
                "abstain_reason": a.get("abstain_reason"),
                "gold_in_context": strict,
                "gold_in_context_any_doc": anyd,
                "context_size": len(ids),
                "retrieval_ranks_of_gold": e.get("ranks_of_gold"),
                "retrieval_ranks_of_gold_any_doc": e.get("ranks_of_gold_any_doc"),
                "top_score": a.get("top_score"),
                "category": where,
                "question": q["question"],
            }
        )
    return {
        "run_id": run["id"],
        "config": config,
        "n": len(rows),
        "by_category": dict(Counter(r["category"] for r in rows)),
        "by_reason": dict(Counter(r["abstain_reason"] for r in rows)),
        "rows": rows,
    }
