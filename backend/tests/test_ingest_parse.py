"""Parser tests on the saved rbi.org.in pages (backend/tests/fixtures/rbi/), one per document style."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from niyam.ingest import listings as L
from niyam.ingest.crawl import CatalogEntry
from niyam.ingest.http import cache_key, is_waf_page
from niyam.ingest.parse import IMAGE_MARKER, doc_from_dict, doc_to_dict, parse_document

FIX = Path(__file__).parent / "fixtures" / "rbi"


def _entry(rid: str, source_type: str, entity: str | None = "Commercial Banks") -> CatalogEntry:
    return CatalogEntry(
        id=f"x-{rid}",
        rbi_id=rid,
        source_type=source_type,
        url=f"https://www.rbi.org.in/x?id={rid}",
        title="listing title",
        entity=entity,
    )


def _parse(name: str, rid: str, source_type: str):
    html = (FIX / name).read_text(encoding="utf-8", errors="replace")
    return parse_document(html, _entry(rid, source_type))


@pytest.fixture(scope="module")
def kyc():
    r = _parse("master_direction_13141_kyc_commercial_banks.html", "13141", "master_direction")
    assert r.status == "ok"
    return r.doc


def test_kyc_metadata(kyc):
    assert kyc.title == "Reserve Bank of India (Commercial Banks – Know Your Customer) Directions, 2025"
    assert kyc.reference_no.startswith("RBI/DOR/2025-26/169")
    assert kyc.issued_on == date(2025, 11, 28)
    assert kyc.meta["updated_as_on"] == "2026-11-27"
    assert kyc.department == "Department of Regulation"
    assert kyc.meta["annex_pdfs"] and all(
        u.startswith("https://rbidocs.rbi.org.in/") for u in kyc.meta["annex_pdfs"]
    )


def test_kyc_heading_hierarchy(kyc):
    heads = [(b.level, b.text) for b in kyc.blocks if b.kind == "heading"]
    assert (1, "Chapter I – Preliminary") in heads
    assert (2, "C. Definitions") in heads
    assert (3, "F.1 Enhanced Due Diligence") in heads
    ch1 = next(b for b in kyc.blocks if b.kind == "heading" and b.text.startswith("Chapter I "))
    assert ch1.anchor and ch1.anchor.endswith("#1")


def test_kyc_no_chrome(kyc):
    text = "\n".join(b.text for b in kyc.blocks)
    assert "Previous Versions" not in text
    assert "Table of Contents" not in text
    assert "RBI/DOR/2025-26/169" not in text  # moved to metadata
    assert not any(
        b.kind == "heading" and b.text.startswith("Reserve Bank of India (Commercial") for b in kyc.blocks
    )


def test_kyc_footnotes_and_numbers(kyc):
    fns = [b for b in kyc.blocks if b.kind == "footnote"]
    assert [f.number for f in fns][:3] == ["1", "2", "3"]
    assert fns[0].text.startswith("Inserted with effect from September 18, 2026")
    assert any("[^1]" in b.text for b in kyc.blocks if b.kind == "paragraph")
    nums = [b.number for b in kyc.blocks if b.kind == "paragraph" and b.number]
    assert "1." in nums and "(iv)" in nums and "(a)" in nums


def test_tables_and_images():
    r = _parse("master_direction_13399_credit_risk_SA_tables_images.html", "13399", "master_direction")
    doc = r.doc
    tables = [b for b in doc.blocks if b.kind == "table"]
    assert len(tables) >= 25
    t1 = next(t for t in tables if t.text.startswith("Table 1:"))
    lines = t1.text.split("\n")
    assert lines[1].startswith("| S&P")
    assert any(line.startswith("| ---") for line in lines)
    assert "| Risk weight (%) | 0 | 20 | 50 | 100 | 150 | 100 |" in lines
    assert doc.meta["has_formula_images"] and doc.meta["n_images"] == 8
    assert any(IMAGE_MARKER in b.text for b in doc.blocks)


def test_old_style_covering_letter():
    doc = _parse("master_direction_11322_old_style_2018.html", "11322", "master_direction").doc
    assert doc.meta["has_covering_letter"]
    heads = [(b.level, b.text) for b in doc.blocks if b.kind == "heading"]
    assert heads[0] == (1, "Covering Letter")
    assert (1, "MASTER DIRECTIONS - RELIEF/SAVINGS BONDS") in heads
    assert (2, "A) APPOINTMENT / DELISTING OF BROKERS") in heads
    assert (3, "1. Procedure for enrollment / registration of brokers") in heads
    assert (1, "APPENDIX") in heads


def test_notification_clause_title_is_not_a_section():
    doc = _parse("notification_13699_kyc_amendment_2026.html", "13699", "notification").doc
    assert doc.issued_on == date(2026, 9, 18)
    assert not any(
        b.kind == "heading" for b in doc.blocks
    )  # "3. Short Title" is a clause title in a 1-2-3-4 sequence
    assert any(b.text.startswith("3. Short Title") for b in doc.blocks)


def test_withdrawn_page_is_skipped():
    r = _parse("notification_11667_withdrawn_banner.html", "11667", "notification")
    assert r.status == "withdrawn" and r.doc is None
    assert "Withdrawn with effect" in r.reason


def test_master_circular():
    doc = _parse("master_circular_13716.html", "13716", "master_circular").doc
    assert doc.department == "Financial Inclusion and Development Department"
    assert doc.meta["has_covering_letter"]
    assert (2, "1. Planning Process") in [(b.level, b.text) for b in doc.blocks if b.kind == "heading"]


def test_faq_questions():
    doc = _parse("faq_61_banker_to_government.html", "61", "faq").doc
    qs = [b for b in doc.blocks if b.kind == "heading"]
    assert len(qs) == 8 and all(q.number == str(i) for i, q in enumerate(qs, 1))
    assert qs[2].text == "3. How payment into government account is made?"
    assert doc.meta["updated_as_on"] == "2026-11-16"
    assert not any("Updated as on" in b.text for b in doc.blocks)


def test_roundtrip_dict(kyc):
    again = doc_from_dict(doc_to_dict(kyc))
    assert again.blocks == kyc.blocks and again.issued_on == kyc.issued_on and again.meta == kyc.meta


# ---- listings and HTTP helpers -------------------------------------------------------------
def test_listings():
    md = L.parse_grouped_listing(
        (FIX / "listing_master_directions_default.html").read_text(), r"BS_ViewMasDirections\.aspx\?id=\d+"
    )
    assert len(md) == 367 and len({m["rbi_id"] for m in md}) == 367
    assert all(m["category"] and m["listed_on"] for m in md)
    fema = L.parse_fema_listing((FIX / "listing_master_directions_fema_did432.html").read_text())
    assert len(fema) == 9 and {f["rbi_id"] for f in fema}.isdisjoint({m["rbi_id"] for m in md})
    assert "10204" not in {f["rbi_id"] for f in fema}  # the "(Supersedes ...)" link is not an item
    n = L.parse_grouped_listing(
        (FIX / "listing_notifications_2026_postback.html").read_text(), r"NotificationUser\.aspx\?Id=\d+"
    )
    assert len(n) == 517
    ci = L.parse_circular_index((FIX / "listing_circular_index_2026_postback.html").read_text())
    assert len(ci) == 416 and ci[0]["department"] and ci[0]["issued_on"]
    faqs = L.parse_faq_listing((FIX / "listing_faqs.html").read_text())
    assert len(faqs) == 82 and faqs[0]["listed_on"] is not None


def test_postback_fields():
    f = L.hidden_form_fields((FIX / "listing_notifications_2026_postback.html").read_text())
    assert {"__VIEWSTATE", "__EVENTVALIDATION", "hdnYear", "hdnMonth", "UsrFontCntr$btn"} <= set(f)


def test_cache_key_ignores_viewstate():
    a = cache_key("POST", "https://x/a", {"hdnYear": "2025", "__VIEWSTATE": "abc"})
    b = cache_key("POST", "https://x/a", {"hdnYear": "2025", "__VIEWSTATE": "xyz"})
    c = cache_key("POST", "https://x/a", {"hdnYear": "2024", "__VIEWSTATE": "abc"})
    assert a == b != c


def test_waf_detection():
    page = b"<html><head><title>Unauthorised Access </title></head><body>Support ID: 1</body></html>"
    assert is_waf_page(418, b"")
    assert is_waf_page(200, page)
    assert not is_waf_page(200, b"<html><title>Cyber</title>to prevent Unauthorised Access to systems</html>")


def test_dates():
    assert L.parse_date("28.11.2025") == date(2025, 11, 28)
    assert L.parse_date("Sept 3, 2024") == date(2024, 9, 3)
    assert L.updated_as_on("X Directions (Updated as on May 2, 2026)") == ("X Directions", date(2026, 5, 2))


def _faq_page(table: str) -> str:
    return (
        '<html><body><div id="annual"><div id="example-min"><table class="td"><tr><td>'
        + table
        + "</td></tr></table></div></div></body></html>"
    )


def test_faq_question_response_table():
    html = _faq_page(
        '<table class="tablebg"><tr class="head"><td>Sr. No.</td><td>Question</td><td>Response</td></tr>'
        "<tr><td>1</td><td>What is a payment system?</td><td>A system that enables payment.</td></tr>"
        "<tr><td>2</td><td>Who authorises it?</td><td>The Reserve Bank.</td></tr></table>"
    )
    doc = parse_document(html, _entry("900", "faq")).doc
    assert [(b.kind, b.text) for b in doc.blocks] == [
        ("heading", "1. What is a payment system?"),
        ("paragraph", "A system that enables payment."),
        ("heading", "2. Who authorises it?"),
        ("paragraph", "The Reserve Bank."),
    ]


def test_faq_single_column_query_clarification_table():
    html = _faq_page(
        '<table class="tablebg"><tr class="head"><td>Sr. No.</td><td>FAQ</td></tr>'
        '<tr><td></td><td class="head">A. Classification of loans</td></tr>'
        '<tr><td>1.</td><td><span class="head">Query 1:</span> Can old loans be PSL?<br/><br/>'
        '<span class="head">Clarification:</span> Yes, as per the Directions.</td></tr></table>'
    )
    doc = parse_document(html, _entry("901", "faq")).doc
    heads = [(b.level, b.text) for b in doc.blocks if b.kind == "heading"]
    assert heads == [(1, "A. Classification of loans"), (2, "1. Query 1: Can old loans be PSL?")]
    assert doc.blocks[-1].text == "Clarification: Yes, as per the Directions."


def test_infer_entity_from_title():
    from niyam.ingest.parse import infer_entity

    assert (
        infer_entity(
            "Reserve Bank of India (Urban Co-operative Banks – Know Your Customer) Amendment Directions, 2026"
        )
        == "Urban Co-operative Banks"
    )
    assert (
        infer_entity("Reserve Bank of India (Payment Banks - Know Your Customer) Amendment Directions, 2026")
        == "Payments Banks"
    )
    assert infer_entity("Reserve Bank of India (Domestic Money Transfer) Directions, 2026") is None
    assert infer_entity("Risk Management and Inter-Bank Dealings") is None


def test_annex_and_appendix_open_their_own_scope():
    """mc-12806: right-aligned `p.head` "Annex I" / "Appendix" labels start level-1 sections, and a
    centred title inside an annex nests under it (the appendix table must not inherit the path of the
    section before it)."""
    from niyam.ingest.chunker import Chunker

    doc = _parse("master_circular_12806_annex_appendix.html", "12806", "master_circular").doc
    heads = [(b.level, b.text) for b in doc.blocks if b.kind == "heading"]
    assert (1, "Annex I") in heads and (1, "Annex II") in heads and (1, "Appendix") in heads
    i = heads.index((1, "Annex II"))
    assert heads[i + 1] == (2, "Interest Subvention Scheme for Women SHGs")
    chunks = Chunker().chunk(doc)
    appendix = [c for c in chunks if "RPCD.GSSD.CO.NO.81/09.01.03/2012-13" in c.text]
    assert appendix and all(c.heading_path == ["Appendix"] for c in appendix)


def test_faq_department_from_listing_category():
    fx = next(p.name for p in FIX.glob("faq_*.html"))
    html = (FIX / fx).read_text(encoding="utf-8", errors="replace")
    r = parse_document(html, _entry("61", "faq", entity="Foreign Exchange Management"))
    assert r.doc.department == "Foreign Exchange Department"
    assert r.doc.meta["department_source"] == "faq_category"
    r = parse_document(html, _entry("61", "faq", entity="Commercial Banking"))  # ambiguous category
    assert r.doc.department is None


def test_rowless_layout_table_is_walked_as_container():
    """lxml can leave a page-wrapping `table.td` with no rows of its own (md-11200); its text must survive."""
    html = (
        '<html><body><table><tr class="tablecontent2"><td><table class="td">'
        "<p>RBI/2025-26/1</p><p>1. Introduction</p><p>The body text of the direction must not be lost.</p>"
        "</table></td></tr></table></body></html>"
    )
    r = parse_document(html, _entry("1", "master_direction"))
    assert r.status == "ok"
    assert any("must not be lost" in b.text for b in r.doc.blocks)
