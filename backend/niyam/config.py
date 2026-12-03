"""Settings, read once from the environment / .env. Shared: owned by the manager."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]

RetrievalConfig = Literal["dense", "bm25", "hybrid", "hybrid_rerank"]
RETRIEVAL_CONFIGS: tuple[RetrievalConfig, ...] = ("dense", "bm25", "hybrid", "hybrid_rerank")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    database_url: str = "postgresql://localhost:5432/niyam"

    llm_provider: Literal["gemini", "anthropic", "fake"] = "gemini"
    gemini_api_key: str = ""
    anthropic_api_key: str = ""
    llm_model: str = ""  # empty = provider default, resolved in generation/llm.py
    judge_model: str = ""
    llm_rpm: int = 10
    llm_timeout_s: float = 60.0

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    reranker_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    lexical_backend: Literal["bm25s", "pg_fts"] = "bm25s"

    default_config: RetrievalConfig = "hybrid_rerank"
    arm_top_k: int = 50  # candidates taken from each of bm25 / dense
    rrf_k: int = 60
    rerank_top_n: int = 30  # fused candidates passed to the cross-encoder
    context_twin_cap: int = (
        2  # max near-identical chunks from different documents in the answer context; 0 disables
    )
    context_top_k: int = 8
    # 5 since eval v1: long Directions often hold the top 5+ hits, and a cap of 3 pushed the gold passage out of the context
    max_chunks_per_document: int = 5
    abstain_threshold: float | None = None  # None = use the calibrated value shipped with the eval run

    cors_origins: str = "http://localhost:3000"
    rate_limit_per_minute: int = 30
    log_level: str = "INFO"

    data_dir: Path = Field(default=REPO_ROOT / "data")
    evals_dir: Path = Field(default=REPO_ROOT / "evals")

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def index_dir(self) -> Path:
        return self.data_dir / "index"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
