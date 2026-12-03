"""Golden-set authoring kit: a seeded, stratified sample of chunks written as authoring packets.

Strata = (source_type, department, issue-year bucket, heading depth). Allocation across source types is
proportional to sqrt(eligible chunks) (so FAQs and master circulars are not drowned by notifications),
via largest remainders; inside a source type we round-robin over its sub-strata in a seeded random order,
taking at most one chunk per document until every document has been used once.
Boilerplate and very short chunks are skipped (see ``is_eligible``).
"""

from __future__ import annotations

import json
import math
import random
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from niyam.evals.corpus import Corpus, CorpusChunk, CorpusDocument

MIN_TOKENS = 80
_CIRCULAR_LIST = re.compile(r"\|\s*circular\s+no\.?\s*\|", re.IGNORECASE)
_BOILER = re.compile(
    r"yours faithfully|please acknowledge|acknowledge receipt|\bsd/-|name of the (bank|applicant)|"
    r"list of (the )?circulars (repealed|consolidated|withdrawn)|this master (direction|circular) consolidates|"
    r"chief general manager[- ]in[- ]charge\s*$|^\s*(annex(ure)?|appendix)\s*[-\dIVX]*\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def is_eligible(c: CorpusChunk, min_tokens: int = MIN_TOKENS) -> bool:
    if c.token_count < min_tokens:
        return False
    if _CIRCULAR_LIST.search(c.text):  # appendix tables listing consolidated/repealed circulars
        return False
    text = c.text
    if len(_BOILER.findall(text)) >= 1 and c.token_count < 200:
        return False
    letters = sum(ch.isalpha() for ch in text)
    # mostly numbers/punctuation and not a table -> skip
    return not (letters / max(1, len(text)) < 0.45 and "|" not in text)


def year_bucket(d: date | None) -> str:
    if d is None:
        return "unknown"
    y = d.year
    return "<=2015" if y <= 2015 else "2016-2019" if y <= 2019 else "2020-2022" if y <= 2022 else "2023+"


def depth_bucket(path: list[str]) -> str:
    n = len(path)
    return "0-1" if n <= 1 else "2" if n == 2 else "3+"


def suggest_types(text: str) -> list[str]:
    t = text.lower()
    out = []
    if re.search(r"\d+(\.\d+)?\s*(per cent|%|days?|months?|years?|lakh|crore|₹|rs\.?)", t):
        out.append("numeric")
    if re.search(r"\bmeans\b|\bshall mean\b|\bis defined as\b|\brefers to\b", t):
        out.append("definition")
    if re.search(
        r"\bshall (submit|furnish|report|obtain|apply)\b|\bprocedure\b|\bsteps?\b|\bapplication\b", t
    ):
        out.append("procedural")
    out.append("factual")
    return out


@dataclass(slots=True)
class _Cand:
    chunk: CorpusChunk
    doc: CorpusDocument
    stratum: tuple[str, str, str, str]


def _allocate(sizes: dict[str, int], n: int) -> dict[str, int]:
    w = {k: math.sqrt(v) for k, v in sizes.items() if v > 0}
    tot = sum(w.values())
    if not tot:
        return {}
    raw = {k: n * x / tot for k, x in w.items()}
    alloc = {k: min(sizes[k], int(v)) for k, v in raw.items()}
    rem = sorted(raw, key=lambda k: (-(raw[k] - int(raw[k])), k))
    i = 0
    while sum(alloc.values()) < min(n, sum(sizes.values())) and i < 10 * len(rem) + n:
        k = rem[i % len(rem)]
        if alloc[k] < sizes[k]:
            alloc[k] += 1
        i += 1
    return alloc


def draw(
    corpus: Corpus, n: int, seed: int, min_tokens: int = MIN_TOKENS
) -> tuple[list[_Cand], dict[str, Any]]:
    rng = random.Random(seed)
    docs = {d.id: d for d in corpus.all_documents()}
    cands = [
        _Cand(
            c,
            docs[c.document_id],
            (
                docs[c.document_id].source_type,
                docs[c.document_id].department or "unknown",
                year_bucket(docs[c.document_id].issued_on),
                depth_bucket(c.heading_path),
            ),
        )
        for c in corpus.all_chunks()
        if c.document_id in docs and is_eligible(c, min_tokens)
    ]
    by_type: dict[str, list[_Cand]] = defaultdict(list)
    for c in cands:
        by_type[c.stratum[0]].append(c)
    alloc = _allocate({k: len(v) for k, v in by_type.items()}, n)
    picked: list[_Cand] = []
    for st in sorted(alloc):
        strata: dict[tuple, list[_Cand]] = defaultdict(list)
        for c in by_type[st]:
            strata[c.stratum].append(c)
        keys = sorted(strata)
        rng.shuffle(keys)
        for k in keys:
            rng.shuffle(strata[k])
        used_docs: set[str] = set()
        got: list[_Cand] = []
        for pass_ in (0, 1, 2):
            progress = True
            while len(got) < alloc[st] and progress:
                progress = False
                for k in keys:
                    if len(got) >= alloc[st]:
                        break
                    pool = strata[k]
                    for i, c in enumerate(pool):
                        if pass_ == 0 and c.doc.id in used_docs:
                            continue
                        got.append(pool.pop(i))
                        used_docs.add(c.doc.id)
                        progress = True
                        break
            if len(got) >= alloc[st]:
                break
        picked.extend(got)
    rng.shuffle(picked)
    meta = {
        "seed": seed,
        "n_requested": n,
        "n_drawn": len(picked),
        "eligible_chunks": len(cands),
        "allocation_by_source_type": alloc,
        "min_tokens": min_tokens,
        "strata_drawn": sorted({"/".join(c.stratum) for c in picked}),
    }
    return picked, meta


def _neighbours(corpus: Corpus, c: CorpusChunk) -> dict[str, Any]:
    sib = corpus.chunks_of(c.document_id)
    by_ord = {s.ordinal: s for s in sib}
    out = {}
    for name, o in (("prev", c.ordinal - 1), ("next", c.ordinal + 1)):
        s = by_ord.get(o)
        out[name] = None if s is None else {"chunk_id": s.id, "heading_path": s.heading_path, "text": s.text}
    return out


def write_packets(
    corpus: Corpus, out_dir: Path, n: int, seed: int, min_tokens: int = MIN_TOKENS
) -> dict[str, Any]:
    picked, meta = draw(corpus, n, seed, min_tokens)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in list(out_dir.glob("p*.json")) + list(out_dir.glob("p*.md")):
        old.unlink()
    for i, c in enumerate(picked, 1):
        pid = f"p{i:03d}"
        d = c.doc
        packet = {
            "packet_id": pid,
            "stratum": dict(zip(("source_type", "department", "year", "depth"), c.stratum, strict=True)),
            "document": {
                "id": d.id,
                "title": d.title,
                "source_type": d.source_type,
                "department": d.department,
                "issued_on": d.issued_on.isoformat() if d.issued_on else None,
                "url": d.url,
                "reference_no": d.reference_no,
            },
            "chunk": {
                "id": c.chunk.id,
                "ordinal": c.chunk.ordinal,
                "heading_path": c.chunk.heading_path,
                "section_no": c.chunk.section_no,
                "token_count": c.chunk.token_count,
                "text": c.chunk.text,
            },
            "neighbours": _neighbours(corpus, c.chunk),
            "suggested_types": suggest_types(c.chunk.text),
            "template": {
                "id": "",
                "question": "",
                "type": "",
                "gold": [{"document_id": d.id, "passage": ""}],
                "reference_answer": "",
                "notes": f"packet {pid}",
            },
        }
        (out_dir / f"{pid}.json").write_text(
            json.dumps(packet, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (out_dir / f"{pid}.md").write_text(_md(packet), encoding="utf-8")
    meta["corpus"] = corpus.counts()
    (out_dir / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def _md(p: dict[str, Any]) -> str:
    d, c, nb = p["document"], p["chunk"], p["neighbours"]
    lines = [
        f"# {p['packet_id']} — {d['title']}",
        "",
        f"- document_id: `{d['id']}` · {d['source_type']} · {d['department'] or 'department unknown'} · "
        f"issued {d['issued_on'] or '?'} · ref {d['reference_no'] or '-'}",
        f"- url: {d['url']}",
        f"- section: {' > '.join(c['heading_path']) or '(top)'} · chunk {c['id']} (ordinal {c['ordinal']}, {c['token_count']} tokens)",
        f"- suggested types: {', '.join(p['suggested_types'])}",
        "",
        "## Chunk (copy gold passages verbatim from here or from a neighbour)",
        "",
        c["text"],
        "",
    ]
    for name in ("prev", "next"):
        s = nb.get(name)
        lines += [f"## {name} chunk", "", s["text"] if s else "(none)", ""]
    return "\n".join(lines)
