"""Chunker invariants (SPEC §5) on the saved sample pages and on synthetic documents."""

from __future__ import annotations

from pathlib import Path

import pytest

from niyam.ingest.chunker import (
    HARD_MAX_TOKENS,
    MIN_TOKENS,
    MODEL_MAX_TOKENS,
    Chunker,
    entity_in_title,
    title_line,
)
from niyam.ingest.crawl import CatalogEntry
from niyam.ingest.parse import parse_document
from niyam.ingest.tokens import count_tokens
from niyam.types import Block, ParsedDocument

FIX = Path(__file__).parent / "fixtures" / "rbi"
SAMPLES = [
    ("master_direction_13141_kyc_commercial_banks.html", "13141", "master_direction"),
    ("master_direction_13399_credit_risk_SA_tables_images.html", "13399", "master_direction"),
    ("master_direction_11322_old_style_2018.html", "11322", "master_direction"),
    ("notification_13699_kyc_amendment_2026.html", "13699", "notification"),
    ("master_circular_13716.html", "13716", "master_circular"),
    ("faq_61_banker_to_government.html", "61", "faq"),
]


def _doc(name: str, rid: str, st: str) -> ParsedDocument:
    e = CatalogEntry(
        id=f"x-{rid}",
        rbi_id=rid,
        source_type=st,
        url=f"https://www.rbi.org.in/x?id={rid}",
        title="t",
        entity="Commercial Banks",
    )
    r = parse_document((FIX / name).read_text(encoding="utf-8", errors="replace"), e)
    assert r.doc is not None
    return r.doc


@pytest.fixture(scope="module", params=SAMPLES, ids=[s[1] for s in SAMPLES])
def sample(request):
    doc = _doc(*request.param)
    return doc, Chunker().chunk(doc)


def _offsets(doc: ParsedDocument) -> list[int]:
    out, pos = [], 0
    for b in doc.blocks:
        out.append(pos)
        pos += len(b.text) + 2
    return out


def test_size_bounds(sample):
    doc, chunks = sample
    assert chunks
    for c in chunks:
        assert 0 < c.token_count <= HARD_MAX_TOKENS
        assert count_tokens(c.embed_text) <= MODEL_MAX_TOKENS - 2, "embed_text must fit the embedding model"
    small = [c for c in chunks if c.token_count < MIN_TOKENS]
    assert len(small) <= max(2, len(chunks) // 10)


def test_never_crosses_top_level_section(sample):
    doc, chunks = sample
    offs = _offsets(doc)
    boundaries = [
        o
        for o, b in zip(offs, doc.blocks, strict=True)
        if b.kind == "heading" and (b.level == 1 or doc.source_type == "faq")
    ]
    for c in chunks:
        assert not any(c.char_start < o < c.char_end for o in boundaries), (c.ordinal, c.heading_path)
    if any(b.kind == "heading" and b.level == 1 for b in doc.blocks):
        tops = {b.text for b in doc.blocks if b.kind == "heading" and b.level == 1} | {"Footnotes"}
        for c in chunks:
            if c.heading_path:
                assert c.heading_path[0] in tops or doc.source_type == "faq"


def test_no_text_lost(sample):
    doc, chunks = sample
    joined = "\n".join(c.text for c in chunks)
    for b in doc.blocks:
        if b.kind in ("paragraph", "list"):
            probe = b.text[:60]
            assert probe in joined, probe
        elif b.kind == "table":
            for row in b.text.split("\n"):
                assert row[:60] in joined


def test_heading_paths_and_embed_text(sample):
    doc, chunks = sample
    tline = title_line(doc)
    for c in chunks:
        assert c.embed_text.startswith(tline + "\n")
        if c.heading_path:
            assert c.embed_text.startswith(tline + "\n" + " > ".join(c.heading_path) + "\n")
        assert c.embed_text.endswith(c.text)
        assert c.meta["entity"] == "Commercial Banks"
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))


def test_overlap_stays_in_section(sample):
    _, chunks = sample
    for prev, c in zip(chunks, chunks[1:], strict=False):
        if c.meta["overlap_tokens"]:
            # same heading: the previous chunk's (common-prefix) path is a prefix of this one, and the
            # overlapping sentences are the tail of the previous chunk.
            n = min(len(c.heading_path), len(prev.heading_path))
            assert n >= 1 and c.heading_path[:n] == prev.heading_path[:n]
            overlap = next(p for p in c.text.split("\n\n") if p not in c.heading_path + prev.heading_path)
            assert overlap[:80] in prev.text
            assert c.meta["overlap_tokens"] <= 0.15 * 350 + 1


