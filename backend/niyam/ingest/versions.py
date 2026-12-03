"""Which documents are superseded, and by what. Metadata only: no text, chunk or embedding changes.

Two kinds of evidence, strongest first:

1. Explicit (the newer document, or RBI's own title, says so):
   - ``title_marker``: a title that reads "... [superseded by <title>]" or "... (Supersedes <title>)".
   - ``repeal_statement``: a sentence with repeal / supersession wording that cites the older document by
     reference number (with a year), or by its title together with its date; or "supersede(s) all earlier
     instructions ... on the subject" where the older document is a Master Circular / Master Direction
     on exactly that subject.
   - ``repeal_list``: an entry in a list or table headed as repealed / superseded / withdrawn circulars
     (or introduced by such a sentence ending in ":").
   Never counted as evidence: lists of circulars *consolidated*, supersession of specific paragraphs,
   and "as communicated vide <circular>" (that circular announced the repeal, it was not repealed).
2. ``version_group``: annual versions of one Master Circular / Master Direction (same normalised title,
   same entity where known). A consolidated document (MD or MC listing) is never superseded by a
   notification copy, and notifications newer than the newest consolidated member are left alone.
   Successive "Change in rates" / "Change in Bank Rate" notices, which each restate the full rate set,
   are grouped the same way (``version_rule = "rate_change"``).

A repeal that takes effect after the run date is recorded as pending, not as superseded.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

META_KEYS = (
    "superseded_by",
    "superseded_by_all",
    "superseded_source",
    "superseded_evidence",
    "superseded_from",
    "pending_superseded_by",
    "version_group",
    "version_rule",
    "document_kind",
)
CONSOLIDATED = ("master_direction", "master_circular")
EXPLICIT_SOURCES = ("title_marker", "repeal_statement", "repeal_list")

_MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
_KW = re.compile(
    r"in supersession of|supersed\w*|repeal\w*|stands? withdrawn|hereby withdraw\w*|rescind\w*", re.I
)
_PARTIAL = re.compile(
    r"(paragraph|para\b|paras\b|clause|sub-paragraph|sub-section|chapter|annex)[^.;]{0,60}$", re.I
)
_VIDE = re.compile(
    r"(vide|reflected in|incorporated in|replaced (by|with)|refer(red)? to|in terms of|see)\W{0,3}(the\W+)?(circular\W*)?$",
    re.I,
)
# Table columns that explain a withdrawal rather than name the withdrawn circular.
_SKIP_COLUMN = re.compile(r"rationale|remark|reason|comment|status|replaced|reflected|incorporated", re.I)
_SECTION_HEAD = re.compile(r"repeal|supersed|withdrawn", re.I)
_NOT_SECTION = re.compile(r"consolidat|paragraph", re.I)
_SUBJECT = re.compile(
    r"supersede[sd]? all (the )?(earlier|previous|existing) (instructions|guidelines|circulars|directions)"
    r"[^.]*\bon the subject",
    re.I,
)
_EFFECT = re.compile(r"with effect from\s+(\w+)\s+(\d{1,2}),?\s+(\d{4})", re.I)
_TITLE_SUPERSEDED_BY = re.compile(r"\[\s*superseded by\s+(.+?)\s*\]", re.I)
_TITLE_SUPERSEDES = re.compile(r"\(\s*supersedes\s+(.+?)\s*\)\s*$", re.I)
_PREFIX = re.compile(r"^(master circular( on)?|master directions?|directions?)\b\s*", re.I)
_RATE = re.compile(r"change in (rates|bank rate)$")


def norm_title(title: str) -> str:
    """Lower-case, NFKC, punctuation removed; digits kept (a 2016 and a 2025 Direction differ)."""
    t = unicodedata.normalize("NFKC", title).lower().replace("&", " and ")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return " ".join(t.split())


def subject(title: str) -> str:
    """The normalised title without a leading "Master Circular" / "Master Direction" / "Directions"."""
    t = norm_title(title)
    return _PREFIX.sub("", t).strip()


def norm_ref(ref: str) -> str:
    return _ref_map(ref)[0]


def _ref_map(text: str) -> tuple[str, list[int]]:
    """`text` reduced to [A-Z0-9/], with the index in `text` of every kept character."""
    chars: list[str] = []
    where: list[int] = []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch).upper():
            if c.isascii() and (c.isalnum() or c == "/"):
                chars.append(c)
                where.append(i)
    return "".join(chars), where


def _title_map(text: str) -> tuple[str, list[int]]:
    """norm_title(text), with the index in `text` of every character (spaces map to the gap's start)."""
    chars: list[str] = []
    where: list[int] = []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch).lower().replace("&", " and "):
            if c.isascii() and c.isalnum():
                chars.append(c)
                where.append(i)
            elif chars and chars[-1] != " ":
                chars.append(" ")
                where.append(i)
    if chars and chars[-1] == " ":
        chars.pop()
        where.pop()
    return "".join(chars), where


