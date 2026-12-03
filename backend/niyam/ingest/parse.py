"""Detail page HTML -> :class:`niyam.types.ParsedDocument` (ordered blocks, no site chrome).

What the RBI pages look like is documented in docs/RECON.md. In short: the body is a flat run of
``<p>`` elements inside ``tr.tablecontent2`` (FAQs: ``#example-min table.td``); headings are
``p.head`` (centred for chapters) with ``<a id>`` anchors that a ToC table links to; clause numbers are
literal text ("5.", "(1)", "(i)", "(a)"); tables are nested ``table.tablebg`` with header cells marked
``class="head"``; footnotes are ``sup`` links in the text and ``p.footnote`` after an ``<hr>``.

The text of the document is never rewritten. The parser only removes site chrome (the ToC, the
"Previous Versions" link, the reference/date header which becomes metadata, a repeated title),
renders tables as pipe-delimited rows, writes footnote references as ``[^N]`` and replaces an image
with the marker ``[image not reproduced]`` so the gap is visible.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from rapidfuzz import fuzz

from niyam.types import Block, ParsedDocument

from . import listings as L
from .listings import attr, classes

PARSER_VERSION = 13
IMAGE_MARKER = "[image not reproduced]"
_BR = ""  # private-use sentinel for <br>, survives whitespace collapsing

BLOCK_TAGS = {
    "p",
    "div",
    "table",
    "ul",
    "ol",
    "blockquote",
    "hr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "center",
    "dl",
    "pre",
    "form",
}
SKIP_TAGS = {"script", "style", "noscript", "input", "select", "button", "iframe", "object", "link", "meta"}

# A paragraph's own number as printed: "5.", "4.1", "(1)", "(iv)", "(a)", "a)", "iv)".
NUM_RE = re.compile(
    r"^\s*(\d{1,3}(?:\.\d{1,3})*\.?(?=\s)|\(\s*[0-9]{1,3}[A-Za-z]?\s*\)|\(\s*[A-Za-z]{1,6}\s*\)|[A-Za-z]{1,4}\)|\d{1,3}\))\s*"
)
SALUTATION_RE = re.compile(
    r"\b(dear\s+(sir|madam)|sir\s*/\s*madam|madam\s*/\s*(dear\s+)?sir|madam\s*/\s*sir|respected\s+sir)\b",
    re.I,
)
REF_LINE_RE = re.compile(
    r"^(RBI/|[A-Z][A-Za-z.&]*\.(?:No\.)?|A\.\s?P\.\s?\(DIR|FED|DOR|DPSS|IDMD|FIDD|DCM|FMRD)"
)
UPDATED_RE = re.compile(r"\(\s*updated\s+as\s+on\s+([^)]*?)\s*\)", re.I)

# Heading styles. Level 1 is reserved for chapter-like headings; the rest nest by first appearance.
TOP_RE = re.compile(
    r"^\s*(?:(?:chapter|part|annex(?:ure)?|appendix|schedule)\b[\s\-–—:.]*[A-Z0-9IVXLC]*|section\s+[IVXLC]+\b)",
    re.I,
)
# A paragraph that is nothing but an annex / appendix label, bold or not.
ANNEX_LABEL_RE = re.compile(
    r"^\s*(annex(?:ure)?|appendix|schedule)\s*[-–—:.]?\s*([IVXLC]+|\d{1,2}|[A-Z])?\s*[.:]?\s*$", re.I
)
HEAD_STYLES: list[tuple[str, re.Pattern[str]]] = [
    ("upper_dotnum", re.compile(r"^[A-Z]\.\d+(\.\d+)*\.?\s")),  # A.1 / F.1.2
    ("num_num_num", re.compile(r"^\d+\.\d+\.\d+\.?\s")),
    ("num_num", re.compile(r"^\d+\.\d+\.?\s")),
    ("roman_dot", re.compile(r"^(?=[IVXL]+\.)[IVXL]+\.\s")),
    ("upper_dot", re.compile(r"^[A-Z]\.\s")),
    ("upper_paren", re.compile(r"^\(?[A-Z]\)\s")),
    ("num_dot", re.compile(r"^\d+\.?\s")),
    ("num_paren", re.compile(r"^\(\d+\)\s")),
    ("lower_paren", re.compile(r"^\(?[a-z]{1,4}\)\s")),
]

DEPT_CODES = {
    "DOR": "Department of Regulation",
    "DBR": "Department of Banking Regulation",
    "DBOD": "Department of Banking Operations and Development",
    "DNBR": "Department of Non-Banking Regulation",
    "DNBS": "Department of Non-Banking Supervision",
    "DCBR": "Department of Co-operative Bank Regulation",
    "UBD": "Urban Banks Department",
    "RPCD": "Rural Planning and Credit Department",
    "FED": "Foreign Exchange Department",
    "DPSS": "Department of Payment and Settlement Systems",
    "FIDD": "Financial Inclusion and Development Department",
    "IDMD": "Internal Debt Management Department",
    "FMRD": "Financial Markets Regulation Department",
    "FMOD": "Financial Markets Operations Department",
    "DCM": "Department of Currency Management",
    "DGBA": "Department of Government and Bank Accounts",
    "DOS": "Department of Supervision",
    "DBS": "Department of Banking Supervision",
    "CEPD": "Consumer Education and Protection Department",
    "DEPR": "Department of Economic and Policy Research",
    "MPD": "Monetary Policy Department",
    "DIT": "Department of Information Technology",
}


# FAQ listing categories that belong to exactly one department. Ambiguous ones (Commercial Banking,
# Financial Market, Research, Others, ...) are left without a department.
FAQ_CATEGORY_DEPARTMENT = {
    "Foreign Exchange Management": "Foreign Exchange Department",
    "Payment and Settlement System": "Department of Payment and Settlement Systems",
    "Debt Manager to Government": "Internal Debt Management Department",
    "Issuer of Currency": "Department of Currency Management",
    "Financial Inclusion and Development": "Financial Inclusion and Development Department",
    "Consumer Education and Protection": "Consumer Education and Protection Department",
    "Banker to Government": "Department of Government and Bank Accounts",
}


@dataclass
class ParseResult:
    status: str  # ok | withdrawn | empty | no_body
    doc: ParsedDocument | None = None
    reason: str | None = None


@dataclass
class _Item:
    kind: str  # p | table | list | hr | footnote | toc
    text: str = ""
    is_head: bool = False
    all_bold: bool = False
    align: str = ""
    anchors: list[str] = field(default_factory=list)
    number: str | None = None
    chrome: bool = False
    title_repeat: bool = False


# ---- text helpers ------------------------------------------------------------------------------
def _norm_ws(text: str) -> str:
    text = text.replace("\xa0", " ").replace("​", "").replace("﻿", "").replace("\r", " ")
    text = re.sub(r"[ \t\n\f\v]+", " ", text)
    text = text.replace(_BR, "\n")
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


def _text(node: Tag | NavigableString) -> str:
    if isinstance(node, NavigableString):
        return "" if isinstance(node, Comment) else str(node)
    return node.get_text("")


def _norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _same_title(a: str, b: str) -> bool:
    ka, kb = _norm_key(UPDATED_RE.sub("", a)), _norm_key(UPDATED_RE.sub("", b))
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    return min(len(ka), len(kb)) / max(len(ka), len(kb)) > 0.8 and fuzz.ratio(ka, kb) >= 90


# ---- pre-processing --------------------------------------------------------------------------
def _prepare(body: Tag) -> dict[str, int]:
    """In-place: drop scripts, mark <br>, footnote references -> [^N], images -> marker."""
    stats = {"images": 0}
    for t in body.find_all(SKIP_TAGS):
        t.decompose()
    for c in body.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    for br in body.find_all("br"):
        br.replace_with(NavigableString(_BR))
    for img in body.find_all("img"):
        src = (attr(img, "src") or "").lower()
        if any(x in src for x in ("pdf.gif", "/icons/", "spacer", "bullet", "arrow")):
            img.decompose()
            continue
        stats["images"] += 1
        img.replace_with(NavigableString(f" {IMAGE_MARKER} "))
    for sup in body.find_all("sup"):
        if sup.find_parent("p", class_="footnote") is not None:
            continue
        a = sup.find("a", href=re.compile(r"^#F", re.I))
        if a is None and not sup.has_attr("data-toggle"):
            continue
        n = L.clean(sup.get_text(""))
        sup.replace_with(NavigableString(f"[^{n}]" if n else ""))
    return stats


def _is_toc(table: Tag) -> list[tuple[str, str]] | None:
    rows = [r for r in table.find_all("tr") if r.find_parent("table") is table]
    if not rows:
        return None
    first = L.clean(rows[0].get_text(" ")).lower()
    # Only this table's own links: a layout table that wraps the whole page also contains the ToC.
    links = [a for a in table.find_all("a", href=re.compile(r"^#")) if a.find_parent("table") is table]
    own_text = sum(len(L.clean(r.get_text(" "))) for r in rows if not r.find("table"))
    link_text = sum(len(L.clean(a.get_text(" "))) for a in links)
    toc_titled = bool(re.match(r"^(table of contents|contents|index)\b", first)) and len(first) < 40
    mostly_links = len(rows) >= 3 and len(links) >= 0.6 * len(rows) and link_text >= 0.5 * max(own_text, 1)
    if (toc_titled and not any(r.find("table") for r in rows)) or mostly_links:
        return [(attr(a, "href")[1:], L.clean(a.get_text(" "))) for a in links]
    return None


def _table_grid(table: Tag) -> list[list[tuple[str, bool]]]:
    """Rows of (cell text, is_header_cell) with rowspan/colspan expanded."""
    rows = [r for r in table.find_all("tr") if r.find_parent("table") is table]
    grid: list[list[tuple[str, bool]]] = []
    pending: dict[int, tuple[str, bool, int]] = {}  # col -> (text, head, rows left)
    for tr in rows:
        cells = tr.find_all(["td", "th"], recursive=False)
        row: list[tuple[str, bool]] = []
        col = 0
        tr_head = "head" in classes(tr)

        def fill_pending(row: list[tuple[str, bool]] = row) -> None:
            nonlocal col
            while col in pending:
                text, head, left = pending[col]
                row.append((text, head))
                if left <= 1:
                    del pending[col]
                else:
                    pending[col] = (text, head, left - 1)
                col += 1

        for td in cells:
            fill_pending()
            text = _norm_ws(_text(td)).replace("\n", " ").replace("|", "/")
            bolds = td.find_all(["b", "strong"]) + td.select("span.head")
            bold_text = L.clean("".join(b.get_text("") for b in bolds))
            head = (
                td.name == "th"
                or tr_head
                or "head" in classes(td)
                or (bool(text) and bold_text.replace(" ", "") == L.clean(text).replace(" ", ""))
            )
            try:
                colspan = max(1, min(int(attr(td, "colspan", "1")), 50))
            except ValueError:
                colspan = 1
            try:
                rowspan = max(1, min(int(attr(td, "rowspan", "1")), 200))
            except ValueError:
                rowspan = 1
            for k in range(colspan):
                row.append((text if k == 0 else "", head))
                if rowspan > 1:
                    pending[col] = (text, head, rowspan - 1)
                col += 1
        fill_pending()
        if any(t for t, _ in row):
            grid.append(row)
    return grid


def render_table(table: Tag) -> tuple[str, int]:
    """Pipe-delimited rows. Leading header rows are followed by a `| --- |` separator (the chunker
    repeats everything above the separator when it has to split a table). A first row that is a single
    cell spanning the table is a caption; a last such row is a note."""
    grid = _table_grid(table)
    if not grid:
        return "", 0
    width = max(len(r) for r in grid)

    def single(row: list[tuple[str, bool]]) -> bool:
        return sum(1 for t, _ in row if t) == 1 and width > 1

    caption: list[str] = []
    notes: list[str] = []
    while grid and single(grid[0]) and len(grid) > 1:
        caption.append(next(t for t, _ in grid.pop(0) if t))
    while grid and single(grid[-1]) and len(grid) > 1:
        notes.insert(0, next(t for t, _ in grid.pop() if t))
    n_head = 0
    for row in grid:
        if all(h for t, h in row if t) and n_head < len(grid) - 1:
            n_head += 1
        else:
            break
    if n_head == 0 and len(grid) > 1:
        # No marked header: treat the first row as header when the table is clearly columnar.
        n_head = 1 if all(t for t, _ in grid[0]) and len(grid[0]) == width else 0

    def line(row: list[tuple[str, bool]]) -> str:
        cells = [t for t, _ in row] + [""] * (width - len(row))
        return "| " + " | ".join(cells) + " |"

    out = list(caption)
    for i, row in enumerate(grid):
        out.append(line(row))
        if i == n_head - 1:
            out.append("| " + " | ".join(["---"] * width) + " |")
    out.extend(notes)
    return "\n".join(out), width


def render_list(lst: Tag, depth: int = 0) -> str:
    ordered = lst.name == "ol"
    typ = (attr(lst, "type") or "1") if ordered else ""
    try:
        start = int(attr(lst, "start", "1"))
    except ValueError:
        start = 1
    lines: list[str] = []
    idx = start
    for li in lst.find_all("li", recursive=False):
        nested = [c for c in li.find_all(["ul", "ol"], recursive=False)]
        for c in nested:
            c.extract()
        text = _norm_ws(_text(li))
        if ordered:
            marker = _ol_marker(idx, typ)
            idx += 1
        else:
            marker = "-"
        if text:
            lines.append("  " * depth + f"{marker} {text}")
        for c in nested:
            sub = render_list(c, depth + 1)
            if sub:
                lines.append(sub)
    if not lines:  # malformed list without <li>
        return _norm_ws(_text(lst))
    return "\n".join(lines)


def _ol_marker(i: int, typ: str) -> str:
    if typ == "a":
        return f"({chr(96 + i)})" if i <= 26 else f"{i}."
    if typ == "A":
        return f"({chr(64 + i)})" if i <= 26 else f"{i}."
    if typ in ("i", "I"):
        vals = [(10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]
        n, s = i, ""
        for v, r in vals:
            while n >= v:
                s += r
                n -= v
        return f"({s if typ == 'i' else s.upper()})"
    return f"{i}."


# ---- flattening -------------------------------------------------------------------------------
class _Flattener:
    def __init__(self) -> None:
        self.items: list[_Item] = []
        self.toc: list[tuple[str, str]] = []

    def run(self, container: Tag) -> list[_Item]:
        self._walk(container)
        return self.items

    def _walk(self, container: Tag) -> None:
        buf: list[Tag | NavigableString] = []
        for child in list(container.children):
            if isinstance(child, NavigableString):
                if not isinstance(child, Comment):
                    buf.append(child)
                continue
            if not isinstance(child, Tag) or child.name in SKIP_TAGS:
                continue
            if child.name in BLOCK_TAGS:
                self._flush(buf)
                buf = []
                self._block(child)
            elif child.find(list(BLOCK_TAGS)) is not None:
                self._flush(buf)
                buf = []
                self._walk(child)
            else:
                buf.append(child)
        self._flush(buf)

    def _flush(self, buf: list[Tag | NavigableString]) -> None:
        text = _norm_ws("".join(_text(n) for n in buf))
        if text:
            self.items.append(_Item("p", text))

    def _block(self, el: Tag) -> None:
        name = el.name
        if name == "hr":
            self.items.append(_Item("hr"))
        elif name in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "pre"):
            self._para(el)
        elif name in ("ul", "ol"):
            text = render_list(el)
            if text:
                self.items.append(_Item("list", text))
        elif name == "dl":
            text = _norm_ws(_text(el))
            if text:
                self.items.append(_Item("p", text))
        elif name == "table":
            self._table(el)
        else:  # div, center, blockquote, form
            self._walk(el)

    def _para(self, el: Tag) -> None:
        cls = classes(el)
        if el.find("a", href=re.compile(r"PreVersion", re.I)) is not None:
            self.items.append(_Item("p", _norm_ws(_text(el)), chrome=True))
            return
        if "footnote" in cls:
            sup = el.find("sup")
            number = None
            if sup is not None and re.fullmatch(r"\s*[\d*]+\s*", sup.get_text("")):
                number = sup.get_text("").strip()
                sup.extract()
            anchors = [
                attr(a, "id") or attr(a, "name") for a in el.find_all("a") if attr(a, "id") or attr(a, "name")
            ]
            text = _norm_ws(_text(el))
            if text:
                self.items.append(_Item("footnote", text, number=number, anchors=anchors))
            return
        if el.find(["table", "ul", "ol"]) is not None:  # malformed nesting: treat as a container
            self._walk(el)
            return
        text = _norm_ws(_text(el))
        if not text:
            # An empty <p> can still carry the anchor of the heading that follows.
            return
        anchors = [
            attr(a, "id") or attr(a, "name")
            for a in el.find_all("a")
            if (attr(a, "id") or attr(a, "name")) and not attr(a, "href")
        ]
        bolds = el.find_all(["b", "strong"]) + el.select("span.head")
        bold_text = "".join(b.get_text("") for b in bolds)
        all_bold = _norm_key(bold_text) == _norm_key(text) and bool(_norm_key(text))
        self.items.append(
            _Item(
                "p",
                text,
                is_head="head" in cls or name_is_heading(el.name),
                all_bold=all_bold,
                align=(attr(el, "align") or _style_align(el) or "").lower(),
                anchors=anchors,
            )
        )

    def _qa_table(self, rows: list[Tag]) -> bool:
        """FAQ pages laid out as `Sr. No. | Question | Response` tables become question + answer items."""
        if len(rows) < 2:
            return False
        head = [L.clean(c.get_text(" ")).lower() for c in rows[0].find_all(["td", "th"], recursive=False)]
        q_col = next((i for i, h in enumerate(head) if h.startswith("question")), None)
        a_col = next(
            (i for i, h in enumerate(head) if re.match(r"^(answer|response|reply|clarification)", h)), None
        )
        if q_col is not None and a_col is None:
            return False
        if q_col is None:
            # `Sr. No. | FAQ`: one cell holds "Query n: ... Clarification: ...", rows of td.head are sections.
            f_col = next((i for i, h in enumerate(head) if h in ("faq", "faqs", "query", "queries")), None)
            if f_col is None:
                return False
            return self._qa_single_column(rows[1:], f_col)
        assert a_col is not None
        n_col = 0 if q_col > 0 and a_col > 0 else None
        for r in rows[1:]:
            cells = r.find_all(["td", "th"], recursive=False)
            if len(cells) <= max(q_col, a_col):
                continue
            q = _norm_ws(_text(cells[q_col])).replace("\n", " ")
            if not q:
                continue
            num = _norm_ws(_text(cells[n_col])) if n_col is not None and n_col not in (q_col, a_col) else ""
            label = f"{num.rstrip('.')}. {q}" if re.fullmatch(r"\d{1,3}\.?", num) else q
            self.items.append(_Item("p", label, is_head=True, all_bold=True))
            self._walk(cells[a_col])
        return True

    _ANSWER_LABEL = re.compile(r"(?=\b(?:Clarification|Answer|Ans|Response|Reply)\s*:)")

    def _qa_single_column(self, rows: list[Tag], col: int) -> bool:
        for r in rows:
            cells = r.find_all(["td", "th"], recursive=False)
            if len(cells) <= col:
                continue
            cell = cells[col]
            text = _norm_ws(_text(cell))
            if not text:
                continue
            if "head" in classes(cell):
                self.items.append(_Item("p", text.replace("\n", " "), is_head=True, all_bold=True))
                continue
            parts = self._ANSWER_LABEL.split(text, maxsplit=1)
            num = _norm_ws(_text(cells[0])).rstrip(".") if col > 0 else ""
            q = parts[0].strip().replace("\n", " ")
            if re.fullmatch(r"\d{1,3}", num) and not re.match(r"^\d", q):
                q = f"{num}. {q}"
            self.items.append(_Item("p", q, is_head=True, all_bold=True))
            if len(parts) > 1:
                for para in parts[1].split("\n"):
                    if para.strip():
                        self.items.append(_Item("p", para.strip()))
        return True

    def _table(self, el: Tag) -> None:
        toc = _is_toc(el)
        if toc is not None:
            self.toc.extend(toc)
            self.items.append(_Item("toc"))
            return
        rows = [r for r in el.find_all("tr") if r.find_parent("table") is el]
        if not rows:
            # Malformed markup left this table without rows of its own: treat it as a container.
            self._walk(el)
            return
        max_cells = max((len(r.find_all(["td", "th"], recursive=False)) for r in rows), default=0)
        if max_cells <= 1:
            # Layout table (a boxed note, a wrapper): its cells are ordinary content.
            for r in rows:
                for td in r.find_all(["td", "th"], recursive=False):
                    self._walk(td)
            return
        if self._qa_table(rows):
            return
        text, _ = render_table(el)
        if text:
            self.items.append(_Item("table", text))


def name_is_heading(name: str) -> bool:
    return name in ("h1", "h2", "h3", "h4", "h5", "h6")


def _style_align(el: Tag) -> str | None:
    m = re.search(r"text-align\s*:\s*(\w+)", attr(el, "style") or "", re.I)
    return m.group(1) if m else None


# ---- semantic pass -----------------------------------------------------------------------------
_LEAD_FN = re.compile(r"^\s*(\[\^[\w*]+\]\s*)+")


def _strip_fn(text: str) -> str:
    return _LEAD_FN.sub("", text)


def _number_of(text: str) -> str | None:
    m = NUM_RE.match(_strip_fn(text))
    return m.group(1).strip() if m else None


def _head_style(text: str) -> str:
    text = _strip_fn(text)
    for name, pat in HEAD_STYLES:
        if pat.match(text + " "):
            return name
    return "plain"


def _heading_number(text: str) -> str | None:
    text = _strip_fn(text)
    m = TOP_RE.match(text)
    if m:
        return L.clean(m.group(0)).rstrip(" -–—:.")
    m = re.match(r"^\(?([A-Z]\.\d+(?:\.\d+)*|\d+(?:\.\d+)*|[IVXL]+|[A-Z]|[a-z]{1,4})[.)]?\s", text + " ")
    return m.group(1) if m else None


def _looks_like_heading(item: _Item) -> bool:
    if item.kind != "p" or item.chrome:
        return False
    if item.align == "right":
        # Right-aligned lines are dates and signatures, except an annex / appendix label
        # ("Annex I", "Appendix"), which opens its own top-level scope.
        return (
            (item.is_head or item.all_bold or bool(ANNEX_LABEL_RE.match(item.text)))
            and bool(TOP_RE.match(_strip_fn(item.text)))
            and len(item.text) <= 120
        )
    if ANNEX_LABEL_RE.match(item.text):
        return True
    text = item.text
    if len(text) > 220 or text.strip().count("\n") > 2:
        return False
    if item.is_head:
        return True
    if item.all_bold and len(text) <= 160 and not text.rstrip().endswith((".", ";", ",")):
        # A bold standalone line: a heading when centred or styled like one.
        return (
            item.align == "center"
            or bool(TOP_RE.match(text))
            or _head_style(text) in ("upper_dot", "roman_dot", "upper_dotnum", "num_dot", "num_num")
        )
    return False


def _is_question(item: _Item) -> bool:
    if item.kind != "p" or len(item.text) > 400:
        return False
    t = item.text.strip()
    if not (item.is_head or item.all_bold):
        return False
    return bool(re.match(r"^(Q\.?\s*)?\d{1,3}\s*[.):]", t, re.I)) or t.endswith("?")


def _department_from_refs(refs: list[str]) -> str | None:
    for ref in refs:
        for code in re.findall(r"[A-Za-z]{2,5}", ref):
            name = DEPT_CODES.get(code.upper())
            if name and code.upper() != "RBI":
                return name
    return None


def _find_body(soup: BeautifulSoup) -> tuple[Tag | None, bool]:
    faq = soup.select_one("#annual #example-min table.td") or soup.select_one("#example-min table.td")
    body = soup.select_one("tr.tablecontent2")
    if body is not None:
        # The row's own cell; the `table.td` wrapper inside it is a single-column layout table
        # (one cell on modern pages, one row per paragraph on some old ones) that the flattener unwraps.
        inner = body.find("td") or body
        return inner, False
    if faq is not None:
        return faq, True
    return None, False


def _header_title(soup: BeautifulSoup) -> tuple[str | None, date | None]:
    title, hdr_date = None, None
    for th in soup.select("td.tableheader"):
        text = L.clean(th.get_text(" "))
        if not text:
            continue
        if re.match(r"^\(\s*[\d.]+\s*[kKmM][bB]\s*\)$", text):
            continue
        m = re.match(r"^Date\s*:\s*(.+)$", text, re.I)
        if m:
            hdr_date = L.parse_date(m.group(1))
            continue
        if th.find("b") is not None and title is None and len(text) > 3:
            title = text
    return title, hdr_date


def annex_pdfs_of(body: Tag) -> list[str]:
    out: list[str] = []
    for a in body.find_all("a", href=True):
        href = attr(a, "href").strip()
        text = L.clean(a.get_text(" "))
        if re.search(r"rdocs/content/pdfs/", href, re.I) or (
            re.search(r"\.pdf(\?|$)", href, re.I)
            and re.search(r"annex|appendix|schedule|format|form\b|proforma|template", text + " " + href, re.I)
        ):
            u = L.absolute(href)
            if u not in out:
                out.append(u)
    return out


def parse_document(html: str, entry: Any) -> ParseResult:
    """`entry` is a crawl.CatalogEntry (duck-typed to keep this module free of crawl imports)."""
    soup = BeautifulSoup(html, "lxml")
    withdrawn = "WithdrawnCancelImage" in html
    banner = None
    for span in soup.find_all("span", style=re.compile(r"color\s*:\s*red", re.I)):
        t = L.clean(span.get_text(" "))
        if t.lower().startswith("withdrawn with effect"):
            withdrawn, banner = True, t
            break
    if withdrawn:
        return ParseResult("withdrawn", reason=banner or "WithdrawnCancelImage background")

    body, is_faq_layout = _find_body(soup)
    if body is None:
        return ParseResult("no_body", reason="no HTML body (tr.tablecontent2 / FAQ table): PDF-only page")
    header_title, header_date = _header_title(soup)

    annex_pdfs = annex_pdfs_of(body)
    stats = _prepare(body)
    flat = _Flattener()
    items = flat.run(body)

    title_full = header_title or entry.title
    title, upd = L.updated_as_on(title_full)
    title = title or entry.title
    updated = [upd] if upd else []
    if entry.updated_as_on:
        updated.append(date.fromisoformat(entry.updated_as_on))

    # 1. Header metadata: reference lines and the date (first few items, before any heading / rule).
    refs: list[str] = []
    issued: date | None = None
    for i, it in enumerate(items[:8]):
        if it.kind == "hr" or it.kind == "toc":
            break
        if it.kind != "p" or it.chrome:
            continue
        lines = [x.strip() for x in it.text.split("\n") if x.strip()]
        if not refs and lines and lines[0].startswith("RBI/"):
            refs = lines
            it.chrome = True
            continue
        if (
            not refs
            and i == 0
            and lines
            and all(REF_LINE_RE.match(x) and len(x) < 90 for x in lines)
            and re.search(r"\d", it.text)
        ):
            refs = lines
            it.chrome = True
            continue
        stripped = UPDATED_RE.sub("", it.text).strip()
        d = L.parse_date(stripped) if len(stripped) < 120 else None
        if issued is None and d is not None and (it.align == "right" or len(stripped) < 25):
            issued = d
            for m in UPDATED_RE.finditer(it.text):
                if (u := L.parse_date(m.group(1))) is not None:
                    updated.append(u)
            it.chrome = True
    # 2. A repeated title (often twice: once in the covering letter, once above the body) and
    #    the "(Updated as on ...)" line of FAQs.
    for it in items:
        if it.kind == "p" and not it.chrome and len(it.text) < 400:
            if _same_title(it.text, title_full) or _same_title(it.text, title):
                it.title_repeat = True
            elif re.fullmatch(r"\(?\s*updated\s+as\s+on\s+[^)]*\)?", it.text.strip(), re.I):
                if (u := L.parse_date(it.text)) is not None:
                    updated.append(u)
                it.chrome = True

    items = [it for it in items if not it.chrome and it.kind != "toc"]
    kept_title: str | None = None

    # 3. Footnotes: p.footnote paragraphs (a paragraph without its own number continues the previous one).
    footnotes: list[_Item] = []
    main: list[_Item] = []
    for it in items:
        if it.kind == "footnote":
            if it.number is None and footnotes:
                footnotes[-1].text += "\n" + it.text
            else:
                footnotes.append(it)
        else:
            main.append(it)

    # 4. Covering letter: a salutation before the first <hr>, with the direction itself after it.
    covering: list[_Item] = []
    hr_idx = next((i for i, it in enumerate(main) if it.kind == "hr"), None)
    if hr_idx is not None and hr_idx > 0:
        pre_text = " ".join(it.text for it in main[:hr_idx])
        post_len = sum(len(it.text) for it in main[hr_idx + 1 :])
        if SALUTATION_RE.search(pre_text) and post_len > 0.5 * len(pre_text):
            covering = main[:hr_idx]
            main = main[hr_idx + 1 :]
    main = [it for it in main if it.kind != "hr"]
    covering = [it for it in covering if not it.title_repeat]
    if covering:
        # The body after the letter becomes its own top-level section, headed by the title as it is
        # printed there (or the document title when the body does not repeat it).
        first = next((it for it in main if it.kind in ("p", "table", "list")), None)
        if first is not None and first.title_repeat:
            kept_title = first.text.strip()
        elif first is None or not (
            _looks_like_heading(first) and (TOP_RE.match(first.text) or first.align == "center")
        ):
            kept_title = title
    main = [it for it in main if not it.title_repeat]

    blocks: list[Block] = []
    url = entry.url
    is_faq = entry.source_type == "faq"

    if covering:
        blocks.append(Block("heading", "Covering Letter", level=1))
        for it in covering:
            if it.kind == "hr":
                continue
            blocks.append(_content_block(it))

    if kept_title:
        blocks.append(Block("heading", kept_title, level=1))
    if is_faq:
        _faq_blocks(main, blocks, url)
    else:
        _structured_blocks(main, blocks, url, has_top_section=bool(covering))

    for fn in footnotes:
        blocks.append(
            Block(
                "footnote", fn.text, number=fn.number, anchor=f"{url}#{fn.anchors[0]}" if fn.anchors else None
            )
        )

    if not any(b.kind != "heading" and b.kind != "footnote" for b in blocks):
        return ParseResult("empty", reason="no text in the HTML body (PDF-only document?)")

    index = entry.index or {}
    department = index.get("department") or _department_from_refs(refs or index.get("circular_numbers") or [])
    dept_source = (
        "circular_index" if index.get("department") else ("reference_number" if department else None)
    )
    if department is None and entry.source_type == "faq" and entry.entity in FAQ_CATEGORY_DEPARTMENT:
        # FAQ pages name no department; their listing category does, for these categories only.
        department, dept_source = FAQ_CATEGORY_DEPARTMENT[entry.entity], "faq_category"
    reference_no = "; ".join(refs) if refs else ("; ".join(index.get("circular_numbers") or []) or None)
    if issued is None and header_date is not None:
        issued = header_date
    if issued is None and index.get("issued_on"):
        issued = date.fromisoformat(index["issued_on"])
    if issued is None and entry.listed_on:
        issued = date.fromisoformat(entry.listed_on)

    body_text = "\n\n".join(b.text for b in blocks)
    entity, entity_source = (entry.entity, "listing") if entry.entity else (infer_entity(title), "title")
    meta: dict[str, Any] = {
        "entity": entity,
        "entity_source": entity_source if entity else None,
        "entities": entry.entities,
        "updated_as_on": max(updated).isoformat() if updated else None,
        "withdrawn": False,
        "legacy": bool(entry.legacy),
        "standalone": entry.standalone is not None,
        "meant_for": index.get("meant_for"),
        "circular_numbers": index.get("circular_numbers") or refs or [],
        "department_source": dept_source,
        "title_full": title_full,
        "listed_on": entry.listed_on,
        "listing_origins": entry.origins,
        "pdf_size": entry.pdf_size,
        "annex_pdfs": annex_pdfs,
        "has_formula_images": stats["images"] > 0,
        "n_images": stats["images"],
        "has_covering_letter": bool(covering),
        "n_footnotes": len(footnotes),
        "n_tables": sum(1 for b in blocks if b.kind == "table"),
        "chars": len(body_text),
        "source": "Reserve Bank of India (rbi.org.in); reproduced without modification",
    }
    doc = ParsedDocument(
        id=entry.id,
        source_type=entry.source_type,
        title=title,
        url=url,
        blocks=blocks,
        rbi_id=entry.rbi_id,
        department=department,
        reference_no=reference_no,
        issued_on=issued,
        pdf_url=entry.pdf_url,
        meta=meta,
    )
    return ParseResult("ok", doc)


# Master Direction listing categories that are entity types, as they appear inside titles such as
# "Reserve Bank of India (Urban Co-operative Banks – Know Your Customer) Directions, 2025".
ENTITY_TYPES = (
    "Commercial Banks",
    "Small Finance Banks",
    "Payments Banks",
    "Local Area Banks",
    "Regional Rural Banks",
    "Urban Co-operative Banks",
    "Rural Co-operative Banks",
    "Non-Banking Financial Companies",
    "All India Financial Institutions",
    "Asset Reconstruction Companies",
    "Credit Information Companies",
)
_ENTITY_ALIASES = {
    "payment banks": "Payments Banks",
    "nbfcs": "Non-Banking Financial Companies",
    "aifis": "All India Financial Institutions",
    "ucbs": "Urban Co-operative Banks",
    "rrbs": "Regional Rural Banks",
    "arcs": "Asset Reconstruction Companies",
    "cics": "Credit Information Companies",
    "sfbs": "Small Finance Banks",
    "labs": "Local Area Banks",
}


def infer_entity(title: str) -> str | None:
    m = re.match(r"^\s*Reserve Bank of India\s*\(\s*(.+?)(?:\s+[–—-]\s*|\s*\))", title)
    if not m:
        return None
    name = L.clean(m.group(1)).lower()
    for e in ENTITY_TYPES:
        if name == e.lower():
            return e
    return _ENTITY_ALIASES.get(name)


def _content_block(it: _Item) -> Block:
    if it.kind == "table":
        return Block("table", it.text)
    if it.kind == "list":
        return Block("list", it.text)
    return Block("paragraph", it.text, number=_number_of(it.text))


def _structured_blocks(items: list[_Item], blocks: list[Block], url: str, has_top_section: bool) -> None:
    """Headings get levels: chapter-like and centred headings are level 1; the other numbering styles
    nest in the order they first appear under the current level-1 heading (an outline stack)."""
    heads = [i for i, it in enumerate(items) if _looks_like_heading(it)]
    heads = [i for i in heads if not _is_titled_clause(items, i)]
    has_top = has_top_section or any(TOP_RE.match(items[i].text) or items[i].align == "center" for i in heads)
    base0 = base = 2 if has_top else 1
    in_annex = False
    stack: list[str] = []
    head_set = set(heads)
    for i, it in enumerate(items):
        if i not in head_set:
            blocks.append(_content_block(it))
            continue
        text = " ".join(it.text.split()).rstrip(":").strip()
        anchor = f"{url}#{it.anchors[0]}" if it.anchors else None
        is_top = bool(TOP_RE.match(_strip_fn(text)))
        if is_top or (it.align == "center" and not in_annex):
            stack = []
            in_annex = is_top and bool(re.match(r"^(annex|appendix|schedule)", _strip_fn(text), re.I))
            blocks.append(Block("heading", text, level=1, number=_heading_number(text), anchor=anchor))
            continue
        # Inside an annex a centred title (and everything below it) nests under the annex label.
        style = "centred" if it.align == "center" else _head_style(text)
        base = 2 if in_annex else base0
        if style in stack:
            stack = stack[: stack.index(style) + 1]
        else:
            stack.append(style)
        level = min(base + len(stack) - 1, 6)
        blocks.append(Block("heading", text, level=level, number=_heading_number(text), anchor=anchor))


def _is_titled_clause(items: list[_Item], i: int) -> bool:
    """`<p class=head>3. Short Title</p>` inside a flat clause sequence (2., 3. title, 4.) is a clause
    title, not a section: it is demoted so that clause 4 is not filed under clause 3's heading."""
    m = re.match(r"^(\d{1,3})\.\s", items[i].text)
    if not m or TOP_RE.match(items[i].text) or items[i].align == "center":
        return False
    n = int(m.group(1))
    for j in range(i + 1, len(items)):
        it = items[j]
        if _looks_like_heading(it):
            break
        mm = re.match(r"^(\d{1,3})\.\s", it.text) if it.kind == "p" else None
        if mm:
            return int(mm.group(1)) == n + 1
    for j in range(i - 1, -1, -1):
        it = items[j]
        if _looks_like_heading(it):
            break
        mm = re.match(r"^(\d{1,3})\.\s", it.text) if it.kind == "p" else None
        if mm:
            return int(mm.group(1)) == n - 1
    return False


