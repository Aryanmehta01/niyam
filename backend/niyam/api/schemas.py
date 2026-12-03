"""Request and response models: the HTTP contract of SPEC §6, as it appears in /api/docs."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from niyam.config import RetrievalConfig

SourceType = Literal["master_direction", "master_circular", "notification", "faq"]
MAX_QUESTION_CHARS = 1000


class FiltersIn(BaseModel):
    source_type: SourceType | list[SourceType] | None = None
    department: str | list[str] | None = None
    issued_from: date | None = None
    issued_to: date | None = None
    entity: str | list[str] | None = Field(
        default=None,
        description="regulated-entity type from GET /api/entities; documents with no entity always pass",
    )


class _Question(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    config: RetrievalConfig | None = Field(
        default=None, description="default: DEFAULT_CONFIG (hybrid_rerank)"
    )
    filters: FiltersIn | None = None
    include_superseded: bool = Field(
        default=False, description="also search older versions that a newer document replaces"
    )

    @field_validator("question")
    @classmethod
    def _printable(cls, value: str) -> str:
        value = "".join(ch for ch in value if ch.isprintable() or ch in "\n\t").strip()
        if not value:
            raise ValueError("question is empty")
        return value

    def filters_dict(self) -> dict[str, Any] | None:
        return self.filters.model_dump() if self.filters else None


class SearchRequest(_Question):
    top_k: int | None = Field(default=None, ge=1, le=50, description="default: CONTEXT_TOP_K (8)")
    stage_limit: int | None = Field(
        default=20, ge=1, le=100, description="hits returned per intermediate stage (null = all, up to 100)"
    )


class AskRequest(_Question):
    pass


class HitLite(BaseModel):
    chunk_id: int
    document_id: str
    title: str
    heading_path: list[str]
    score: float
    rank: int


class Hit(HitLite):
    source_type: str
    department: str | None
    entity: str | None = None
    superseded_by: str | None = None
    issued_on: date | None
    url: str
    text: str
    ranks: dict[str, int] = Field(
        description="stage name -> rank at that stage (bm25, dense, fused, reranked)"
    )


class Stages(BaseModel):
    bm25: list[Hit] | None = None
    dense: list[Hit] | None = None
    fused: list[Hit] | None = None
    reranked: list[Hit] | None = None


class SearchResponse(BaseModel):
    config: str
    stages: Stages
    results: list[Hit]
    timings_ms: dict[str, float]


class CitationOut(BaseModel):
    marker: int
    chunk_id: int
    document_id: str
    title: str
    heading_path: list[str]
    quote: str
    url: str
    issued_on: date | None


class AnswerOut(BaseModel):
    """Payload of the `final` SSE event of POST /api/ask."""

    question: str
    config: str
    abstained: bool
    abstain_reason: str | None = None
    answer_markdown: str
    citations: list[CitationOut]
    context_chunk_ids: list[int]
    timings_ms: dict[str, float]
    model: str
    usage: dict[str, int]


class Document(BaseModel):
    id: str
    source_type: str
    rbi_id: str | None
    title: str
    department: str | None
    reference_no: str | None
    issued_on: date | None
    url: str
    pdf_url: str | None
    n_chunks: int
    fetched_at: datetime | None
    meta: dict[str, Any]
    entity: str | None = None
    superseded_by: str | None = Field(
        default=None, description="id of the newer version when this document is an old one"
    )
    superseded_source: str | None = Field(
        default=None,
        description="how it was found: title_marker, repeal_statement, repeal_list, version_group",
    )
    superseded_evidence: str | None = Field(default=None, description="the text that says so, if any")


class DocumentList(BaseModel):
    total: int
    items: list[Document]


class DocumentChunk(BaseModel):
    id: int
    ordinal: int
    heading_path: list[str]
    text: str


class DocumentDetail(Document):
    chunks: list[DocumentChunk]


class NeighbourChunk(BaseModel):
    id: int
    ordinal: int
    heading_path: list[str]
    text: str


class ChunkDetail(BaseModel):
    id: int
    document_id: str
    ordinal: int
    heading_path: list[str]
    section_no: str | None
    text: str
    token_count: int
    char_start: int | None
    char_end: int | None
    document: Document
    prev: NeighbourChunk | None
    next: NeighbourChunk | None


class HealthModels(BaseModel):
    embedding: str
    reranker: str
    llm: str


class AbstainThreshold(BaseModel):
    value: float
    source: Literal["env", "calibrated", "fallback"]


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    documents: int
    chunks: int
    models: HealthModels
    index_built_at: datetime | None
    lexical_backend: str
    llm_provider: str
    llm_available: bool
    abstain_threshold: AbstainThreshold


class EvalRunSummary(BaseModel):
    id: str
    created_at: str | None = None
    label: str | None = None
    n_questions: int | None = None
    configs: list[str]
    fake: bool = Field(default=False, description="true = offline demo on fictional data, not a real result")
    headline: bool = False


class EntityCount(BaseModel):
    entity: str
    documents: int


class EntityList(BaseModel):
    items: list[EntityCount]
    without_entity: int = Field(description="documents with no entity; they pass every entity filter")