def _date_strings(d: date) -> list[str]:
    m = _MONTHS[d.month - 1].lower()
    return [f"{m} {d.day:02d} {d.year}", f"{m} {d.day} {d.year}"]


@dataclass
class DocInfo:
    id: str
    title: str
    source_type: str
    issued_on: date | None
    entity: str | None
    refs: list[str] = field(default_factory=list)


@dataclass
class Mark:
    by: str
    source: str
    evidence: str
    effective: date | None = None


def doc_info(d: dict[str, Any]) -> DocInfo:
    refs = [r.strip() for r in (d.get("reference_no") or "").split(";") if r.strip()]
    refs += list(d.get("meta", {}).get("circular_numbers") or [])
    issued = d.get("issued_on")
    return DocInfo(
        id=d["id"],
        title=d["title"],
        source_type=d["source_type"],
        issued_on=date.fromisoformat(issued) if isinstance(issued, str) else issued,
        entity=d.get("meta", {}).get("entity"),
        refs=refs,
    )


class Index:
    """Lookup of documents by reference number and by (title, date), for citation matching."""

    def __init__(self, docs: Iterable[DocInfo]) -> None:
        self.docs = {d.id: d for d in docs}
        by_ref: dict[str, set[str]] = defaultdict(set)
        for d in self.docs.values():
            for r in d.refs:
                k = norm_ref(r)
                # Only references that carry a year: "A.P. (DIR Series) Circular No. 21" repeats every year.
                if "/" in k and re.search(r"(19|20)\d\d", k) and len(k) >= 14:
                    by_ref[k].add(d.id)
        self.by_ref = {k: next(iter(v)) for k, v in by_ref.items() if len(v) == 1}
        self.titles = [
            (subject(d.title), d.id)
            for d in self.docs.values()
            if len(subject(d.title)) >= 25 and d.issued_on
        ]

    def citations(self, text: str) -> list[tuple[str, int]]:
        """(document id, character position in `text`) for every document `text` cites."""
        out: list[tuple[str, int]] = []
        nref, ref_at = _ref_map(text)
        for k, did in self.by_ref.items():
            p = nref.find(k)
            if p >= 0:
                out.append((did, ref_at[p]))
        nt, title_at = _title_map(text)
        for subj, did in self.titles:
            p = nt.find(subj)
            if p < 0:
                continue
            issued = self.docs[did].issued_on
            assert issued is not None
            if any(ds in nt for ds in _date_strings(issued)):
                out.append((did, title_at[p]))
        return out


def _effective(text: str) -> date | None:
    m = _EFFECT.search(text)
    if not m:
        return None
    try:
        return date(int(m.group(3)), _MONTHS.index(m.group(1).capitalize()) + 1, int(m.group(2)))
    except ValueError:
        return None


def _excluded_context(text: str, pos: int) -> bool:
    before = text[max(0, pos - 80) : pos]
    return bool(_PARTIAL.search(before) or _VIDE.search(before))


def _list_lines(block: dict[str, Any]) -> list[str]:
    """The lines of a list / table block that name circulars; table columns like "Rationale" removed."""
    lines = block["text"].split("\n")
    if block["kind"] != "table":
        return lines
    rows = [
        [c.strip() for c in ln.strip().strip("|").split("|")] for ln in lines if ln.strip().startswith("|")
    ]
    if not rows:
        return lines
    keep = [k for k, h in enumerate(rows[0]) if not _SKIP_COLUMN.search(h)]
    return [" | ".join(r[k] for k in keep if k < len(r)) for r in rows[1:]]


