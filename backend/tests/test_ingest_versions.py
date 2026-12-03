"""versions.py: which documents are superseded. Synthetic documents; no DB."""

from __future__ import annotations

from datetime import date
from typing import Any

from niyam.ingest.versions import decide, norm_title, subject

TODAY = date(2026, 12, 3)


def doc(
    id: str,
    title: str,
    issued: str,
    source_type: str = "notification",
    entity: str | None = None,
    ref: str | None = None,
    blocks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": id,
        "title": title,
        "source_type": source_type,
        "issued_on": issued,
        "reference_no": ref,
        "meta": {"entity": entity},
        "blocks": blocks or [],
    }


def p(text: str, kind: str = "paragraph") -> dict[str, Any]:
    return {"kind": kind, "text": text, "level": None}


def h(text: str, level: int = 1) -> dict[str, Any]:
    return {"kind": "heading", "text": text, "level": level}


def run(docs: list[dict[str, Any]], today: date = TODAY) -> dict[str, dict[str, Any]]:
    infos = [{k: v for k, v in d.items() if k != "blocks"} for d in docs]
    meta, _ = decide(infos, iter(docs), today)
    return meta


def test_normalisation():
    assert norm_title("Master Circular – Credit Facilities to SCs & STs") == norm_title(
        "Master Circular - Credit facilities to SCs and STs"
    )
    assert norm_title("Directions, 2016") != norm_title("Directions, 2025")
    assert subject("Master Circular – Lead Bank Scheme") == "lead bank scheme"


def test_master_circular_versions_across_source_types():
    t = "Master Circular - Credit facilities to Scheduled Castes (SCs) & Scheduled Tribes (STs)"
    fid = "Financial Inclusion and Development"
    meta = run(
        [
            doc("n-1", t, "2023-04-01"),
            doc("n-2", t, "2024-04-16"),
            doc("mc-3", t, "2025-04-01", "master_circular", fid),
            doc("mc-4", t.replace("facilities", "Facilities"), "2026-10-01", "master_circular", fid),
        ]
    )
    for old in ("n-1", "n-2", "mc-3"):
        assert meta[old]["superseded_by"] == "mc-4"
        assert meta[old]["superseded_source"] == "version_group"
    assert "superseded_by" not in meta["mc-4"]
    assert meta["mc-4"]["version_group"] == meta["n-1"]["version_group"]
    assert meta["n-1"]["document_kind"] == "master_circular"


def test_consolidated_md_not_superseded_by_newer_notification_copy():
    t = "Master Direction - Reserve Bank of India (Access Criteria for NDS-OM) Directions, 2025"
    meta = run(
        [doc("md-1", t, "2025-02-07", "master_direction", "Financial Market"), doc("n-2", t, "2026-04-27")]
    )
    assert "superseded_by" not in meta.get("md-1", {})
    assert "superseded_by" not in meta.get("n-2", {})


def test_different_entities_and_ordinary_titles_are_not_versions():
    t = "Master Direction - Know Your Customer Directions"
    meta = run(
        [
            doc("md-1", t, "2023-01-01", "master_direction", "Commercial Banks"),
            doc("md-2", t, "2025-01-01", "master_direction", "Small Finance Banks"),
            doc("n-3", "Formation of new district in the State of Assam", "2024-02-20"),
            doc("n-4", "Formation of new district in the State of Assam", "2024-04-18"),
        ]
    )
    assert not any("superseded_by" in v for v in meta.values())


def test_rate_change_notices():
    t = "Liquidity Adjustment Facility - Change in rates"
    meta = run([doc("n-1", t, "2025-02-07"), doc("n-2", t, "2025-04-09"), doc("n-3", t, "2026-10-07")])
    assert meta["n-1"]["superseded_by"] == meta["n-2"]["superseded_by"] == "n-3"
    assert meta["n-1"]["version_rule"] == "rate_change"


OLD = doc(
    "md-old",
    "Master Direction - Reserve Bank of India (Internal Ombudsman for Regulated Entities) Directions, 2023",
    "2023-12-29",
    "master_direction",
    "Others",
    ref="RBI/CEPD/2023-24/108; CEPD.PRD.No.S1228/13.01.019/2023-24",
)


