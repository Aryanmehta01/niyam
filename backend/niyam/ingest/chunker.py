"""Heading-aware chunking (SPEC §5).

Rules, in order of precedence:
1. A chunk never crosses a top-level (level-1) section boundary. For FAQs every question is a boundary,
   so one chunk is one question with its answer (split only if the answer is too long).
2. Size: aim for ~350 tokens, never more than ~520 (and never more than what the embedding model can
   see once the title and heading path are prefixed: 512 WordPiece tokens), merge pieces under ~80
   tokens with a neighbour from the same section.
3. Clauses: blocks are packed whole. When a chunk is full, the break moves back to the start of the
   last top-level numbered clause ("12.", "4.1") when that leaves a reasonably full chunk, so sub-clauses
   stay with their parent; a lead-in line ending in ":" stays with what follows.
4. Overlap (~15% of the target) is added only when a break falls inside one heading's text and not at a
   clause boundary: the next chunk starts with the last sentences of the previous one.
5. Tables are kept whole when they fit; otherwise they are split by rows and every piece repeats the
   caption and header rows. Footnotes referenced in a chunk are appended to it.

`embed_text = title [+ entity] + "\\n" + " > ".join(heading_path) + "\\n" + text`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from niyam.types import Block, ChunkRecord, ParsedDocument

from .tokens import count_many, count_tokens

CHUNKER_VERSION = 4
TARGET_TOKENS = 350
HARD_MAX_TOKENS = 520
MIN_TOKENS = 80
OVERLAP_FRACTION = 0.15
MODEL_MAX_TOKENS = 512  # bge-small-en-v1.5 sequence length, including [CLS]/[SEP]
LONG_FOOTNOTE_TOKENS = 120  # longer footnotes go to a "Footnotes" section instead of being attached

_CLAUSE_RE = re.compile(r"^\d{1,3}(\.\d{1,3})*\.?$")
_SENT_SPLIT = re.compile(r"(?<=[.;?!:])\s+(?=[\"'“‘(\[A-Z0-9])")
_FN_REF = re.compile(r"\[\^([\w*]+)\]")


@dataclass
class Atom:
    text: str
    tokens: int
    path: tuple[str, ...]
    seg: int
    kind: str
    start: int
    end: int
    number: str | None = None
    glue_next: bool = False
    clause_start: bool = False
    footnotes: tuple[str, ...] = ()
    overlap: bool = False
    split: str | None = None
    anchor: str | None = None


@dataclass
class _Section:
    path_top: tuple[str, ...]
    raw: list[tuple[Block, tuple[str, ...], int, int, str | None]] = field(
        default_factory=list
    )  # block, path, seg, offset, anchor


def entity_in_title(entity: str | None, title: str) -> bool:
    if not entity:
        return True

    def norm(s: str) -> str:
        return re.sub(
            r"[^a-z0-9 ]+",
            " ",
            s.lower().replace("co-op ", "co-operative ").replace("co-op.", "co-operative"),
        )

    t = norm(title)
    words = [w for w in norm(entity).split() if w not in ("and", "of", "the", "to")]
    return all(w in t or w.rstrip("s") in t for w in words)


def title_line(doc: ParsedDocument) -> str:
    """The document title as embedded. Near-identical directions exist once per entity type, so the
    entity is appended when the title does not already name it."""
    entity = doc.meta.get("entity")
    if entity and not entity_in_title(entity, doc.title):
        return f"{doc.title} [{entity}]"
    return doc.title


def _split_sentences(text: str) -> list[str]:
    parts: list[str] = []
    for line in text.split("\n"):
        line = line.strip()
        if line:
            parts.extend(p for p in _SENT_SPLIT.split(line) if p.strip())
    return parts


def _word_windows(text: str, max_tokens: int) -> list[str]:
    words = text.split(" ")
    out: list[str] = []
    cur: list[str] = []
    for w in words:
        cur.append(w)
        if count_tokens(" ".join(cur)) > max_tokens and len(cur) > 1:
            cur.pop()
            out.append(" ".join(cur))
            cur = [w]
    if cur:
        out.append(" ".join(cur))
    return out


def _pack_texts(units: list[str], unit_tokens: list[int], budget: int, max_tokens: int) -> list[str]:
    out: list[str] = []
    cur: list[str] = []
    cur_t = 0
    for u, t in zip(units, unit_tokens, strict=True):
        if t > max_tokens:
            if cur:
                out.append(" ".join(cur))
                cur, cur_t = [], 0
            out.extend(_word_windows(u, budget))
            continue
        if cur and cur_t + t > budget:
            out.append(" ".join(cur))
            cur, cur_t = [], 0
        cur.append(u)
        cur_t += t
    if cur:
        out.append(" ".join(cur))
    return out


def _locate(haystack: str, needle: str, cursor: int) -> tuple[int, int]:
    probe = needle[:40]
    i = haystack.find(probe, cursor)
    if i < 0:
        i = cursor
    return i, min(len(haystack), i + len(needle))


class Chunker:
    def __init__(
        self,
        target: int = TARGET_TOKENS,
        hard_max: int = HARD_MAX_TOKENS,
        min_tokens: int = MIN_TOKENS,
        overlap_fraction: float = OVERLAP_FRACTION,
        model_max: int = MODEL_MAX_TOKENS,
    ) -> None:
        self.target = target
        self.hard_max = hard_max
        self.min_tokens = min_tokens
        self.overlap_fraction = overlap_fraction
        self.model_max = model_max

    # ---- public ------------------------------------------------------------------------------
    def chunk(self, doc: ParsedDocument) -> list[ChunkRecord]:
        is_faq = doc.source_type == "faq"
        tline = title_line(doc)
        footnotes = {b.number: b.text for b in doc.blocks if b.kind == "footnote" and b.number}
        fn_tokens = dict(zip(footnotes, count_many(list(footnotes.values())), strict=True))
        referenced: set[str] = set()
        for b in doc.blocks:
            if b.kind != "footnote":
                referenced.update(_FN_REF.findall(b.text))
        self._fn_text = {n: t for n, t in footnotes.items() if fn_tokens[n] <= LONG_FOOTNOTE_TOKENS}
        self._fn_tokens = {n: fn_tokens[n] + 4 for n in self._fn_text}

        sections = self._sections(doc, is_faq, referenced, fn_tokens)
        records: list[ChunkRecord] = []
        for sec in sections:
            # FAQ chunks also repeat the question at the top of their text.
            prefix_tokens = max(
                count_tokens(tline + "\n" + " > ".join(p) + "\n" + (p[-1] + "\n\n" if is_faq and p else ""))
                for _, p, _, _, _ in sec.raw
            )
            max_eff = max(160, min(self.hard_max, self.model_max - 2 - prefix_tokens))
            target = min(self.target, int(max_eff * 0.8))
            atoms = self._atoms(sec, target, max_eff)
            if not atoms:
                continue
            groups = self._pack(atoms, target, max_eff)
            groups = self._merge_small(groups, max_eff)
            for g in groups:
                records.append(self._render(doc, tline, g, len(records), is_faq))
        return records

    # ---- sections ----------------------------------------------------------------------------
    def _sections(
        self, doc: ParsedDocument, is_faq: bool, referenced: set[str], fn_tokens: dict[str, int]
    ) -> list[_Section]:
        sections: list[_Section] = []
        stack: list[tuple[int, str, str | None]] = []
        seg = 0
        offset = 0
        current: _Section | None = None
        for b in doc.blocks:
            start = offset
            offset += len(b.text) + 2
            if b.kind == "heading":
                level = max(1, b.level)
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, b.text, b.anchor))
                seg += 1
                if level == 1 or is_faq:
                    current = None
                continue
            if b.kind == "footnote":
                continue
            path = tuple(t for _, t, _ in stack)
            anchor = next((a for _, _, a in reversed(stack) if a), None)
            if current is None:
                current = _Section(path[:1] if path else ())
                sections.append(current)
            current.raw.append((b, path, seg, start, anchor))
        # Footnotes that no text refers to, and footnotes too long to attach, get their own section.
        offset = 0
        tail = _Section(("Footnotes",))
        for b in doc.blocks:
            start = offset
            offset += len(b.text) + 2
            if (
                b.kind == "footnote"
                and b.number
                and (b.number not in referenced or fn_tokens.get(b.number, 0) > LONG_FOOTNOTE_TOKENS)
            ):
                tail.raw.append(
                    (Block("paragraph", f"[^{b.number}] {b.text}"), ("Footnotes",), seg + 1, start, b.anchor)
                )
            elif b.kind == "footnote" and not b.number:
                tail.raw.append((Block("paragraph", b.text), ("Footnotes",), seg + 1, start, b.anchor))
        if tail.raw:
            sections.append(tail)
        return sections

    # ---- atoms -------------------------------------------------------------------------------
    def _atoms(self, sec: _Section, target: int, max_eff: int) -> list[Atom]:
        texts = [b.text for b, *_ in sec.raw]
        toks = count_many(texts)
        atoms: list[Atom] = []
        prev_seg = None
        for (b, path, seg, start, anchor), t in zip(sec.raw, toks, strict=True):
            number = b.number
            new_seg = seg != prev_seg
            clause = bool(number and _CLAUSE_RE.match(number)) or new_seg
            prev_seg = seg
            if new_seg and len(path) > len(sec.path_top):
                # The sub-heading may be printed inline in the chunk text: count it with its first block.
                t += count_tokens(path[-1]) + 2
            fns = tuple(dict.fromkeys(n for n in _FN_REF.findall(b.text) if n in self._fn_text))
            base = Atom(
                b.text,
                t,
                path,
                seg,
                b.kind,
                start,
                start + len(b.text),
                number=number,
                clause_start=clause,
                footnotes=fns,
                anchor=anchor,
            )
            fn_cost = sum(self._fn_tokens[n] for n in fns)
            if t + fn_cost <= max_eff:
                base.glue_next = self._glue(b, t)
                atoms.append(base)
                continue
            # Leave room for the footnotes a piece may carry (all of the block's, to be safe).
            room = max(max_eff // 2, max_eff - fn_cost)
            pieces = (
                self._split_table(b, room)
                if b.kind == "table"
                else self._split_text(b, min(target, room), room)
            )
            cursor = 0
            for k, (ptext, how, first_unit) in enumerate(pieces):
                s, e = _locate(b.text, first_unit, cursor)
                if how == "table_rows":
                    last = ptext.split("\n")[-1]
                    e = b.text.find(last, s)
                    e = e + len(last) if e >= 0 else s + len(first_unit)
                cursor = max(cursor, s + 1)
                pf = tuple(dict.fromkeys(n for n in _FN_REF.findall(ptext) if n in self._fn_text))
                atoms.append(
                    Atom(
                        ptext,
                        count_tokens(ptext),
                        path,
                        seg,
                        b.kind,
                        start + s,
                        start + e,
                        number=number if k == 0 else None,
                        clause_start=clause if k == 0 else False,
                        footnotes=pf,
                        split=how,
                        anchor=anchor,
                    )
                )
        return atoms

    @staticmethod
    def _glue(b: Block, tokens: int) -> bool:
        if b.kind != "paragraph":
            return False
        t = b.text.rstrip()
        if t.endswith((":", ":-", "–", "-", "namely", "following")):
            return True
        # A short line without terminal punctuation reads as an inline sub-heading.
        return tokens < 25 and not t.endswith((".", ";", ",", "?", ")", "”", '"')) and "\n" not in t

    def _split_text(self, b: Block, target: int, max_eff: int) -> list[tuple[str, str, str]]:
        units = _split_sentences(b.text)
        pieces = _pack_texts(units, count_many(units), target, max_eff)
        return [(p, "sentences", p[:60]) for p in pieces]

    def _split_table(self, b: Block, max_eff: int) -> list[tuple[str, str, str]]:
        lines = b.text.split("\n")
        sep = next((i for i, ln in enumerate(lines) if re.fullmatch(r"\|( --- \|)+", ln.strip())), None)
        if sep is not None:
            header, body = lines[: sep + 1], lines[sep + 1 :]
        else:
            k = 0
            while k < len(lines) and not lines[k].startswith("|"):
                k += 1
            header, body = lines[:k], lines[k:]
        header_text = "\n".join(header)
        h_tok = count_tokens(header_text) if header else 0
        if h_tok > max_eff // 2:  # absurd header: do not repeat it
            header, header_text, h_tok = [], "", 0
        budget = max_eff - h_tok - 2
        row_toks = count_many(body)
        pieces: list[str] = []
        cur: list[str] = []
        cur_t = 0
        for row, t in zip(body, row_toks, strict=True):
            if t > budget:
                if cur:
                    pieces.append("\n".join(cur))
                    cur, cur_t = [], 0
                pieces.extend(_word_windows(row, budget))
                continue
            if cur and cur_t + t > budget:
                pieces.append("\n".join(cur))
                cur, cur_t = [], 0
            cur.append(row)
            cur_t += t
        if cur:
            pieces.append("\n".join(cur))
        if not pieces:
            return [(b.text, "table_rows", b.text[:60])]
        return [
            ((header_text + "\n" + p) if header_text else p, "table_rows", p.split("\n")[0][:60])
            for p in pieces
        ]

    # ---- packing -----------------------------------------------------------------------------
    def _cost(self, atoms: list[Atom]) -> int:
        fns = dict.fromkeys(n for a in atoms for n in a.footnotes)
        return (
            sum(a.tokens for a in atoms) + sum(self._fn_tokens[n] for n in fns) + 2 * max(0, len(atoms) - 1)
        )

    def _overlap_atom(self, prev: Atom) -> Atom | None:
        if prev.kind == "table":
            return None
        budget = int(self.target * self.overlap_fraction)
        sents = _split_sentences(prev.text)
        if len(sents) < 2:
            return None
        picked: list[str] = []
        total = 0
        for s in reversed(sents[1:]):
            t = count_tokens(s)
            if total + t > budget:
                break
            picked.insert(0, s)
            total += t
        if not picked:
            return None
        text = " ".join(picked)
        i = prev.text.rfind(picked[0][:30])
        start = prev.start + max(0, i)
        return Atom(
            text, total, prev.path, prev.seg, prev.kind, start, prev.end, overlap=True, anchor=prev.anchor
        )

    def _pack(self, atoms: list[Atom], target: int, max_eff: int) -> list[list[Atom]]:
        groups: list[list[Atom]] = []
        cur: list[Atom] = []
        for a in atoms:
            if not cur:
                cur = [a]
                continue
            new_cost = self._cost([*cur, a])
            cur_cost = self._cost(cur)
            if new_cost <= target or (
                new_cost <= max_eff and (cur_cost < self.min_tokens or cur[-1].glue_next)
            ):
                cur.append(a)
                continue
            j = self._best_break(cur, a, target, max_eff)
            emitted, carry = cur[:j], cur[j:]
            groups.append(emitted)
            nxt = [*carry, a]
            if not carry and not a.clause_start and a.seg == emitted[-1].seg:
                ov = self._overlap_atom(emitted[-1])
                if ov is not None and self._cost([ov, a]) <= max_eff:
                    nxt = [ov, a]
            if len(nxt) > 1 and self._cost(nxt) > max_eff:  # safety net; carry/overlap are budgeted above
                if not all(x.overlap for x in nxt[:-1]):
                    groups.append(nxt[:-1])
                nxt = [nxt[-1]]
            cur = nxt
        if cur:
            groups.append(cur)
        return groups

    def _best_break(self, cur: list[Atom], nxt: Atom, target: int, max_eff: int) -> int:
        if nxt.clause_start and not cur[-1].glue_next:
            return len(cur)
        floor = max(self.min_tokens, int(target * 0.5))
        for j in range(len(cur) - 1, 0, -1):
            if cur[j].clause_start and not cur[j - 1].glue_next and not cur[j].overlap:
                if self._cost(cur[:j]) >= floor and self._cost([*cur[j:], nxt]) <= target:
                    return j
                break
        if cur[-1].glue_next and len(cur) > 1 and self._cost(cur[:-1]) >= self.min_tokens:
            return len(cur) - 1
        return len(cur)

    def _merge_small(self, groups: list[list[Atom]], max_eff: int) -> list[list[Atom]]:
        out: list[list[Atom]] = []
        i = 0
        while i < len(groups):
            g = groups[i]
            if self._cost(g) < self.min_tokens:
                if i + 1 < len(groups):
                    nxt = [a for a in groups[i + 1] if not a.overlap]
                    if self._cost(g + nxt) <= max_eff:
                        groups[i + 1] = g + nxt
                        i += 1
                        continue
                if out:
                    cand = out[-1] + [a for a in g if not a.overlap]
                    if self._cost(cand) <= max_eff:
                        out[-1] = cand
                        i += 1
                        continue
            out.append(g)
            i += 1
        return out

    # ---- render ------------------------------------------------------------------------------
    def _render(
        self, doc: ParsedDocument, tline: str, atoms: list[Atom], ordinal: int, is_faq: bool
    ) -> ChunkRecord:
        paths = [a.path for a in atoms]
        common: list[str] = []
        for parts in zip(*paths, strict=False):
            if all(p == parts[0] for p in parts):
                common.append(parts[0])
            else:
                break
        if is_faq and len(set(paths)) == 1:
            common = list(paths[0])
        pieces: list[str] = []
        prev_path: tuple[str, ...] = tuple(common)
        for k, a in enumerate(atoms):
            if len(a.path) > len(common) and (k == 0 or a.path != prev_path):
                for depth in range(len(common), len(a.path)):
                    if k == 0 or depth >= len(prev_path) or prev_path[depth] != a.path[depth]:
                        pieces.append(a.path[depth])
            prev_path = a.path
            pieces.append(a.text)
        body = "\n\n".join(pieces)
        if is_faq and common:
            body = common[-1] + "\n\n" + body
        fns = list(dict.fromkeys(n for a in atoms for n in a.footnotes))
        not_attached: list[str] = []
        if fns:
            # Never let attached footnotes push a chunk past the hard maximum.
            budget = self.hard_max - count_tokens(body)
            lines = []
            for n in fns:
                cost = self._fn_tokens[n]
                if cost <= budget:
                    lines.append(f"[^{n}] {self._fn_text[n]}")
                    budget -= cost
                else:
                    not_attached.append(n)
            if lines:
                body += "\n\n" + "\n".join(lines)
        heading_path = list(common)
        embed_text = tline + "\n" + (" > ".join(heading_path) + "\n" if heading_path else "") + body
        real = [a for a in atoms if not a.overlap] or atoms
        section_no = next(
            (a.number.rstrip(".") for a in real if a.number and _CLAUSE_RE.match(a.number)), None
        )
        if section_no is None:
            section_no = next((a.number for a in real if a.number), None)
        meta = {
            "entity": doc.meta.get("entity"),
            "footnotes": [n for n in fns if n not in not_attached],
            "footnotes_not_attached": not_attached,
            "has_table": any(a.kind == "table" for a in atoms),
            "split": next((a.split for a in atoms if a.split), None),
            "overlap_tokens": sum(a.tokens for a in atoms if a.overlap),
            "anchor": next((a.anchor for a in reversed(real) if a.anchor), None),
            "chunker_version": CHUNKER_VERSION,
        }
        return ChunkRecord(
            document_id=doc.id,
            ordinal=ordinal,
            heading_path=heading_path,
            text=body,
            embed_text=embed_text,
            token_count=count_tokens(body),
            section_no=section_no,
            char_start=min(a.start for a in real),
            char_end=max(a.end for a in real),
            meta=meta,
        )


def chunk_document(doc: ParsedDocument, **kwargs: int | float) -> list[ChunkRecord]:
    return Chunker(**kwargs).chunk(doc)  # type: ignore[arg-type]


def embed_token_count(rec: ChunkRecord) -> int:
    return count_tokens(rec.embed_text)


__all__ = ["Chunker", "chunk_document", "title_line", "entity_in_title", "embed_token_count", "replace"]
