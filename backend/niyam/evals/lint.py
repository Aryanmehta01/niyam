"""Golden-set linter: schema, ids, verbatim anchoring in the DB, wording leakage, distribution."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from niyam.evals.corpus import Corpus, passage_in_document
from niyam.evals.golden import QUESTION_TYPES, GoldenLoadError, GoldenSet, load_golden
from niyam.evals.matching import DEFAULT_MIN_RUN, MatchParams, covered_positions
from niyam.evals.text import longest_common_run, tokens


@dataclass(slots=True)
class LintConfig:
    max_shared_ngram: int = 5  # question may share at most this many consecutive tokens with a passage
    min_total: int = 90
    min_unanswerable: int = 12
    min_share_per_answerable_type: float = 0.08
    draft: bool = False  # size/distribution rules become warnings
    match: MatchParams = field(default_factory=MatchParams)


@dataclass(slots=True)
class LintReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)
    golden: GoldenSet | None = None

    @property
    def ok(self) -> bool:
        return not self.errors

    def render(self) -> str:
        lines = [*(f"INFO  {m}" for m in self.info), *(f"WARN  {m}" for m in self.warnings)]
        lines += [f"ERROR {m}" for m in self.errors]
        lines.append(
            f"{'OK' if self.ok else 'FAILED'}: {len(self.errors)} error(s), {len(self.warnings)} warning(s)"
        )
        return "\n".join(lines)


def lint(path: Path, corpus: Corpus | None, cfg: LintConfig | None = None) -> LintReport:
    cfg = cfg or LintConfig()
    rep = LintReport()
    try:
        gs = load_golden(path)
    except GoldenLoadError as e:
        rep.errors.extend(e.errors)
        return rep
    rep.golden = gs
    _distribution(gs, cfg, rep)
    _leakage(gs, cfg, rep)
    _near_duplicates(gs, rep)
    if corpus is None:
        rep.warnings.append("database checks skipped (no corpus): gold passages NOT verified verbatim")
    else:
        _anchoring(gs, corpus, cfg, rep)
    _review_file(path, gs, rep)
    return rep


def _size_issue(rep: LintReport, cfg: LintConfig, msg: str) -> None:
    (rep.warnings if cfg.draft else rep.errors).append(msg)


def _distribution(gs: GoldenSet, cfg: LintConfig, rep: LintReport) -> None:
    bt = gs.by_type()
    rep.info.append(
        f"{gs.n} questions, version {gs.version}: " + ", ".join(f"{t}={bt[t]}" for t in QUESTION_TYPES)
    )
    if gs.n < cfg.min_total:
        _size_issue(rep, cfg, f"only {gs.n} questions; need >= {cfg.min_total}")
    if bt["unanswerable"] < cfg.min_unanswerable:
        _size_issue(rep, cfg, f"only {bt['unanswerable']} unanswerable; need >= {cfg.min_unanswerable}")
    for t in QUESTION_TYPES:
        if t != "unanswerable" and gs.n and bt[t] / gs.n < cfg.min_share_per_answerable_type:
            rep.warnings.append(
                f"type {t} is {bt[t]}/{gs.n} (< {cfg.min_share_per_answerable_type:.0%}); skewed set"
            )
    docs = {g.document_id for q in gs.questions for g in q.gold}
    rep.info.append(f"gold passages span {len(docs)} distinct documents")
    per_doc: dict[str, set[str]] = {}
    for q in gs.questions:
        for g in q.gold:
            per_doc.setdefault(g.document_id, set()).add(q.id)
    for d, ids in sorted(per_doc.items()):
        if len(ids) > 3:
            rep.warnings.append(f"document {d} supplies {len(ids)} questions (> 3): {sorted(ids)}")


def _leakage(gs: GoldenSet, cfg: LintConfig, rep: LintReport) -> None:
    for q in gs.questions:
        qt = tokens(q.question)
        for i, g in enumerate(q.gold):
            run = longest_common_run(qt, tokens(g.passage))
            if run > cfg.max_shared_ngram:
                rep.errors.append(
                    f"{q.id}: question shares a {run}-token run with gold[{i}] (max {cfg.max_shared_ngram}); paraphrase it"
                )


def _near_duplicates(gs: GoldenSet, rep: LintReport) -> None:
    seen: dict[str, str] = {}
    for q in gs.questions:
        key = " ".join(tokens(q.question))
        if key in seen:
            rep.errors.append(f"{q.id}: same question text as {seen[key]}")
        seen.setdefault(key, q.id)


def _anchoring(gs: GoldenSet, corpus: Corpus, cfg: LintConfig, rep: LintReport) -> None:
    missing_docs: set[str] = set()
    unreachable = 0
    for q in gs.questions:
        for i, g in enumerate(q.gold):
            doc = corpus.document(g.document_id)
            if doc is None:
                if g.document_id not in missing_docs:
                    rep.errors.append(f"{q.id}: gold[{i}] document {g.document_id!r} not in the database")
                missing_docs.add(g.document_id)
                continue
            chunks = corpus.chunks_of(g.document_id)
            if not passage_in_document(g.passage, chunks):
                rep.errors.append(
                    f"{q.id}: gold[{i}] passage not found verbatim in {g.document_id}: {g.passage[:80]!r}"
                )
                continue
            # Is it findable at all under the current chunking? (union of all chunks of the document.)
            n = len(tokens(g.passage))
            union: set[int] = set()
            best = 0.0
            for c in chunks:
                pos = covered_positions(g.passage, c.text, cfg.match.min_run or DEFAULT_MIN_RUN)
                union |= pos
                best = max(best, len(pos) / n if n else 0.0)
            if n and len(union) / n < cfg.match.threshold:
                unreachable += 1
                rep.errors.append(
                    f"{q.id}: gold[{i}] cannot reach {cfg.match.threshold:.0%} coverage from any chunks"
                )
            elif best < cfg.match.threshold:
                rep.warnings.append(
                    f"{q.id}: gold[{i}] straddles chunks (best single chunk covers {best:.0%}); found only via 2+ chunks"
                )
    if not missing_docs and not unreachable:
        rep.info.append("all gold passages found verbatim in their documents")


def _review_file(path: Path, gs: GoldenSet, rep: LintReport) -> None:
    review = path.with_name(path.name.replace("golden_", "review_"))
    if review == path or not review.exists():
        rep.warnings.append(f"no independent review file ({review.name}); see AUTHORING.md part B")
        return
    verdicts: dict[str, str] = {}
    for line in review.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            verdicts[r["id"]] = r.get("verdict", "")
    ids = {q.id for q in gs.questions}
    unreviewed = sorted(ids - verdicts.keys())
    failed = sorted(i for i, v in verdicts.items() if i in ids and v != "pass")
    rep.info.append(f"review: {len(ids) - len(unreviewed)}/{len(ids)} reviewed, {len(failed)} not 'pass'")
    if unreviewed:
        rep.warnings.append(f"{len(unreviewed)} questions not reviewed, e.g. {unreviewed[:5]}")
    if failed:
        rep.errors.append(f"review verdict not 'pass' for: {failed[:10]}")