def _faq_blocks(items: list[_Item], blocks: list[Block], url: str) -> None:
    """FAQs: a section title is level 1; each question is a heading one level below; the answer is
    everything up to the next question or section."""

    def is_section(it: _Item) -> bool:
        t = it.text.strip()
        if re.match(r"^(ans(wer)?|reply|response)\b", t, re.I) or t.endswith(":"):
            return False
        return _looks_like_heading(it) or (
            it.kind == "p" and it.all_bold and 8 <= len(t) < 160 and not t.endswith((".", ";", ","))
        )

    has_sections = any(is_section(it) and not _is_question(it) for it in items)
    for it in items:
        if _is_question(it):
            text = it.text.strip()
            m = re.match(r"^(?:Q\.?\s*)?(\d{1,3})", text, re.I)
            blocks.append(
                Block(
                    "heading",
                    text,
                    level=2 if has_sections else 1,
                    number=m.group(1) if m else None,
                    anchor=f"{url}#{it.anchors[0]}" if it.anchors else None,
                )
            )
        elif is_section(it):
            blocks.append(
                Block(
                    "heading",
                    " ".join(it.text.split()),
                    level=1,
                    anchor=f"{url}#{it.anchors[0]}" if it.anchors else None,
                )
            )
        else:
            blocks.append(_content_block(it))