def explicit_marks(doc: dict[str, Any], index: Index) -> dict[str, Mark]:
    """Documents that `doc` explicitly repeals or supersedes, from its own text and title."""
    me = index.docs[doc["id"]]
    my_date = me.issued_on
    if me.source_type == "faq" or my_date is None:
        return {}
    marks: dict[str, Mark] = {}

    def add(did: str, source: str, evidence: str, eff: date | None) -> None:
        other = index.docs.get(did)
        if other is None or did == me.id or other.issued_on is None or other.issued_on >= my_date:
            return
        marks.setdefault(did, Mark(me.id, source, " ".join(evidence.split())[:300], eff))

    my_subject = subject(me.title)
    scope: int | None = None
    blocks = doc.get("blocks") or []
    for i, b in enumerate(blocks):
        text = b["text"]
        if b["kind"] == "heading":
            if scope is not None and (b.get("level") or 1) <= scope:
                scope = None
            if _SECTION_HEAD.search(text) and not _NOT_SECTION.search(text):
                # "List of circulars superseded vide <another direction>" is that direction's list.
                vide = re.search(r"\bvide\b(.*)$", text, re.I)
                if vide is None or my_subject[:40] in norm_title(vide.group(1)):
                    scope = b.get("level") or 1
            continue
        if b["kind"] == "footnote":
            # Footnotes sit at the end of the document, outside the section they annotate.
            continue
        eff = _effective(text)
        if scope is not None:
            for line in _list_lines(b):
                if re.search(r"\bparagraphs?\b|\bparas?\b", line, re.I):
                    continue
                for did, pos in index.citations(line):
                    if not _excluded_context(line, pos):
                        add(did, "repeal_statement" if _KW.search(line) else "repeal_list", line, eff)
        if text.rstrip().endswith(":") and _KW.search(text) and not _PARTIAL.search(text):
            for nxt in blocks[i + 1 : i + 6]:
                if nxt["kind"] == "heading":
                    break
                if nxt["kind"] == "footnote":
                    continue
                for line in _list_lines(nxt):
                    if re.search(r"\bparagraphs?\b|\bparas?\b", line, re.I):
                        continue
                    for did, pos in index.citations(line):
                        if not _excluded_context(line, pos):
                            add(did, "repeal_list", text + " " + line, eff or _effective(nxt["text"]))
        kws = [m.start() for m in _KW.finditer(text)]
        if kws:
            for did, pos in index.citations(text):
                if any(abs(k - pos) <= 300 for k in kws) and not _excluded_context(text, pos):
                    start = max(0, min(k for k in kws if abs(k - pos) <= 300) - 120)
                    add(did, "repeal_statement", text[start : pos + 200], eff)
        if _SUBJECT.search(text):
            for other in index.docs.values():
                if (
                    other.id != me.id
                    and norm_title(other.title).startswith(("master circular", "master direction"))
                    and subject(other.title) == my_subject
                ):
                    add(other.id, "repeal_statement", text, eff)
    return marks


def title_marks(index: Index) -> dict[str, Mark]:
    """RBI's own markers in titles: "[superseded by X]" and "(Supersedes X)"."""
    marks: dict[str, Mark] = {}
    by_subject: dict[str, list[DocInfo]] = defaultdict(list)
    for d in index.docs.values():
        by_subject[subject(_TITLE_SUPERSEDED_BY.sub("", _TITLE_SUPERSEDES.sub("", d.title)))].append(d)
    for d in index.docs.values():
        if d.issued_on is None:
            continue
        m = _TITLE_SUPERSEDED_BY.search(d.title)
        if m:
            newer = [
                x
                for x in by_subject.get(subject(m.group(1)), [])
                if x.issued_on and x.issued_on > d.issued_on
            ]
            if len(newer) == 1:
                marks[d.id] = Mark(newer[0].id, "title_marker", m.group(0))
        m = _TITLE_SUPERSEDES.search(d.title)
        if m:
            older = [
                x
                for x in by_subject.get(subject(m.group(1)), [])
                if x.issued_on and x.issued_on < d.issued_on
            ]
            if len(older) == 1:
                marks.setdefault(older[0].id, Mark(d.id, "title_marker", m.group(0)))
    return marks


@dataclass
class GroupDecision:
    key: str
    rule: str | None
    members: list[str]
    current: str | None
    superseded: list[str]
    reason: str


