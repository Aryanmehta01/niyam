"""Enumerate the corpus from the listing pages and fetch every detail page (politely, cached).

Writes ``data/processed/catalog.jsonl`` (one line per candidate document, including the excluded
ones with the reason) and ``data/processed/crawl_report.json``.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from rich.console import Console

from . import listings as L
from .http import PoliteClient, Response, WafBlocked

console = Console(stderr=True)
S = L.BASE

MD_LIST = S + "BS_ViewMasterDirections.aspx"
FEMA_DIDS = (432, 433, 434)
NOTIF_LIST = S + "NotificationUser.aspx"
INDEX_LIST = S + "BS_CircularIndexDisplay.aspx"
MC_LIST = S + "BS_ViewMasterCirculardetails.aspx"
FAQ_LIST = S + "FAQDisplay.aspx"
WITHDRAWN_LIST = S + "NotificationUserWithdrawnCircular.aspx"
STANDALONE_LIST = S + "BS_ViewListofstandalonecirculars.aspx"

DETAIL_URL = {
    "master_direction": S + "BS_ViewMasDirections.aspx?id={id}",
    "notification": S + "NotificationUser.aspx?Id={id}&Mode=0",
    "master_circular": S + "BS_ViewMasCirculardetails.aspx?id={id}",
    "faq": S + "FAQDisplay.aspx?Id={id}",
}
PREFIX = {"master_direction": "md", "notification": "n", "master_circular": "mc", "faq": "faq"}

NOTIFICATION_YEARS = (2023, 2024, 2025, 2026)
MC_FISCAL_YEARS = (2026, 2027)  # financial-year end (Apr-Mar)

AMENDMENT_RE = re.compile(r"\bamendments?\b", re.I)
NOTICE_RE = re.compile(
    r"\bauctions?\b|\bUNSC\b|\bUAPA\b|Security Council|Unlawful Activities|\bterroris[tm]|sanctions list|\b1267\b|\b1988\b Sanctions",
    re.I,
)


@dataclass
class CatalogEntry:
    id: str
    rbi_id: str
    source_type: str
    url: str
    title: str
    listed_on: str | None = None
    entity: str | None = None
    entities: list[str] = field(default_factory=list)
    pdf_url: str | None = None
    pdf_size: str | None = None
    updated_as_on: str | None = None
    origins: list[str] = field(default_factory=list)
    index: dict[str, Any] | None = None
    standalone: dict[str, Any] | None = None
    legacy: bool = False
    excluded: str | None = None

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, default=str)

    @staticmethod
    def from_json(line: str) -> CatalogEntry:
        return CatalogEntry(**json.loads(line))


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def catalog_path(processed: Path) -> Path:
    return processed / "catalog.jsonl"


def load_catalog(processed: Path, *, include_excluded: bool = False) -> list[CatalogEntry]:
    path = catalog_path(processed)
    if not path.exists():
        return []
    entries = [CatalogEntry.from_json(line) for line in path.read_text().splitlines() if line.strip()]
    return entries if include_excluded else [e for e in entries if e.excluded is None]


# ---- listing fetchers ------------------------------------------------------------------------
def _get(client: PoliteClient, url: str, refresh: bool) -> Response:
    r = client.fetch(url, refresh=refresh)
    if r.status != 200:
        raise RuntimeError(f"listing {url} returned HTTP {r.status}")
    return r


def _postback(client: PoliteClient, url: str, year: int, refresh: bool, month: int | None = 0) -> str:
    """The ASP.NET year filter: copy the form fields of the GET, set hdnYear (+hdnMonth), POST."""
    base = _get(client, url, refresh)
    fields = L.hidden_form_fields(base.text)
    fields["hdnYear"] = str(year)
    if "hdnMonth" in fields and month is not None:
        fields["hdnMonth"] = str(month)
    r = client.fetch(url, method="POST", data=fields, referer=url, refresh=refresh)
    if r.status != 200:
        raise RuntimeError(f"postback {url} year={year} returned HTTP {r.status}")
    return r.text


def enumerate_corpus(
    client: PoliteClient,
    *,
    include_amendments: bool = False,
    include_notices: bool = False,
    refresh_listings: bool = False,
    notification_years: tuple[int, ...] = NOTIFICATION_YEARS,
) -> tuple[list[CatalogEntry], dict[str, Any]]:
    rl = refresh_listings
    report: dict[str, Any] = {"listings": {}}
    entries: dict[str, CatalogEntry] = {}  # keyed by doc id
    taken_numeric: dict[str, str] = {}  # rbi_id -> doc id, for the shared id space (md / n / mc)

    def add(entry: CatalogEntry) -> CatalogEntry:
        entries[entry.id] = entry
        if entry.source_type != "faq":
            taken_numeric.setdefault(entry.rbi_id, entry.id)
        return entry

    # 1. Master Directions: default list + the FEMA department pages (different layout).
    md_rows = L.parse_grouped_listing(_get(client, MD_LIST, rl).text, r"BS_ViewMasDirections\.aspx\?id=\d+")
    report["listings"]["md_default"] = len(md_rows)
    for dept_id in FEMA_DIDS:
        rows = L.parse_fema_listing(_get(client, f"{MD_LIST}?did={dept_id}", rl).text)
        report["listings"][f"md_fema_did{dept_id}"] = len(rows)
        for r in rows:
            r["origin"] = f"md_fema_did{dept_id}"
            r["department"] = "Foreign Exchange Department"
        md_rows += rows
    for r in md_rows:
        did = f"md-{r['rbi_id']}"
        title, upd = L.updated_as_on(r["title"])
        upd = r.get("updated_as_on") or upd
        e = entries.get(did)
        if e is None:
            e = add(
                CatalogEntry(
                    id=did,
                    rbi_id=r["rbi_id"],
                    source_type="master_direction",
                    url=DETAIL_URL["master_direction"].format(id=r["rbi_id"]),
                    title=title,
                    listed_on=_iso(r["listed_on"]),
                    entity=r["category"],
                    pdf_url=r["pdf_url"],
                    pdf_size=r["pdf_size"],
                    updated_as_on=_iso(upd),
                )
            )
        if r["category"] and r["category"] not in e.entities:
            e.entities.append(r["category"])
        origin = r.get("origin", "md_default")
        if origin not in e.origins:
            e.origins.append(origin)

    # 2. Master Circulars, FY2026-FY2027 (legacy: superseded in large part by the Directions).
    for fy in MC_FISCAL_YEARS:
        rows = L.parse_grouped_listing(
            _postback(client, MC_LIST, fy, rl, month=None), r"BS_ViewMasCirculardetails\.aspx\?id=\d+"
        )
        report["listings"][f"master_circulars_fy{fy}"] = len(rows)
        for r in rows:
            if r["rbi_id"] in taken_numeric:
                existing = entries[taken_numeric[r["rbi_id"]]]
                if f"master_circulars_fy{fy}" not in existing.origins:
                    existing.origins.append(f"master_circulars_fy{fy}")
                continue
            e = add(
                CatalogEntry(
                    id=f"mc-{r['rbi_id']}",
                    rbi_id=r["rbi_id"],
                    source_type="master_circular",
                    url=DETAIL_URL["master_circular"].format(id=r["rbi_id"]),
                    title=r["title"],
                    listed_on=_iso(r["listed_on"]),
                    entity=r["category"],
                    entities=[r["category"]] if r["category"] else [],
                    pdf_url=r["pdf_url"],
                    pdf_size=r["pdf_size"],
                    origins=[f"master_circulars_fy{fy}"],
                    legacy=True,
                )
            )
            e.title, upd = L.updated_as_on(e.title)
            e.updated_as_on = _iso(upd)

    # 3. Notifications by calendar year (postback), minus ids that are Master Directions.
    for year in notification_years:
        rows = L.parse_grouped_listing(
            _postback(client, NOTIF_LIST, year, rl), r"NotificationUser\.aspx\?Id=\d+"
        )
        report["listings"][f"notifications_{year}"] = len(rows)
        for r in rows:
            if r["rbi_id"] in taken_numeric:
                existing = entries[taken_numeric[r["rbi_id"]]]
                if f"notifications_{year}" not in existing.origins:
                    existing.origins.append(f"notifications_{year}")
                continue
            title = r["title"]
            excluded = None
            if NOTICE_RE.search(title) and not include_notices:
                excluded = "notice (auction / UNSC / UAPA)"
            elif AMENDMENT_RE.search(title) and not include_amendments:
                excluded = "amendment direction"
            add(
                CatalogEntry(
                    id=f"n-{r['rbi_id']}",
                    rbi_id=r["rbi_id"],
                    source_type="notification",
                    url=DETAIL_URL["notification"].format(id=r["rbi_id"]),
                    title=title,
                    listed_on=_iso(r["listed_on"]),
                    pdf_url=r["pdf_url"],
                    pdf_size=r["pdf_size"],
                    origins=[f"notifications_{year}"],
                    excluded=excluded,
                )
            )

    # 4. RBI's list of standalone circulars still in force (Department of Regulation).
    sa_rows = L.parse_standalone_list(_get(client, STANDALONE_LIST, rl).text)
    report["listings"]["standalone_rows_linked"] = len(sa_rows)
    for r in sa_rows:
        sa_meta = {
            "circular_number": r["circular_number"],
            "title": r["title"],
            "listed_on": _iso(r["listed_on"]),
        }
        if r["rbi_id"] in taken_numeric:
            existing = entries[taken_numeric[r["rbi_id"]]]
            existing.standalone = existing.standalone or sa_meta
            if "standalone" not in existing.origins:
                existing.origins.append("standalone")
            # RBI lists it as in force on its own: keep it even if it is an amendment.
            if existing.excluded == "amendment direction":
                existing.excluded = None
            continue
        if r["kind"] != "notification":
            report.setdefault("standalone_skipped_kinds", Counter())[r["kind"]] += 1
            continue
        add(
            CatalogEntry(
                id=f"n-{r['rbi_id']}",
                rbi_id=r["rbi_id"],
                source_type="notification",
                url=DETAIL_URL["notification"].format(id=r["rbi_id"]),
                title=r["title"],
                listed_on=_iso(r["listed_on"]),
                origins=["standalone"],
                standalone=sa_meta,
                excluded="notice (auction / UNSC / UAPA)"
                if NOTICE_RE.search(r["title"]) and not include_notices
                else None,
            )
        )

    # 5. FAQs (own id space).
    faq_rows = L.parse_faq_listing(_get(client, FAQ_LIST, rl).text)
    report["listings"]["faqs"] = len(faq_rows)
    for r in faq_rows:
        did = f"faq-{r['rbi_id']}"
        if did in entries:
            if r["category"] and r["category"] not in entries[did].entities:
                entries[did].entities.append(r["category"])
            continue
        add(
            CatalogEntry(
                id=did,
                rbi_id=r["rbi_id"],
                source_type="faq",
                url=DETAIL_URL["faq"].format(id=r["rbi_id"]),
                title=r["title"],
                listed_on=_iso(r["listed_on"]),
                entity=r["category"],
                entities=[r["category"]] if r["category"] else [],
                pdf_url=r["pdf_url"],
                pdf_size=r["pdf_size"],
                origins=["faqs"],
            )
        )

    # 6. Withdrawn list: a blacklist over the shared numeric id space.
    withdrawn = L.parse_withdrawn_ids(_get(client, WITHDRAWN_LIST, rl).text)
    report["listings"]["withdrawn_ids"] = len(withdrawn)
    for e in entries.values():
        if e.source_type != "faq" and e.rbi_id in withdrawn and e.excluded is None:
            e.excluded = "in withdrawn list"

    # 7. Circular Index metadata (reference numbers, department, meant for), left-joined by id.
    years = set(notification_years)
    for e in entries.values():
        if e.source_type != "faq" and e.listed_on:
            years.add(int(e.listed_on[:4]))
    index: dict[str, dict[str, Any]] = {}
    for year in sorted(years, reverse=True):
        try:
            rows = L.parse_circular_index(_postback(client, INDEX_LIST, year, rl))
        except RuntimeError as exc:
            console.print(f"[yellow]circular index {year}: {exc}")
            continue
        report["listings"][f"circular_index_{year}"] = len(rows)
        for r in rows:
            index.setdefault(r["rbi_id"], r)
    joined = 0
    for e in entries.values():
        if e.source_type == "faq":
            continue
        irow = index.get(e.rbi_id)
        if irow:
            e.index = {k: (_iso(v) if isinstance(v, date) else v) for k, v in irow.items() if k != "rbi_id"}
            joined += 1
    report["index_joined"] = joined

    out = sorted(entries.values(), key=lambda e: (e.source_type, int(e.rbi_id)))
    report["candidates"] = len(out)
    report["included_by_type"] = dict(Counter(e.source_type for e in out if e.excluded is None))
    report["excluded_by_reason"] = dict(Counter(e.excluded for e in out if e.excluded))
    report["excluded_by_type_reason"] = {
        f"{k[0]}: {k[1]}": v
        for k, v in Counter((e.source_type, e.excluded) for e in out if e.excluded).items()
    }
    if "standalone_skipped_kinds" in report:
        report["standalone_skipped_kinds"] = dict(report["standalone_skipped_kinds"])
    return out, report


def stratified(entries: list[CatalogEntry], limit: int | None) -> list[CatalogEntry]:
    """Round-robin across source types so `--limit 30` samples every document style."""
    if not limit or limit >= len(entries):
        return entries
    by_type: dict[str, list[CatalogEntry]] = defaultdict(list)
    for e in entries:
        by_type[e.source_type].append(e)
    # newest first within a type: the current consolidated directions are the interesting ones,
    # but keep the oldest one of each type too so legacy layouts get exercised.
    queues = []
    for t in sorted(by_type):
        items = sorted(by_type[t], key=lambda e: int(e.rbi_id), reverse=True)
        if len(items) > 2:
            items = [items[0], items[-1], *items[1:-1]]
        queues.append(items)
    out: list[CatalogEntry] = []
    i = 0
    while len(out) < limit and any(queues):
        q = queues[i % len(queues)]
        if q:
            out.append(q.pop(0))
        i += 1
    return out


def fetch_details(
    client: PoliteClient, entries: list[CatalogEntry], *, progress_every: int = 25
) -> dict[str, Any]:
    """Fetch every detail page not yet cached. Stops on a WAF block (re-run to resume)."""
    todo = [e for e in entries if not client.is_cached("GET", e.url)]
    console.print(
        f"detail pages: {len(entries)} in scope, {len(entries) - len(todo)} cached, {len(todo)} to fetch "
        f"(~{len(todo) * 1.25 / 60:.0f} min at 1 req/s)"
    )
    failures: dict[str, str] = {}
    started = time.monotonic()
    for i, e in enumerate(todo, 1):
        try:
            r = client.fetch(e.url)
        except WafBlocked:
            raise
        except Exception as exc:  # network errors after retries: record and move on
            failures[e.id] = f"{type(exc).__name__}: {exc}"
            continue
        if r.status != 200:
            failures[e.id] = f"HTTP {r.status}"
        if i % progress_every == 0 or i == len(todo):
            el = time.monotonic() - started
            console.print(
                f"  fetched {i}/{len(todo)} in {el:.0f}s ({client.bytes_on_wire / 1e6:.1f} MB on the wire)"
            )
    return {
        "fetched": len(todo) - len(failures),
        "failures": failures,
        "seconds": round(time.monotonic() - started, 1),
    }
