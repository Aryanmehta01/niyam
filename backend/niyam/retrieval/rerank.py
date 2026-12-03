"""Cross-encoder reranker (fastembed TextCrossEncoder, ONNX, CPU), loaded once per process."""

from __future__ import annotations

import threading
from collections.abc import Sequence

from niyam.config import get_settings

from .embedder import model_cache_dir, onnx_threads

# The cross-encoder reads at most 512 tokens (query + passage); longer input is truncated by its
# tokenizer. Trimming very long passages first only saves tokenisation time.
MAX_PASSAGE_CHARS = 4000


class Reranker:
    def __init__(self, model_name: str | None = None) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.model_name = model_name or get_settings().reranker_model
        self._model = TextCrossEncoder(self.model_name, cache_dir=model_cache_dir(), threads=onnx_threads())
        self._lock = threading.Lock()

    def score(self, query: str, passages: Sequence[str], batch_size: int = 8) -> list[float]:
        """Raw relevance logits, one per passage, in input order."""
        if not passages:
            return []
        trimmed = [p[:MAX_PASSAGE_CHARS] for p in passages]
        with self._lock:
            return [float(s) for s in self._model.rerank(query, trimmed, batch_size=batch_size)]


_reranker: Reranker | None = None
_reranker_lock = threading.Lock()


def get_reranker() -> Reranker:
    global _reranker
    with _reranker_lock:
        if _reranker is None or _reranker.model_name != get_settings().reranker_model:
            _reranker = Reranker()
        return _reranker
