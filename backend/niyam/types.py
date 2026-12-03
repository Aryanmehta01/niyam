"""Plain data shapes shared by ingest, retrieval and evals. Shared: owned by the manager."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

SourceType = Literal["master_direction", "master_circular", "notification", "faq"]
BlockKind = Literal["heading", "paragraph", "list", "table", "footnote"]


@dataclass(slots=True)
class Block:
    kind: BlockKind
    text: str
    level: int = 0  # heading level (1 = top) for kind == "heading"
    number: str | None = None  # paragraph / clause number as printed, e.g. "12.3" or "(iv)"
    anchor: str | None = None


@dataclass(slots=True)
class ParsedDocument:
    id: str
    source_type: SourceType
    title: str
    url: str
    blocks: list[Block]
    rbi_id: str | None = None
    department: str | None = None
    reference_no: str | None = None
    issued_on: date | None = None
    pdf_url: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ChunkRecord:
    document_id: str
    ordinal: int
    heading_path: list[str]
    text: str
    embed_text: str
    token_count: int
    section_no: str | None = None
    char_start: int | None = None
    char_end: int | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Hit:
    """One retrieved chunk as it moves through the pipeline."""

    chunk_id: int
    document_id: str
    title: str
    source_type: str
    department: str | None
    issued_on: date | None
    url: str
    heading_path: list[str]
    text: str
    score: float
    rank: int
    ranks: dict[str, int] = field(default_factory=dict)  # stage name -> rank at that stage