def version_groups(index: Index) -> list[GroupDecision]:
    """Every same-normalised-title group of two or more documents, with what (if anything) is marked."""
    groups: dict[str, list[DocInfo]] = defaultdict(list)
    for d in index.docs.values():
        groups[norm_title(d.title)].append(d)
    out: list[GroupDecision] = []
    for key, members in sorted(groups.items()):
        if len(members) < 2:
            continue
        members = sorted(members, key=lambda d: (d.issued_on or date.min, d.id))
        ids = [d.id for d in members]
        if key.startswith(("master circular", "master direction")):
            rule = "master_title"
        elif _RATE.search(key) and all(d.source_type == "notification" for d in members):
            rule = "rate_change"
        else:
            out.append(
                GroupDecision(key, None, ids, None, [], "not a Master Circular / Direction or rate notice")
            )
            continue
        entities = {d.entity for d in members if d.entity}
        if len(entities) > 1:
            out.append(GroupDecision(key, None, ids, None, [], f"different entities: {sorted(entities)}"))
            continue
        if any(d.issued_on is None for d in members):
            out.append(GroupDecision(key, None, ids, None, [], "a member has no date"))
            continue
        pool = [d for d in members if d.source_type in CONSOLIDATED] or members
        latest = max(d.issued_on for d in pool if d.issued_on)
        tops = [d for d in pool if d.issued_on == latest]
        if len(tops) > 1:
            out.append(GroupDecision(key, None, ids, None, [], "two latest members share a date"))
            continue
        current = tops[0]
        older = [d.id for d in members if d.issued_on and d.issued_on < latest]
        newer = [d.id for d in members if d.issued_on and d.issued_on > latest]
        reason = (
            "latest consolidated member is current" if pool is not members else "latest member is current"
        )
        if newer:
            reason += f"; newer notification(s) {newer} left unmarked (amending circulars, not versions)"
        out.append(GroupDecision(key, rule, ids, current.id, older, reason))
    return out


def decide(
    infos: Iterable[dict[str, Any]], full_docs: Iterable[dict[str, Any]], today: date
) -> tuple[dict[str, dict[str, Any]], list[GroupDecision]]:
    """The version keys for every document (absent keys = none), and the group decisions for review.

    `infos` are documents without their blocks (kept in memory); `full_docs` streams the same documents
    with blocks, one at a time.
    """
    index = Index(doc_info(d) for d in infos)
    explicit: dict[str, list[Mark]] = defaultdict(list)
    for did, m in title_marks(index).items():
        explicit[did].append(m)
    for d in full_docs:
        if d["id"] not in index.docs:
            continue
        for did, m in explicit_marks(d, index).items():
            explicit[did].append(m)
    decisions = version_groups(index)

    meta: dict[str, dict[str, Any]] = defaultdict(dict)
    for info in index.docs.values():
        nt = norm_title(info.title)
        if info.source_type == "notification" and nt.startswith("master circular"):
            meta[info.id]["document_kind"] = "master_circular"
        elif info.source_type == "notification" and nt.startswith("master direction"):
            meta[info.id]["document_kind"] = "master_direction"
    for g in decisions:
        if g.current is None:
            continue
        for did in g.members:
            meta[did]["version_group"] = g.key
            meta[did]["version_rule"] = g.rule
        for did in g.superseded:
            meta[did]["superseded_by"] = g.current
            meta[did]["superseded_by_all"] = [g.current]
            meta[did]["superseded_source"] = "version_group"
            meta[did]["superseded_evidence"] = f"same title as {g.current}, issued later ({g.rule})"
    for did, ms in explicit.items():
        ms = sorted(ms, key=lambda m: (EXPLICIT_SOURCES.index(m.source), m.by))
        in_force = [m for m in ms if m.effective is None or m.effective <= today]
        pending = [m for m in ms if m.effective is not None and m.effective > today]
        if in_force:
            newest = max(in_force, key=lambda m: (index.docs[m.by].issued_on or date.min, m.by))
            meta[did].update(
                superseded_by=newest.by,
                superseded_by_all=sorted({m.by for m in in_force}),
                superseded_source=newest.source,
                superseded_evidence=newest.evidence,
            )
            if newest.effective:
                meta[did]["superseded_from"] = newest.effective.isoformat()
        if pending:
            meta[did]["pending_superseded_by"] = [
                {"by": m.by, "from": m.effective.isoformat() if m.effective else None, "evidence": m.evidence}
                for m in pending
            ]
    return {k: v for k, v in meta.items() if v}, decisions