def test_repeal_statement_by_title_and_date():
    new = doc(
        "md-new",
        "Reserve Bank of India (Commercial Banks - Internal Ombudsman) Directions, 2026",
        "2026-01-14",
        "master_direction",
        blocks=[
            h("Repeal Provisions"),
            p(
                "(1) With the issue of these Directions, the Master Direction - Reserve Bank of India (Internal "
                "Ombudsman for Regulated Entities) Directions, 2023 dated December 29, 2023 issued by the "
                "Reserve Bank stands repealed."
            ),
        ],
    )
    meta = run([OLD, new])
    assert meta["md-old"]["superseded_by"] == "md-new"
    assert meta["md-old"]["superseded_source"] == "repeal_statement"
    assert "stands repealed" in meta["md-old"]["superseded_evidence"]


def test_repeal_list_by_reference_number_and_exclusions():
    list_table = (
        "| No | Circular No. | Date | Subject | Rationale |\n| --- | --- | --- | --- | --- |\n"
        "| 1. | CEPD.PRD.No.S1228/13.01.019/2023-24 | December 29, 2023 | Internal Ombudsman | Obsolete |"
    )
    repeals = doc(
        "n-rep",
        "Withdrawal of circulars",
        "2026-03-01",
        blocks=[h("Annex - List of circulars repealed"), p(list_table, "table")],
    )
    consolidated = doc(
        "n-cons",
        "Something",
        "2026-03-01",
        blocks=[h("List of circulars consolidated"), p(list_table, "table")],
    )
    assert run([OLD, repeals])["md-old"]["superseded_source"] == "repeal_list"
    assert "superseded_by" not in run([OLD, consolidated]).get("md-old", {})


def test_not_evidence_vide_paragraph_rationale_footnote():
    cites = "CEPD.PRD.No.S1228/13.01.019/2023-24 dated December 29, 2023"
    cases = [
        [p(f"The existing guidelines stand repealed, as communicated vide circular {cites}.")],
        [p(f"Paragraph 4 of the circular {cites} stands superseded.")],
        [
            h("List of circulars withdrawn"),
            p(
                "| No | Circular No. | Rationale for withdrawal |\n| --- | --- | --- |\n"
                f"| 1. | X.1/2/1990-91 | Instructions are reflected in circular {cites} |",
                "table",
            ),
        ],
        [h("List of circulars withdrawn"), p(f"Charges as permitted in {cites};", "footnote")],
    ]
    for blocks in cases:
        meta = run([OLD, doc("n-x", "Some circular", "2026-03-01", blocks=blocks)])
        assert "superseded_by" not in meta.get("md-old", {}), blocks


def test_future_repeal_is_pending():
    new = doc(
        "n-rep",
        "Repeal Directions, 2026",
        "2026-04-27",
        blocks=[
            p(
                "The Reserve Bank hereby repeals the Directions (CEPD.PRD.No.S1228/13.01.019/2023-24) issued on "
                "December 29, 2023, with effect from April 01, 2027."
            )
        ],
    )
    meta = run([OLD, new])
    assert "superseded_by" not in meta["md-old"]
    assert meta["md-old"]["pending_superseded_by"][0] == {
        "by": "n-rep",
        "from": "2027-04-01",
        "evidence": meta["md-old"]["pending_superseded_by"][0]["evidence"],
    }
    assert run([OLD, new], today=date(2027, 4, 1))["md-old"]["superseded_by"] == "n-rep"


def test_supersede_all_earlier_instructions_on_the_subject():
    mc = doc("mc-1", "Master Circular – Lead Bank Scheme", "2025-04-01", "master_circular")
    other = doc("n-2", "Formation of new district – Assignment of Lead Bank Responsibility", "2025-05-01")
    new = doc(
        "n-3",
        "Lead Bank Scheme",
        "2026-06-19",
        blocks=[
            p(
                "The revised guidelines are enclosed. These supersede all earlier instructions issued on the subject."
            )
        ],
    )
    meta = run([mc, other, new])
    assert meta["mc-1"]["superseded_by"] == "n-3"
    assert "superseded_by" not in meta.get("n-2", {})


def test_title_markers():
    old = doc(
        "md-1", "Master Directions – Priority Sector Lending (PSL) – Targets and Classification", "2020-09-04"
    )
    old["title"] += " [superseded by Master Directions - Reserve Bank of India (PSL) Directions, 2025 ]"
    new = doc("md-2", "Master Directions - Reserve Bank of India (PSL) Directions, 2025", "2025-03-24")
    meta = run([old, new])
    assert meta["md-1"]["superseded_by"] == "md-2"
    assert meta["md-1"]["superseded_source"] == "title_marker"
