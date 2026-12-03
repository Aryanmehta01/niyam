"""The embedding model (fastembed, ONNX, CPU), loaded once per process."""

from __future__ import annotations

import os
import threading
from collections.abc import Sequence

import numpy as np

from niyam.config import get_settings

# bge v1.5 English models: queries take this instruction, passages take none (model card).
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def model_cache_dir() -> str:
    """Where fastembed keeps downloaded ONNX models (FASTEMBED_CACHE_PATH wins if set)."""
    path = os.environ.get("FASTEMBED_CACHE_PATH") or str(get_settings().cache_dir / "fastembed")
    os.makedirs(path, exist_ok=True)
    return path


def onnx_threads() -> int:
    """Threads per ONNX session. NIYAM_ONNX_THREADS overrides the default (min(4, CPU count)); set it
    in CPU-limited containers, where the host CPU count is the wrong number."""
    override = os.environ.get("NIYAM_ONNX_THREADS", "").strip()
    if override.isdigit() and int(override) > 0:
        return int(override)
    return max(1, min(4, os.cpu_count() or 2))


class Embedder:
    def __init__(self, model_name: str | None = None) -> None:
        from fastembed import TextEmbedding

        self.model_name = model_name or get_settings().embedding_model
        self._model = TextEmbedding(self.model_name, cache_dir=model_cache_dir(), threads=onnx_threads())
        self._prefix = (
            BGE_QUERY_PREFIX if "bge-" in self.model_name.lower() and "-en" in self.model_name.lower() else ""
        )
        self._lock = threading.Lock()

    @staticmethod
    def _normalise(vectors: np.ndarray) -> np.ndarray:
        norms = np.linalg.norm(vectors, axis=-1, keepdims=True)
        return (vectors / np.clip(norms, 1e-12, None)).astype(np.float32)

    def embed_passages(self, texts: Sequence[str], batch_size: int = 16) -> np.ndarray:
        """(n, dim) float32, L2-normalised. No prefix on passages."""
        if not texts:
            return np.zeros((0, get_settings().embedding_dim), dtype=np.float32)
        with self._lock:
            vectors = np.asarray(
                list(self._model.embed(list(texts), batch_size=batch_size)), dtype=np.float32
            )
        return self._normalise(vectors)

    def embed_query(self, text: str) -> np.ndarray:
        """(dim,) float32, L2-normalised, with the query instruction the model card asks for."""
        with self._lock:
            vector = np.asarray(next(iter(self._model.embed([self._prefix + text]))), dtype=np.float32)
        return self._normalise(vector)


_embedder: Embedder | None = None
_embedder_lock = threading.Lock()


def get_embedder() -> Embedder:
    global _embedder
    with _embedder_lock:
        if _embedder is None or _embedder.model_name != get_settings().embedding_model:
            _embedder = Embedder()
        return _embedder
