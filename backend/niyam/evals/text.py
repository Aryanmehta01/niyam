"""Text normalisation and tokenisation shared by the golden-set linter and relevance matching."""

from __future__ import annotations

import re
import unicodedata

_WS = re.compile(r"\s+")
_TOKEN = re.compile(r"[a-z0-9]+(?:[.,'][a-z0-9]+)*")

# Typographic characters that PDF/HTML extraction swaps freely; folding them keeps "verbatim" honest
# without failing on a curly quote.
_FOLD = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "‚": "'",
        "‛": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "‐": "-",
        "‑": "-",
        "‒": "-",
        "–": "-",
        "—": "-",
        "−": "-",
        " ": " ",
        "​": "",
        "﻿": "",
    }
)


def normalize_ws(text: str) -> str:
    """NFKC, fold typographic quotes/dashes, collapse all whitespace runs to one space, strip."""
    text = unicodedata.normalize("NFKC", text).translate(_FOLD)
    return _WS.sub(" ", text).strip()


def tokens(text: str) -> list[str]:
    """Lower-cased word tokens; keeps numbers like 12.3, 1,00,000 and o'clock together."""
    return _TOKEN.findall(normalize_ws(text).lower())


def longest_common_run(a: list[str], b: list[str]) -> int:
    """Length of the longest contiguous token run shared by a and b (O(len(a)*len(b)), fine for prose)."""
    if not a or not b:
        return 0
    best = 0
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0] * (len(b) + 1)
        for j, y in enumerate(b, start=1):
            if x == y:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best