def test_kyc_specifics():
    doc = _doc(*SAMPLES[0])
    chunks = Chunker().chunk(doc)
    defs = [c for c in chunks if c.heading_path == ["Chapter I – Preliminary", "C. Definitions"]]
    assert len(defs) > 3
    with_fn = [c for c in chunks if "1" in c.meta["footnotes"]]
    assert with_fn and "[^1] Inserted with effect from September 18, 2026" in with_fn[0].text
    # the "79. Hiring of Employees ...:" lead-in stays with its sub-clauses
    c79 = next(c for c in chunks if "79. Hiring of Employees" in c.text)
    assert "(1) The bank shall put in place an adequate screening mechanism" in c79.text


def test_faq_one_question_per_chunk():
    doc = _doc(*SAMPLES[5])
    chunks = Chunker().chunk(doc)
    assert len(chunks) == 8
    for c in chunks:
        assert len(c.heading_path) == 1 and c.text.startswith(c.heading_path[0])


def test_tables_whole_when_they_fit():
    doc = _doc(*SAMPLES[1])
    chunks = Chunker().chunk(doc)
    t1 = next(c for c in chunks if "Table 1: Risk weight table for sovereigns" in c.text)
    assert "| Risk weight (%) | 0 | 20 | 50 | 100 | 150 | 100 |" in t1.text
    assert t1.meta["has_table"]


def _synthetic(blocks: list[Block], st: str = "master_direction") -> ParsedDocument:
    return ParsedDocument(
        id="syn",
        source_type=st,
        title="Synthetic Directions, 2026",
        url="https://x",
        blocks=blocks,
        meta={"entity": "NBFCs"},
    )


def test_big_table_split_by_rows_with_header_repeated():
    header = "Table 9: Fees\n| Category | Rate | Notes |\n| --- | --- | --- |"
    rows = [
        f"| Category {i} | {i}.5 per cent | Applies to every account opened under scheme {i} with conditions {i} |"
        for i in range(80)
    ]
    doc = _synthetic(
        [Block("heading", "Chapter I", level=1), Block("table", header + "\n" + "\n".join(rows))]
    )
    chunks = Chunker().chunk(doc)
    assert len(chunks) > 2
    for c in chunks:
        assert c.text.startswith(header)
        assert c.token_count <= HARD_MAX_TOKENS
        assert c.meta["split"] == "table_rows"
    body = "\n".join(c.text for c in chunks)
    assert all(r in body for r in rows)


def test_long_paragraph_split_by_sentences():
    sent = "The regulated entity shall maintain records of every transaction for a period of five years. "
    doc = _synthetic(
        [Block("heading", "Chapter I", level=1), Block("paragraph", "12. " + sent * 60, number="12.")]
    )
    chunks = Chunker().chunk(doc)
    assert len(chunks) >= 3
    assert all(c.token_count <= HARD_MAX_TOKENS for c in chunks)
    assert chunks[0].section_no == "12"
    assert any(c.meta["overlap_tokens"] for c in chunks[1:])


def test_small_siblings_merge_but_not_across_chapters():
    blocks = [Block("heading", "Chapter I", level=1)]
    for k in range(4):
        blocks += [
            Block("heading", f"{k + 1}. Topic {k}", level=2),
            Block("paragraph", f"{k + 1}. Short rule number {k}.", number=f"{k + 1}."),
        ]
    blocks += [
        Block("heading", "Chapter II", level=1),
        Block("paragraph", "5. Another short rule.", number="5."),
    ]
    chunks = Chunker().chunk(_synthetic(blocks))
    assert len(chunks) == 2
    assert chunks[0].heading_path == ["Chapter I"] and "2. Topic 1" in chunks[0].text
    assert chunks[1].heading_path == ["Chapter II"]


def test_entity_in_title():
    assert entity_in_title(
        "Commercial Banks", "Reserve Bank of India (Commercial Banks – KYC) Directions, 2025"
    )
    assert entity_in_title(
        "Urban Co-operative Banks", "Reserve Bank of India (Urban Co-operative Banks - X) Directions"
    )
    assert not entity_in_title("Non-Banking Financial Companies", "Master Direction – Know Your Customer")
    doc = _synthetic([Block("paragraph", "x")])
    assert title_line(doc) == "Synthetic Directions, 2026 [NBFCs]"