def doc_to_dict(doc: ParsedDocument) -> dict[str, Any]:
    return {
        "id": doc.id,
        "source_type": doc.source_type,
        "title": doc.title,
        "url": doc.url,
        "rbi_id": doc.rbi_id,
        "department": doc.department,
        "reference_no": doc.reference_no,
        "issued_on": doc.issued_on.isoformat() if doc.issued_on else None,
        "pdf_url": doc.pdf_url,
        "meta": doc.meta,
        "blocks": [
            {
                k: v
                for k, v in (
                    ("kind", b.kind),
                    ("text", b.text),
                    ("level", b.level),
                    ("number", b.number),
                    ("anchor", b.anchor),
                )
                if v not in (None, 0) or k == "kind"
            }
            for b in doc.blocks
        ],
    }


def doc_from_dict(d: dict[str, Any]) -> ParsedDocument:
    return ParsedDocument(
        id=d["id"],
        source_type=d["source_type"],
        title=d["title"],
        url=d["url"],
        blocks=[
            Block(b["kind"], b.get("text", ""), b.get("level", 0), b.get("number"), b.get("anchor"))
            for b in d["blocks"]
        ],
        rbi_id=d.get("rbi_id"),
        department=d.get("department"),
        reference_no=d.get("reference_no"),
        issued_on=date.fromisoformat(d["issued_on"]) if d.get("issued_on") else None,
        pdf_url=d.get("pdf_url"),
        meta=d.get("meta") or {},
    )


def sha256(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()
