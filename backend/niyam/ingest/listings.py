"""Parsers for the rbi.org.in listing pages (pure functions over HTML; no network).

Every parser returns plain dicts so the results can be written straight to the catalog.
Selectors and layouts are documented in docs/RECON.md.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from bs4 import BeautifulSoup, Tag

BASE = "https://www.rbi.org.in/Scripts/"

_ID_RE = re.compile(r"[?&]id=(\d+)", re.I)
_MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec|January|February|March|April|June|July|August|September|October|November|December"
_DATE_RE = re.compile(rf"^\s*({_MONTHS})\.?\s+\d{{1,2}}\s*,?\s*\d{{4}}\s*$", re.I)
_UPDATED_RE = re.compile(r"\(\s*updated\s+as\s+on\s+([^)]*?)\s*\)", re.I)


def soup_of(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def attr(tag: Tag, name: str, default: str = "") -> str:
    """An HTML attribute as a plain string ('' when absent; multi-valued attributes joined by spaces)."""
    value = tag.get(name)
    if value is None:
        return default
    return value if isinstance(value, str) else " ".join(value)


def classes(tag: Tag) -> list[str]:
    value = tag.get("class")
    if value is None:
        return []
    return value.split() if isinstance(value, str) else list(value)


def clean(text: str | None) -> str:
    if not text:
        return ""
    text = text.replace("\xa0", " ").replace("​", "").replace("﻿", "")
    return re.sub(r"\s+", " ", text).strip()


def parse_date(text: str | None) -> date | None:
    """Parse the date formats the site uses: 'Nov 28, 2025', 'November 28, 2025', '28.11.2025'."""
    t = clean(text).replace("Sept ", "Sep ").rstrip(".")
    if not t:
        return None
    m = re.search(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", t)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    m = re.search(rf"\b({_MONTHS})\.?\s+(\d{{1,2}})\s*,?\s*(\d{{4}})\b", t, re.I)
    if m:
        try:
            return date(int(m.group(3)), _MONTH_NO[m.group(1)[:3].lower()], int(m.group(2)))
        except ValueError:
            return None
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTHS})\.?,?\s+(\d{{4}})\b", t, re.I)
    if m:
        try:
            return date(int(m.group(3)), _MONTH_NO[m.group(2)[:3].lower()], int(m.group(1)))
        except ValueError:
            return None
    return None


_MONTH_NO = {
    m: i
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1
    )
}


def is_date_text(text: str) -> bool:
    return bool(_DATE_RE.match(clean(text)))


def id_from_href(href: str | None) -> str | None:
    if not href:
        return None
    m = _ID_RE.search(href)
    return m.group(1) if m else None


def absolute(href: str) -> str:
    href = href.strip()
    if href.startswith("http://"):
        href = "https://" + href[len("http://") :]
    if href.startswith("https://") or href.startswith("//"):
        return href if not href.startswith("//") else "https:" + href
    return BASE + href.lstrip("./")


def updated_as_on(title: str) -> tuple[str, date | None]:
    """Split '… (Updated as on November 27, 2026)' into (title without the suffix, date)."""
    m = _UPDATED_RE.search(title)
    if not m:
        return clean(title), None
    stripped = clean(_UPDATED_RE.sub("", title))
    return stripped.rstrip(" -–"), parse_date(m.group(1))


def hidden_form_fields(html: str) -> dict[str, str]:
    """All inputs of the ASP.NET form needed for a postback, with the hidden submit button."""
    s = soup_of(html)
    form = s.find("form")
    fields: dict[str, str] = {}
    if form is None:
        return fields
    for inp in form.find_all("input"):
        name = attr(inp, "name")
        if not name:
            continue
        typ = (attr(inp, "type") or "text").lower()
        if typ in ("hidden", "text"):
            fields[name] = attr(inp, "value", "")
    btn = s.find(id="btn")
    if btn is not None and attr(btn, "name"):
        fields[attr(btn, "name")] = attr(btn, "value", "")
    return fields


def _own_cells(tr: Tag) -> list[Tag]:
    return [c for c in tr.find_all(["td", "th"], recursive=False)]


def _pdf_in(tag: Tag) -> tuple[str | None, str | None]:
    a = tag.select_one('a[id^="APDF_"]') or tag.find("a", href=re.compile(r"\.pdf$", re.I))
    if a is None or not attr(a, "href"):
        return None, None
    size = tag.select_one('span[id^="SPDF_"]')
    return absolute(attr(a, "href")), clean(size.get_text()) if size else None


def parse_grouped_listing(html: str, link_re: str) -> list[dict[str, Any]]:
    """Default Master Direction, Master Circular and Notification listings.

    Rows are a `td.tableheader` category row (optional), a `td.tableheader` date row, then item rows
    with `a.link2` and an optional PDF link. Returns one dict per (item, category) occurrence.
    """
    s = soup_of(html)
    pat = re.compile(link_re, re.I)
    out: list[dict[str, Any]] = []
    category: str | None = None
    current_date: date | None = None
    for tr in s.find_all("tr"):
        cells = _own_cells(tr)
        if not cells:
            continue
        if "tableheader" in (cells[0].get("class") or []) and len(cells) == 1:
            text = clean(cells[0].get_text(" "))
            if not text:
                continue
            if is_date_text(text):
                current_date = parse_date(text)
            else:
                category = text
            continue
        link = None
        for a in cells[0].find_all("a", href=pat):
            if clean(a.get_text()):
                link = a
                break
        if link is None:
            continue
        rid = id_from_href(attr(link, "href"))
        if rid is None:
            continue
        pdf_url, pdf_size = _pdf_in(tr)
        out.append(
            {
                "rbi_id": rid,
                "title": clean(link.get_text(" ")),
                "listed_on": current_date,
                "category": category,
                "pdf_url": pdf_url,
                "pdf_size": pdf_size,
            }
        )
    return out


def parse_fema_listing(html: str) -> list[dict[str, Any]]:
    """`BS_ViewMasterDirections.aspx?did=432/433/434`: Name | Dated | Updated as on, grouped by category."""
    s = soup_of(html)
    pat = re.compile(r"BS_ViewMasDirections\.aspx\?id=\d+", re.I)
    out: list[dict[str, Any]] = []
    category: str | None = None
    for tr in s.find_all("tr"):
        cells = _own_cells(tr)
        if not cells:
            continue
        if "tableheader" in (cells[0].get("class") or []) and len(cells) == 1:
            text = clean(cells[0].get_text(" "))
            if text and not is_date_text(text):
                category = text
            continue
        if len(cells) < 2:
            continue
        link = next((a for a in cells[0].find_all("a", href=pat) if clean(a.get_text())), None)
        if link is None:
            continue
        rid = id_from_href(attr(link, "href"))
        dated = parse_date(cells[1].get_text()) if len(cells) > 1 else None
        upd = parse_date(cells[2].get_text()) if len(cells) > 2 else None
        out.append(
            {
                "rbi_id": rid,
                "title": clean(link.get_text(" ")),
                "listed_on": dated,
                "updated_as_on": upd,
                "category": category,
                "pdf_url": None,
                "pdf_size": None,
            }
        )
    return out


def parse_faq_listing(html: str) -> list[dict[str, Any]]:
    s = soup_of(html)
    pat = re.compile(r"FAQDisplay\.aspx\?Id=\d+", re.I)
    out: list[dict[str, Any]] = []
    category: str | None = None
    for tr in s.find_all("tr"):
        cells = _own_cells(tr)
        if not cells:
            continue
        if "tableheader" in (cells[0].get("class") or []) and len(cells) == 1:
            text = clean(cells[0].get_text(" "))
            if text and not is_date_text(text):
                category = text
            continue
        link = cells[0].find("a", href=pat)
        if link is None:
            continue
        b = link.find("b")
        listed = parse_date(b.get_text()) if b else None
        if b:
            b.extract()
        pdf_url, pdf_size = _pdf_in(tr)
        out.append(
            {
                "rbi_id": id_from_href(attr(link, "href")),
                "title": clean(link.get_text(" ")),
                "listed_on": listed,
                "category": category,
                "pdf_url": pdf_url,
                "pdf_size": pdf_size,
            }
        )
    return out


def parse_circular_index(html: str) -> list[dict[str, Any]]:
    """Circular Number | Date Of Issue | Department | Subject | Meant For."""
    s = soup_of(html)
    pat = re.compile(r"BS_CircularIndexDisplay\.aspx\?Id=\d+", re.I)
    out: list[dict[str, Any]] = []
    for tr in s.find_all("tr"):
        cells = _own_cells(tr)
        if len(cells) < 5:
            continue
        link = cells[0].find("a", href=pat)
        if link is None:
            continue
        numbers = [clean(x) for x in link.get_text("\n").split("\n") if clean(x)]
        out.append(
            {
                "rbi_id": id_from_href(attr(link, "href")),
                "circular_numbers": numbers,
                "issued_on": parse_date(cells[1].get_text()),
                "department": clean(cells[2].get_text(" ")) or None,
                "subject": clean(cells[3].get_text(" ")) or None,
                "meant_for": clean(cells[4].get_text(" ")) or None,
            }
        )
    return out


def parse_standalone_list(html: str) -> list[dict[str, Any]]:
    """RBI's list of standalone circulars: S.No | Circular Number (linked) | Title | Date."""
    s = soup_of(html)
    out: list[dict[str, Any]] = []
    for tr in s.find_all("tr"):
        cells = _own_cells(tr)
        if len(cells) < 4:
            continue
        a = cells[1].find("a", href=True)
        if a is None:
            continue
        href = attr(a, "href").strip()
        rid = id_from_href(href)
        if rid is None:
            continue
        low = href.lower()
        if "notificationuser.aspx" in low:
            kind = "notification"
        elif "bs_viewmasdirections.aspx" in low:
            kind = "master_direction"
        elif "bs_viewmascirculardetails.aspx" in low:
            kind = "master_circular"
        else:
            kind = "other:" + re.sub(r".*/", "", low.split("?")[0])
        out.append(
            {
                "rbi_id": rid,
                "kind": kind,
                "href": absolute(href),
                "circular_number": clean(a.get_text(" ")),
                "title": clean(cells[2].get_text(" ")),
                "listed_on": parse_date(cells[3].get_text()),
            }
        )
    return out


def parse_withdrawn_ids(html: str) -> set[str]:
    """Ids of every Notification / Master Direction / Master Circular linked from the withdrawn list."""
    s = soup_of(html)
    pat = re.compile(
        r"(NotificationUser|BS_ViewMasCirculardetails|BS_ViewMasDirections|BS_CircularIndexDisplay)\.aspx\?id=\d+",
        re.I,
    )
    return {rid for a in s.find_all("a", href=pat) if (rid := id_from_href(attr(a, "href")))}
