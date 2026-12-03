"""Context selection: drop near-identical chunks and cap the number of chunks per document."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace

from rapidfuzz import fuzz

from niyam.config import get_settings
from niyam.types import Hit

NEAR_DUPLICATE_RATIO = 92.0  # rapidfuzz ratio (0..100) on normalised text
_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _WS.sub(" ", text).strip().lower()


def near_duplicate(a: str, b: str, threshold: float = NEAR_DUPLICATE_RATIO) -> bool:
    """True when two chunk texts are the same passage up to small edits (e.g. the same paragraph
    re-issued in a later circular). Overlapping neighbours (~15% shared text) are not duplicates."""
    a, b = _norm(a), _norm(b)
    if a == b:
        return True
    shorter, longer = sorted((len(a), len(b)))
    if longer == 0 or shorter / longer < threshold / 100.0:
        return False  # ratio cannot reach the threshold
    return fuzz.ratio(a, b, score_cutoff=threshold) >= threshold


# ---- twins: the same provision issued once per regulated-entity type -----------------------------
# The November 2025 consolidation re-issued most provisions in one Direction per entity type
# (Commercial Banks, NBFCs, Payments Banks, ...). The copies differ in a few words and in where the
# chunk boundaries fall, so they are not near-duplicates, and they must not be merged: a rule can
# differ by entity. They are only stopped from filling the whole context.
TWIN_CONTAINMENT = 0.8  # share of the shorter chunk's word 3-grams found in the other chunk
TWIN_MIN_SIZE_RATIO = 0.5  # shorter / longer, in 3-grams: a short excerpt of a long chunk is not a twin
DEFAULT_TWIN_CAP = 2
_WORD = re.compile(r"[a-z0-9]+")
_QUANTITY = re.compile(
    r"(?:₹|rs\.?|usd|inr)\s*[\d,.]*\d(?:\s*(?:crore|lakh|million|billion))?"
    r"|\b(?:\d[\d,.]*|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|thirty|sixty|ninety)"
    r"\s*(?:per\s*cent|percent|%|crore|lakh|years?|months?|days?|weeks?|hours?)",
    re.IGNORECASE,
)


def twin_cap_setting() -> int:
    """CONTEXT_TWIN_CAP: how many near-identical provisions from different documents may enter the
    context (0 disables). Read from Settings when it has the field, else from the environment."""
    value = getattr(get_settings(), "context_twin_cap", None)
    if value is None:
        value = os.environ.get("CONTEXT_TWIN_CAP", "").strip() or DEFAULT_TWIN_CAP
    return max(0, int(value))


def _shingles(text: str, n: int = 3) -> frozenset[tuple[str, ...]]:
    words = _WORD.findall(text.lower())
    return frozenset(tuple(words[i : i + n]) for i in range(len(words) - n + 1))


def _quantities(text: str) -> frozenset[str]:
    """Amounts, percentages and periods as written ("₹10crore", "twoyear"): what makes a rule differ."""
    return frozenset(_WS.sub("", m.group(0).lower()).rstrip("s") for m in _QUANTITY.finditer(text))


@dataclass(slots=True)
class _Profile:
    document_id: str
    shingles: frozenset[tuple[str, ...]]
    quantities: frozenset[str]


def _profile(hit: Hit) -> _Profile:
    return _Profile(hit.document_id, _shingles(hit.text), _quantities(hit.text))


def _twins(a: _Profile, b: _Profile) -> bool:
    if a.document_id == b.document_id:
        return False
    small, large = sorted((len(a.shingles), len(b.shingles)))
    if small == 0 or small / large < TWIN_MIN_SIZE_RATIO:
        return False
    if len(a.shingles & b.shingles) / small < TWIN_CONTAINMENT:
        return False
    # Same wording with a different amount or period is a different rule, not a twin.
    return a.quantities <= b.quantities or b.quantities <= a.quantities


def is_twin(a: Hit, b: Hit) -> bool:
    """True when two chunks from different documents state the same provision in near-identical
    words and with the same amounts and periods."""
    return _twins(_profile(a), _profile(b))


def select_context(
    hits: list[Hit],
    top_k: int,
    *,
    dedupe: bool = True,
    max_per_document: int = 0,
    twin_cap: int = 0,
) -> list[Hit]:
    """Walk the ranking best-first; keep a hit unless it duplicates a kept one, its document is full,
    or `twin_cap` kept hits from other documents already state the same provision.

    Returns copies re-ranked 1..n. `max_per_document <= 0` and `twin_cap <= 0` mean no cap."""
    kept: list[Hit] = []
    profiles: list[_Profile] = []
    per_doc: dict[str, int] = {}
    for hit in hits:
        if len(kept) >= top_k:
            break
        if max_per_document > 0 and per_doc.get(hit.document_id, 0) >= max_per_document:
            continue
        if dedupe and any(near_duplicate(hit.text, k.text) for k in kept):
            continue
        profile = _profile(hit) if twin_cap > 0 else None
        if profile is not None and sum(_twins(profile, p) for p in profiles) >= twin_cap:
            continue
        if profile is not None:
            profiles.append(profile)
        per_doc[hit.document_id] = per_doc.get(hit.document_id, 0) + 1
        kept.append(replace(hit, rank=len(kept) + 1))
    return kept
