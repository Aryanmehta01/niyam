"""Server-side citation verification.

A citation is shown only if its quote really occurs in the chunk it cites. Matching is on normalised
text (NFKC, folded quotes/dashes, case, whitespace) with a small fuzzy tolerance for extraction noise;
numbers and negations must match exactly. Sentences left without a verified citation are removed.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any

from rapidfuzz import fuzz

from niyam.types import Hit

MIN_QUOTE_CHARS = 12  # shorter "quotes" (a single word, a number) prove nothing
FUZZY_MIN_CHARS = 30  # fuzzy matching is only trusted on quotes long enough to be distinctive
FUZZY_THRESHOLD = 92.0  # rapidfuzz partial ratio (0..100)

_FOLD = {
    "‘": "'",
    "’": "'",
    "‚": "'",
    "‛": "'",
    "`": "'",
    "´": "'",
    "“": '"',
    "”": '"',
    "„": '"',
    "«": '"',
    "»": '"',
    "‐": "-",
    "‑": "-",
    "‒": "-",
    "–": "-",
    "—": "-",
    "−": "-",
    " ": " ",
    "​": "",
    "﻿": "",
    "­": "",
}
_ELLIPSIS = re.compile(r"\s*(?:\.{3,}|…|\[\.\.\.\]|\[…\])\s*")
_WORD = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*")
# words whose presence or absence changes the meaning of a rule: a fuzzy match may not differ on them
_CRITICAL_WORDS = """
not no nor never without unless except only shall may must cannot neither none all any each every
minimum maximum least most more less above below exceed exceeding within before after
one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty fifty sixty
seventy eighty ninety hundred thousand lakh lakhs crore crores million billion
day days week weeks month months year years daily weekly monthly quarterly annual annually half
"""
_CRITICAL = frozenset(_CRITICAL_WORDS.split())
# A footnote reference as ingest writes it ("₹10 lakh[^1] or twice"). It is an editorial pointer, not
# part of the provision, and a model quoting the sentence leaves it out; it is ignored on both sides.
_FOOTNOTE_REF = re.compile(r"\[\^[0-9A-Za-z*]{1,6}\]")


def normalise_with_map(text: str) -> tuple[str, list[int]]:
    """Normalised text plus, for each normalised char, the index of the original char it came from."""
    out: list[str] = []
    index: list[int] = []
    pending_space = False
    skip: set[int] = set()
    for m in _FOOTNOTE_REF.finditer(text):
        skip.update(range(m.start(), m.end()))
    for i, raw in enumerate(text):
        if i in skip:
            continue
        for ch in unicodedata.normalize("NFKC", raw):
            ch = _FOLD.get(ch, ch)
            for c in ch:
                if c.isspace():
                    pending_space = bool(out)
                    continue
                if pending_space:
                    out.append(" ")
                    index.append(i)
                    pending_space = False
                out.append(c.lower())
                index.append(i)
    return "".join(out), index


def normalise(text: str) -> str:
    return normalise_with_map(text)[0]


@dataclass(slots=True)
class QuoteMatch:
    start: int  # span in the ORIGINAL chunk text
    end: int
    score: float  # 100.0 for an exact (normalised) match
    exact: bool


def _critical_tokens(text: str) -> list[str]:
    return sorted(t for t in _WORD.findall(text) if t in _CRITICAL or any(c.isdigit() for c in t))


def _find_part(part: str, haystack: str, start_at: int) -> tuple[int, int, float] | None:
    """Locate one normalised quote part in normalised chunk text at or after start_at."""
    at = haystack.find(part, start_at)
    if at >= 0:
        return at, at + len(part), 100.0
    if len(part) < FUZZY_MIN_CHARS or len(part) > len(haystack) - start_at:
        return None
    alignment = fuzz.partial_ratio_alignment(part, haystack[start_at:], score_cutoff=FUZZY_THRESHOLD)
    if alignment is None or alignment.score < FUZZY_THRESHOLD:
        return None
    begin, end = start_at + alignment.dest_start, start_at + alignment.dest_end
    if _critical_tokens(part) != _critical_tokens(haystack[begin:end]):
        return None  # e.g. "two years" quoted where the chunk says "ten years"
    return begin, end, float(alignment.score)


def find_quote(quote: str, chunk_text: str) -> QuoteMatch | None:
    """Where `quote` occurs in `chunk_text`, or None. A quote with an ellipsis must match part by
    part, in order; the reported span then runs from the first part to the last."""
    norm_chunk, index = normalise_with_map(chunk_text)
    norm_quote = normalise(quote).strip(" \"'")
    if len(norm_quote) < MIN_QUOTE_CHARS or not norm_chunk:
        return None
    parts = [p.strip(" \"'") for p in _ELLIPSIS.split(norm_quote)]
    parts = [p for p in parts if p]
    if not parts or sum(len(p) for p in parts) < MIN_QUOTE_CHARS:
        return None
    cursor = 0
    first_start: int | None = None
    worst = 100.0
    end = 0
    for part in parts:
        if len(parts) > 1 and len(part) < 6:
            return None
        found = _find_part(part, norm_chunk, cursor)
        if found is None:
            return None
        begin, end, score = found
        first_start = begin if first_start is None else first_start
        worst = min(worst, score)
        cursor = end
    assert first_start is not None
    return QuoteMatch(start=index[first_start], end=index[end - 1] + 1, score=worst, exact=worst >= 100.0)


# ---- answer post-processing ------------------------------------------------------------------
@dataclass(slots=True)
class Citation:
    marker: int
    chunk_id: int
    document_id: str
    title: str
    heading_path: list[str]
    quote: str
    url: str
    issued_on: date | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "marker": self.marker,
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "title": self.title,
            "heading_path": list(self.heading_path),
            "quote": self.quote,
            "url": self.url,
            "issued_on": self.issued_on.isoformat() if self.issued_on else None,
        }


@dataclass(slots=True)
class VerifiedAnswer:
    markdown: str
    citations: list[Citation]
    dropped_citations: int
    dropped_sentences: int


_MARKER = re.compile(r"\[(\d{1,3})\]")
_MAX_MARKER = 999
# what a model may write as a marker: [3], [1, 2], or a chunk id such as [19873]
_ANY_MARKER = re.compile(r"\[(\d{1,9}(?:\s*[,;]\s*\d{1,9})*)\]")
_SENTENCE_END = re.compile(r"([.!?][\"')\]]*(?:\s*\[\d{1,3}\])*)\s+(?=[\"'(*_]*[A-Z0-9])")
_ABBREVIATION = re.compile(
    r"(?:\b(?:Rs|No|Nos|Sr|Dr|Mr|Ms|Mrs|St|vs|viz|etc|para|paras|Sec|Art|cl|i\.e|e\.g|cf|ibid|Ltd|Co)\.|\b[A-Z]\.|\(\w{1,4}\.|^\s*\d{1,3}\.)$"
)
_LIST_PREFIX = re.compile(r"^(\s*(?:[-*+]|\d{1,3}[.)])\s+|\s*>\s*)")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


_CITE_TAG = re.compile(r"<cite\b[^>]*>(?:\s*</cite>)?", re.IGNORECASE)
# a line that starts with a marker is the model restating its citation list under the answer
_REFERENCE_LINE = re.compile(r"^\s*(?:[-*]\s*)?\[\d{1,9}\]\s*[:(\"“'‘–-]")
_COVERAGE_NOTE = re.compile(
    r"\b(?:sources?|passages?|documents?|excerpts?)(?: provided| supplied| above| given)? (?:do|does|did) not "
    r"(?:state|specify|mention|cover|contain|say|address|provide|indicate|give|include|explain)\b",
    re.IGNORECASE,
)


def _strip_reference_list(text: str) -> str:
    """Remove what the model sometimes appends after the answer: <cite .../> tags and lines such as
    `[1] (Title): "quote"`. The citations themselves come from the structured field, not from here."""
    lines = [line for line in _CITE_TAG.sub("", text).split("\n") if not _REFERENCE_LINE.match(line)]
    return "\n".join(lines).strip()


def _is_coverage_note(sentence: str) -> bool:
    """ "The sources do not state ..." says what is missing, as the prompt asks; it states no fact
    about the regulations, has nothing to cite, and may stand next to verified content."""
    return bool(_COVERAGE_NOTE.search(sentence)) and not any(c.isdigit() for c in _MARKER.sub("", sentence))


_NUMBER_WORDS = frozenset(
    [
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "fifteen",
        "twenty",
        "thirty",
        "forty",
        "fifty",
        "sixty",
        "seventy",
        "eighty",
        "ninety",
        "hundred",
        "thousand",
        "lakh",
        "lakhs",
        "crore",
        "crores",
        "million",
        "billion",
    ]
)
_PREVIOUS_SENTENCE_END = re.compile(r"[.!?][\"')\]]*(?:\s*\[[\d,; ]+\])*\s+(?=\S)")


def _figures(text: str) -> frozenset[str]:
    """The numbers in a text, as digits or words: what distinguishes one quoted rule from another."""
    return frozenset(
        t for t in _WORD.findall(normalise(text)) if t in _NUMBER_WORDS or any(c.isdigit() for c in t)
    )


def _sentence_before(text: str, at: int) -> str:
    """The part of the sentence that a marker at offset `at` closes."""
    head = text[max(0, at - 800) : at]
    head = head[head.rfind("\n") + 1 :]
    head = _ANY_MARKER.sub(" ", head)
    ends = list(_PREVIOUS_SENTENCE_END.finditer(head))
    return head[ends[-1].end() :] if ends else head


def split_sentences(text: str) -> list[str]:
    """Split a line of prose into sentences, keeping trailing [n] markers with their sentence."""
    out: list[str] = []
    start = 0
    for match in _SENTENCE_END.finditer(text):
        head = text[start : match.end(1)]
        before_markers = re.sub(r"(?:\s*\[\d{1,3}\])+$", "", head)
        if _ABBREVIATION.search(before_markers):
            continue
        out.append(head)
        start = match.end()
    tail = text[start:]
    if tail.strip():
        out.append(tail)
    return out


def _is_structural(sentence: str) -> bool:
    """Lead-ins and headings assert nothing themselves, so they may stand without a citation."""
    s = sentence.strip()
    return not s or s.startswith("#") or s.endswith(":") or s.rstrip("*_").endswith(":")


def verify_answer(
    answer_markdown: str, raw_citations: list[dict[str, Any]], context: list[Hit]
) -> VerifiedAnswer:
    """Verify every citation against the context, then drop what is left unsupported.

    - A quote that is not in the chunk it names but is in another context chunk is re-attributed
      to that chunk (the model named the wrong id); otherwise the citation is dropped.
    - A sentence keeps only its verified markers. A sentence with none is removed, unless it is a
      heading or a lead-in ending in ":" that is followed by something that survived.
    - Markers are renumbered 1..n in order of first use; `quote` becomes the exact span of the chunk.
    """
    by_id = {h.chunk_id: h for h in context}
    # Verified citations get internal keys 1..n. A marker in the answer text is resolved to them
    # either by the marker number the model gave the citation, or, when the model wrote a chunk id
    # as the marker ("[19873]"), by the chunk it cited. Either way the quote was found in that chunk.
    verified: dict[int, tuple[Hit, str]] = {}
    keys_of_marker: dict[int, list[int]] = {}
    keys_of_chunk: dict[int, list[int]] = {}
    dropped_citations = 0
    for raw in raw_citations or []:
        try:
            marker = int(raw["marker"])
            quote = str(raw.get("quote") or "")
            cited = int(raw["chunk_id"])
        except (TypeError, ValueError, AttributeError, KeyError):
            dropped_citations += 1
            continue
        candidates = ([by_id[cited]] if cited in by_id else []) + [h for h in context if h.chunk_id != cited]
        for hit in candidates:
            match = find_quote(quote, hit.text)
            if match is not None:
                found = (hit, hit.text[match.start : match.end].strip())
                if any(verified[k] == found for k in keys_of_marker.get(marker, [])):
                    break  # the same citation given twice
                key = len(verified) + 1
                verified[key] = found
                keys_of_marker.setdefault(marker, []).append(key)
                for chunk_id in {cited, hit.chunk_id}:
                    keys_of_chunk.setdefault(chunk_id, []).append(key)
                break
        else:
            dropped_citations += 1

    source_text = _strip_reference_list(answer_markdown or "")

    def keys_for(n: int, at: int) -> list[int]:
        keys = keys_of_marker[n] if n in keys_of_marker else keys_of_chunk.get(n, [])
        if len(keys) < 2:
            return keys
        # The marker has more than one quote (one source quoted twice). Keep the quotes that carry every figure
        # of the sentence this marker closes; if none does, or it has no figure, keep them all.
        figures = _figures(_sentence_before(source_text, at))
        matching = [k for k in keys if figures and figures <= _figures(verified[k][1])]
        return matching or keys

    def resolve(m: re.Match[str]) -> str:
        numbers = [int(n) for n in re.split(r"[,;]", m.group(1))]
        if not any(n in keys_of_marker or n in by_id for n in numbers) and max(numbers) > _MAX_MARKER:
            return m.group(0)  # a bracketed number that is not a citation, e.g. "[2025]"
        keys: list[int] = []
        for n in numbers:
            for key in keys_for(n, m.start()):
                if key not in keys:
                    keys.append(key)
        return "".join(f"[{key}]" for key in keys) or "[0]"  # [0] = unverified, removed below

    text = _ANY_MARKER.sub(resolve, source_text)
    order: list[int] = []
    dropped_sentences = 0

    def clean(sentence: str) -> tuple[str, bool]:
        """Strip unverified markers; report whether a verified one remains."""
        kept = False

        def repl(m: re.Match[str]) -> str:
            nonlocal kept
            n = int(m.group(1))
            if n in verified:
                kept = True
                if n not in order:
                    order.append(n)
                return m.group(0)
            return ""

        cleaned = _MARKER.sub(repl, sentence)
        return re.sub(r"[ \t]+([.,;:!?])", r"\1", re.sub(r"[ \t]{2,}", " ", cleaned)).rstrip(), kept

    lines_out: list[tuple[str, bool]] = []  # (line, is_structural_only)
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("|"):  # a Markdown table stands or falls as a block
            block = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                block.append(lines[i])
                i += 1
            cleaned_rows = [(row, True) if _TABLE_RULE.match(row) else clean(row) for row in block]
            if any(kept for row, kept in cleaned_rows if not _TABLE_RULE.match(row)):
                lines_out.extend((row, False) for row, _ in cleaned_rows)
            else:
                dropped_sentences += sum(1 for row in block if not _TABLE_RULE.match(row))
            continue
        i += 1
        if not line.strip():
            lines_out.append(("", True))
            continue
        prefix_match = _LIST_PREFIX.match(line)
        prefix = prefix_match.group(0) if prefix_match else ""
        body = line[len(prefix) :]
        if body.lstrip().startswith("#"):
            lines_out.append((line, True))
            continue
        kept_sentences: list[str] = []
        substantive = False
        for sentence in split_sentences(body):
            cleaned, kept = clean(sentence)
            if kept:
                kept_sentences.append(cleaned.strip())
                substantive = True
            elif _is_structural(sentence) or _is_coverage_note(sentence):
                kept_sentences.append(cleaned.strip())
            else:
                dropped_sentences += 1
        if kept_sentences:
            lines_out.append((prefix + " ".join(kept_sentences), not substantive))

    # a heading or lead-in only stays if substantive content follows it before the next one
    final: list[str] = []
    for idx, (line, structural) in enumerate(lines_out):
        if not line:
            final.append(line)
            continue
        if structural:
            follows = False
            for later, later_structural in lines_out[idx + 1 :]:
                if later and not later_structural:
                    follows = True
                    break
                if later and later.lstrip().startswith("#"):
                    break
            if not follows:
                continue
        final.append(line)
    markdown = re.sub(r"\n{3,}", "\n\n", "\n".join(final)).strip()

    renumber = {old: new for new, old in enumerate(order, start=1)}
    markdown = _MARKER.sub(
        lambda m: f"[{renumber[int(m.group(1))]}]" if int(m.group(1)) in renumber else "", markdown
    )
    citations = [
        Citation(
            marker=renumber[old],
            chunk_id=hit.chunk_id,
            document_id=hit.document_id,
            title=hit.title,
            heading_path=list(hit.heading_path),
            quote=quote,
            url=hit.url,
            issued_on=hit.issued_on,
        )
        for old, (hit, quote) in ((o, verified[o]) for o in order)
    ]
    dropped_citations += sum(1 for m in verified if m not in renumber)  # verified but never used in the text
    if not citations:
        markdown = ""
    return VerifiedAnswer(
        markdown=markdown,
        citations=citations,
        dropped_citations=dropped_citations,
        dropped_sentences=dropped_sentences,
    )
