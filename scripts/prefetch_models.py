"""Download (and smoke-load) the fastembed models into FASTEMBED_CACHE_PATH.

Used at Docker build time so the runtime image never downloads models on a
cold start, and locally by `make models`. Model names come from the same env
vars the app reads (EMBEDDING_MODEL / RERANKER_MODEL), with the spec defaults.

    FASTEMBED_CACHE_PATH=/models python scripts/prefetch_models.py [--measure]

--measure loads both models, runs a representative workload (1 query embed,
64 passage embeds, 30 rerank pairs) and prints peak RSS and timings as JSON,
which is how docs/DEPLOY.md sizes the API VM.
"""

from __future__ import annotations

import json
import os
import resource
import sys
import time


def _peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports KiB, macOS reports bytes.
    return round(peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024, 1)


def main() -> int:
    from fastembed import TextEmbedding
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    cache_dir = os.environ.get("FASTEMBED_CACHE_PATH")
    embedding_model = os.environ.get("EMBEDDING_MODEL") or "BAAI/bge-small-en-v1.5"
    reranker_model = os.environ.get("RERANKER_MODEL") or "Xenova/ms-marco-MiniLM-L-6-v2"
    measure = "--measure" in sys.argv[1:]

    out: dict[str, object] = {
        "cache_dir": cache_dir,
        "embedding_model": embedding_model,
        "reranker_model": reranker_model,
        "rss_mb_start": _peak_rss_mb(),
    }

    t0 = time.perf_counter()
    embedder = TextEmbedding(model_name=embedding_model, cache_dir=cache_dir)
    out["embedding_load_s"] = round(time.perf_counter() - t0, 2)
    out["rss_mb_after_embedding"] = _peak_rss_mb()

    t0 = time.perf_counter()
    reranker = TextCrossEncoder(model_name=reranker_model, cache_dir=cache_dir)
    out["reranker_load_s"] = round(time.perf_counter() - t0, 2)
    out["rss_mb_after_reranker"] = _peak_rss_mb()

    # Always run one tiny inference so a broken download fails the build.
    vec = next(iter(embedder.query_embed(["What is the KYC requirement for small accounts?"])))
    scores = list(reranker.rerank("KYC for small accounts", ["Small accounts may be opened with ..."]))
    assert len(vec) > 0 and len(scores) == 1

    if measure:
        passage = (
            "Regulated entities shall undertake customer due diligence at the time of commencement of an "
            "account-based relationship, identify and verify the customer and the beneficial owner, and "
            "obtain information on the purpose and intended nature of the business relationship. "
        ) * 6  # roughly 300 tokens, the target chunk size
        t0 = time.perf_counter()
        list(embedder.query_embed(["What documents are needed to open a small account?"]))
        out["query_embed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        # Serving workload first (what /api/ask does per request), then the ingest-style bulk embed.
        for i in range(3):
            t0 = time.perf_counter()
            list(reranker.rerank("What documents are needed to open a small account?", [passage] * 30))
            out[f"rerank_30_ms_run{i + 1}"] = round((time.perf_counter() - t0) * 1000, 1)
        out["rss_mb_peak_serving"] = _peak_rss_mb()
        t0 = time.perf_counter()
        list(embedder.embed([passage] * 64, batch_size=32))
        out["embed_64_passages_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        out["rss_mb_peak_with_bulk_embed"] = _peak_rss_mb()

    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
