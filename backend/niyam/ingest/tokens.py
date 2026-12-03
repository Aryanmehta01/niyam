"""Token counting with the embedding model's own WordPiece tokenizer (so chunk budgets match what the
embedder sees). Only the tokenizer.json is loaded: no ONNX session, no torch."""

from __future__ import annotations

import glob
import os
from functools import lru_cache

from tokenizers import Tokenizer

from niyam.config import get_settings


def _model_cache_dir() -> str:
    return os.environ.get("FASTEMBED_CACHE_PATH") or str(get_settings().cache_dir / "fastembed")


def _find_tokenizer_json() -> str | None:
    name = get_settings().embedding_model.split("/")[-1]
    hits = sorted(
        glob.glob(os.path.join(_model_cache_dir(), f"*{name}*", "snapshots", "*", "tokenizer.json"))
    )
    return hits[0] if hits else None


@lru_cache(maxsize=1)
def get_tokenizer() -> Tokenizer:
    path = _find_tokenizer_json()
    if path is None:
        # First run on this machine: let fastembed download the model files once.
        from niyam.retrieval.embedder import get_embedder

        get_embedder()
        path = _find_tokenizer_json()
        if path is None:
            raise RuntimeError("could not locate tokenizer.json for the embedding model")
    tok = Tokenizer.from_file(path)
    tok.no_truncation()
    tok.no_padding()
    return tok


def count_tokens(text: str) -> int:
    if not text:
        return 0
    return len(get_tokenizer().encode(text, add_special_tokens=False).ids)


def count_many(texts: list[str]) -> list[int]:
    if not texts:
        return []
    return [len(e.ids) for e in get_tokenizer().encode_batch(texts, add_special_tokens=False)]
