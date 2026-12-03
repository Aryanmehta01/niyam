"""CLI: ``uv run python -m niyam.evals <lint|run|calibrate|report|mark|sample|grep|smoke>``."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated

import typer

from niyam.config import RETRIEVAL_CONFIGS, get_settings
from niyam.evals.adapters import Backend
from niyam.evals.corpus import Corpus, DbCorpus
from niyam.evals.llm import JudgeClient
from niyam.evals.matching import DEFAULT_MIN_RUN, DEFAULT_PARTIAL, DEFAULT_THRESHOLD, MatchParams

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Niyam evaluation harness")


def _default_golden() -> Path:
    return get_settings().evals_dir / "golden" / "golden_v1.jsonl"


def _runs_dir(out_dir: Path | None) -> Path:
    return out_dir or get_settings().evals_dir / "runs"


def _db_corpus() -> DbCorpus | None:
    c = DbCorpus()
    try:
        c.counts()
    except Exception as e:
        typer.echo(f"WARN database unavailable ({type(e).__name__}: {str(e)[:120]})", err=True)
        return None
    return c


def _configs(s: str) -> list[str]:
    out = [c.strip() for c in s.split(",") if c.strip()]
    bad = [c for c in out if c not in RETRIEVAL_CONFIGS]
    if bad:
        raise typer.BadParameter(f"unknown config(s) {bad}; choose from {list(RETRIEVAL_CONFIGS)}")
    return out


@app.command()
def lint(
    golden: Annotated[Path, typer.Option(help="golden JSONL")] = None,  # type: ignore[assignment]
    no_db: Annotated[bool, typer.Option("--no-db", help="skip verbatim checks against the database")] = False,
    draft: Annotated[bool, typer.Option(help="size/distribution rules warn instead of fail")] = False,
    max_ngram: Annotated[
        int, typer.Option(help="max consecutive tokens a question may share with a passage")
    ] = 5,
    threshold: float = DEFAULT_THRESHOLD,
    fake: Annotated[bool, typer.Option(help="check against the built-in fictional sample corpus")] = False,
) -> None:
    """Validate the golden set: schema, unique ids, verbatim passages in the DB, wording leakage, distribution."""
    from niyam.evals.lint import LintConfig
    from niyam.evals.lint import lint as do_lint

    golden = golden or _default_golden()
    corpus: Corpus | None
    if fake:
        from niyam.evals.fixtures import sample_corpus

        corpus = sample_corpus()
    else:
        corpus = None if no_db else _db_corpus()
    cfg = LintConfig(max_shared_ngram=max_ngram, draft=draft, match=MatchParams(threshold=threshold))
    rep = do_lint(golden, corpus, cfg)
    typer.echo(rep.render())
    raise typer.Exit(0 if rep.ok else 1)


@app.command()
def run(
    configs: Annotated[str, typer.Option(help="comma-separated configs")] = ",".join(RETRIEVAL_CONFIGS),
    answers: Annotated[
        bool, typer.Option(help="also generate answers and judge them (needs GEMINI_API_KEY)")
    ] = False,
    label: str = "ablation",
    golden: Annotated[Path, typer.Option()] = None,  # type: ignore[assignment]
    answer_configs: Annotated[
        str, typer.Option(help="configs to generate answers for (default dense,hybrid_rerank)")
    ] = "dense,hybrid_rerank",
    judge_configs: Annotated[str, typer.Option(help="configs to judge (default = answer configs)")] = "",
    threshold: Annotated[
        float, typer.Option(help="passage token coverage for relevance")
    ] = DEFAULT_THRESHOLD,
    min_run: int = DEFAULT_MIN_RUN,
    partial: Annotated[
        float, typer.Option(help="coverage for a cited chunk to count as relevant")
    ] = DEFAULT_PARTIAL,
    n_boot: int = 2000,
    seed: int = 0,
    max_far: Annotated[float, typer.Option(help="max false-abstention rate for the threshold rule")] = 0.10,
    max_llm_calls: Annotated[int, typer.Option(help="cap on uncached judge calls this run (0 = no cap)")] = 0,
    cache_only: Annotated[
        bool,
        typer.Option(
            help="zero live LLM calls: replay generation + judge from the disk caches, stop at a miss"
        ),
    ] = False,
    judge_model: Annotated[str, typer.Option(help="judge model id (default JUDGE_MODEL or built-in)")] = "",
    fake: Annotated[
        bool, typer.Option(help="offline demo: fictional corpus, fake retriever, fake judge")
    ] = False,
    out_dir: Annotated[Path, typer.Option(help="where run files go (default evals/runs)")] = None,  # type: ignore[assignment]
    variant: Annotated[
        list[str] | None,
        typer.Option(help="extra retrieval-only variant, repeatable, e.g. hybrid_rerank@top_n=20"),
    ] = None,
    headline: Annotated[
        bool, typer.Option(help="mark this run as the headline (evals/runs/latest.json)")
    ] = False,
    write_calibration: Annotated[
        bool, typer.Option(help="write evals/runs/calibration.json for the API")
    ] = False,
) -> None:
    """Run the ablation and write evals/runs/<timestamp>_<label>.json + .md."""
    from niyam.evals import report as rpt
    from niyam.evals import store
    from niyam.evals.golden import GoldenLoadError, load_golden
    from niyam.evals.runner import RunOptions, run_ablation

    cfgs = _configs(configs)
    for v in variant or []:
        from niyam.evals.adapters import parse_variant

        try:
            base, _ = parse_variant(v)
        except ValueError as e:
            raise typer.BadParameter(str(e)) from e
        _configs(base)
        if "@" not in v:
            raise typer.BadParameter(f"variant {v!r} must look like hybrid_rerank@top_n=20")
        cfgs.append(v)
    runs = _runs_dir(out_dir)
    judge: JudgeClient | None = None
    llm_reason: str | None = None
    backend: Backend
    counts: dict[str, int] | None
    if fake:
        from niyam.evals.adapters import FakeBackend, fake_judge_fn
        from niyam.evals.fixtures import sample_corpus, write_sample_golden
        from niyam.evals.llm import DiskCache, FakeProvider, RateLimiter

        corpus = sample_corpus()
        backend = FakeBackend(corpus)
        golden = golden or write_sample_golden(runs / "_sample_golden_vsample.jsonl")
        counts = corpus.counts()
        if answers:
            judge = JudgeClient(FakeProvider(fake_judge_fn), DiskCache(runs / ".cache"), RateLimiter(10_000))
    else:
        from niyam.evals.adapters import PipelineBackend

        backend = PipelineBackend(cache_only=cache_only)
        golden = golden or _default_golden()
        db = _db_corpus()
        counts = db.counts() if db else None
        if answers:
            judge, llm_reason = _real_judge(backend, judge_model, 0 if cache_only else max_llm_calls or None)
    try:
        gs = load_golden(golden)
    except GoldenLoadError as e:
        typer.echo("golden set invalid (run `lint`):\n" + "\n".join(e.errors[:30]), err=True)
        raise typer.Exit(1) from e
    opts = RunOptions(
        configs=cfgs,
        label=("FAKE-" + label) if fake else label,
        answers=answers,
        answer_configs=_configs(answer_configs) if answer_configs else None,
        judge_configs=_configs(judge_configs) if judge_configs else None,
        match=MatchParams(threshold=threshold, min_run=min_run, partial=partial),
        n_boot=n_boot,
        seed=seed,
        max_far=max_far,
        fake=fake,
    )

    async def go():
        try:
            return await run_ablation(
                gs,
                backend,
                opts,
                corpus_counts=counts,
                judge=judge,
                llm_unavailable_reason=llm_reason,
                log=lambda m: typer.echo(m, err=True),
            )
        finally:
            await backend.close()

    result = asyncio.run(go())
    path = store.save_run(result, runs)
    md = rpt.render(result)
    path.with_suffix(".md").write_text(md, encoding="utf-8")
    typer.echo(md)
    typer.echo(f"wrote {path}", err=True)
    refused = False
    cal = result.get("calibration")
    if cal and cal.get("note"):
        typer.echo(f"calibration: {cal['note']}", err=True)
    if write_calibration and cal:
        from niyam.evals.calibrate import write_calibration as wc

        try:
            wc(
                runs / "calibration.json",
                cal,
                reranker_model=result["models"].get("reranker"),
                run_id=result["id"],
                golden_version=gs.version,
                fake=fake,
                status=result["status"],
            )
            typer.echo(f"wrote {runs / 'calibration.json'}", err=True)
        except ValueError as e:
            typer.echo(f"calibration.json NOT written: {e}", err=True)
            refused = True
    if headline:
        try:
            typer.echo(f"headline -> {store.mark_headline(result['id'], runs)}", err=True)
        except (ValueError, FileNotFoundError) as e:
            typer.echo(f"headline NOT marked: {e}", err=True)
            refused = True
    if result["status"] != "complete":
        typer.echo(f"run is PARTIAL: {result['status_reason']}", err=True)
        raise typer.Exit(2)
    if refused:
        raise typer.Exit(2)


def _real_judge(backend, judge_model: str, max_llm_calls: int | None):
    from niyam.evals.llm import DEFAULT_JUDGE_MODEL, LLMUnavailable, judge_available, make_judge

    s = get_settings()
    if not judge_available():
        return None, "no GEMINI_API_KEY"
    try:
        import niyam.generation.answer  # noqa: F401
    except ImportError:
        return None, "niyam.generation.answer not available yet"
    model = judge_model or s.judge_model or DEFAULT_JUDGE_MODEL
    try:
        return make_judge(model=model, max_calls=max_llm_calls, provider=backend.judge_provider(model)), None
    except LLMUnavailable as e:
        return None, str(e)


@app.command()
def calibrate(
    run_id: Annotated[str, typer.Argument(help="run id, or 'latest'")] = "latest",
    max_far: float = 0.10,
    out_dir: Annotated[Path, typer.Option()] = None,  # type: ignore[assignment]
    seed: int = 0,
    write: Annotated[bool, typer.Option(help="write calibration.json (the file the API reads)")] = True,
) -> None:
    """Recompute the abstention threshold from a saved run and write evals/runs/calibration.json."""
    from niyam.evals import calibrate as calib
    from niyam.evals import store

    runs = _runs_dir(out_dir)
    run_ = store.latest_run(runs) if run_id == "latest" else store.load_run(run_id, runs)
    if run_ is None:
        typer.echo(f"no run {run_id!r} in {runs}", err=True)
        raise typer.Exit(1)
    items = []
    for q in run_["per_question"]:
        e = q["per_config"].get("hybrid_rerank")
        if not e:
            continue
        a = e.get("answer")
        score = a["top_score"] if a and a.get("top_score") is not None else e.get("top_score")
        items.append(calib.CalibItem(score, q["type"] == "unanswerable", bool(a and a.get("llm_abstained"))))
    if not items:
        typer.echo("run has no hybrid_rerank results", err=True)
        raise typer.Exit(1)
    res = calib.calibrate(items, max_far=max_far, seed=seed)
    res["config"] = "hybrid_rerank"
    curve_path = runs / f"{run_['id']}.calibration.json"
    curve_path.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    typer.echo(
        f"threshold={res['abstain_threshold']}  rule: {res['rule']}\n"
        + (f"{res['note']}\n" if res.get("note") else "")
        + f"LLM-level (gate off): {res['llm_level']}\n"
        f"in-sample: {res['in_sample']}\nout-of-fold: {res['cross_validated']}\n"
        f"alternative (not applied): {res['alternative']}\ncurve -> {curve_path}"
    )
    if write:
        try:
            calib.write_calibration(
                runs / "calibration.json",
                res,
                reranker_model=run_["models"].get("reranker"),
                run_id=run_["id"],
                golden_version=run_["golden"]["version"],
                fake=run_.get("fake", False),
                status=run_.get("status", "complete"),
            )
            typer.echo(f"wrote {runs / 'calibration.json'}")
        except ValueError as e:
            typer.echo(f"calibration.json NOT written: {e}", err=True)
            raise typer.Exit(2) from e


@app.command()
def diagnose(
    run_id: Annotated[str, typer.Argument(help="run id")],
    config: str = "hybrid_rerank",
    golden: Annotated[Path, typer.Option(help="golden JSONL (default: the run's version)")] = None,  # type: ignore[assignment]
    out_dir: Annotated[Path, typer.Option()] = None,  # type: ignore[assignment]
    as_json: Annotated[bool, typer.Option("--json", help="print JSON instead of a table")] = False,
) -> None:
    """Explain false abstentions in a saved run: was the gold passage in the generation context? (offline)"""
    from niyam.evals import store
    from niyam.evals.diagnose import false_abstentions
    from niyam.evals.golden import load_golden

    runs = _runs_dir(out_dir)
    run_ = store.load_run(run_id, runs)
    if run_ is None:
        typer.echo(f"no run {run_id!r} in {runs}", err=True)
        raise typer.Exit(1)
    gpath = golden or get_settings().evals_dir / "golden" / f"golden_{run_['golden']['version']}.jsonl"
    db = _db_corpus()
    if db is None:
        raise typer.Exit(1)
    res = false_abstentions(run_, load_golden(gpath), db, config)
    if as_json:
        typer.echo(json.dumps(res, indent=1))
        return
    typer.echo(f"{res['n']} false abstentions in {config}: {res['by_category']}  reasons: {res['by_reason']}")
    for r in res["rows"]:
        typer.echo(
            f"  {r['id']:6s} {r['abstain_reason'] or '-':24s} ctx={r['gold_in_context']} "
            f"ctx_any={r['gold_in_context_any_doc']} top10={r['retrieval_ranks_of_gold']} "
            f"score={r['top_score'] if r['top_score'] is None else round(r['top_score'], 2)}  {r['category']}"
        )


@app.command()
def report(
    run_id: Annotated[str, typer.Argument(help="run id, or 'latest'")] = "latest",
    out_dir: Annotated[Path, typer.Option()] = None,  # type: ignore[assignment]
    output: Annotated[Path, typer.Option(help="also write the Markdown here")] = None,  # type: ignore[assignment]
) -> None:
    """Print the Markdown before/after table for a run."""
    from niyam.evals import report as rpt
    from niyam.evals import store

    runs = _runs_dir(out_dir)
    run_ = store.latest_run(runs) if run_id == "latest" else store.load_run(run_id, runs)
    if run_ is None:
        typer.echo(f"no run {run_id!r} in {runs} (mark one with `mark <id>`)", err=True)
        raise typer.Exit(1)
    md = rpt.render(run_)
    if output:
        output.write_text(md, encoding="utf-8")
    typer.echo(md)


@app.command()
def mark(run_id: str, out_dir: Annotated[Path, typer.Option()] = None) -> None:  # type: ignore[assignment]
    """Mark a run as the headline (what GET /api/evals/latest serves)."""
    from niyam.evals import store

    try:
        typer.echo(f"wrote {store.mark_headline(run_id, _runs_dir(out_dir))}")
    except (ValueError, FileNotFoundError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from e


@app.command(name="list")
def list_(out_dir: Annotated[Path, typer.Option()] = None) -> None:  # type: ignore[assignment]
    """List saved runs."""
    from niyam.evals import store

    for r in store.list_runs(_runs_dir(out_dir)):
        typer.echo(
            f"{'*' if r['headline'] else ' '} {r['id']}  n={r['n_questions']}  {','.join(r['configs'])}"
            f"{'  [FAKE]' if r['fake'] else ''}"
        )


@app.command()
def sample(
    n: int = 140,
    seed: int = 7,
    out: Annotated[Path, typer.Option(help="packet directory")] = None,  # type: ignore[assignment]
    fake: Annotated[bool, typer.Option(help="draw from the fictional sample corpus (smoke test)")] = False,
    min_tokens: Annotated[int, typer.Option(help="skip chunks shorter than this")] = 80,
) -> None:
    """Draw a stratified sample of chunks and write authoring packets to evals/golden/packets/."""
    from niyam.evals.sample import write_packets

    corpus: Corpus | None
    if fake:
        from niyam.evals.fixtures import sample_corpus

        corpus = sample_corpus()
    else:
        corpus = _db_corpus()
        if corpus is None:
            raise typer.Exit(1)
        if corpus.counts()["chunks"] == 0:
            typer.echo("chunks table is empty: ingest first", err=True)
            raise typer.Exit(1)
    out = out or get_settings().evals_dir / "golden" / "packets"
    meta = write_packets(corpus, out, n, seed, min_tokens)
    typer.echo(json.dumps(meta, indent=2))


@app.command()
def grep(phrase: str, limit: int = 20) -> None:
    """Search chunk text (substring + full text) — for checking that an 'unanswerable' really is."""
    corpus = _db_corpus()
    if corpus is None:
        raise typer.Exit(1)
    for r in corpus.search_text(phrase, limit):
        typer.echo(
            f"[{r['id']}] {r['document_id']} · {r['title'][:60]} · {' > '.join(r['heading_path'] or [])}\n    "
            + r["snippet"].replace("\n", " ")
        )


@app.command()
def smoke(judge_model: str = "") -> None:
    """A few live judge calls (Ragas faithfulness + correctness rubric) on canned inputs; cached after once."""
    from niyam.evals.judges import Correctness, Faithfulness
    from niyam.evals.llm import DEFAULT_JUDGE_MODEL, judge_available, make_judge

    if not judge_available():
        typer.echo("no GEMINI_API_KEY: nothing to smoke-test", err=True)
        raise typer.Exit(1)
    judge = make_judge(model=judge_model or get_settings().judge_model or DEFAULT_JUDGE_MODEL, max_calls=6)
    ctx = [
        "The exposure of a demo lender to a single borrower shall not exceed fifteen per cent of its eligible "
        "capital base. The exposure to a group of connected borrowers shall not exceed twenty five per cent."
    ]
    q = "What is the single-borrower exposure limit?"

    async def go():
        f_good = await Faithfulness(judge).score(q, "It is 15% of eligible capital [1].", ctx)
        f_bad = await Faithfulness(judge).score(
            q, "It is 15% of eligible capital, and 40% for groups [1].", ctx
        )
        ref = "15% of the eligible capital base."
        c_good = await Correctness(judge).score(q, ref, "Fifteen per cent of eligible capital [1].", False)
        c_bad = await Correctness(judge).score(q, ref, "Twenty five per cent of eligible capital [1].", False)
        return f_good, f_bad, c_good, c_bad

    f_good, f_bad, c_good, c_bad = asyncio.run(go())
    typer.echo(
        json.dumps(
            {
                "model": judge.model,
                "faithfulness_supported": f_good,
                "faithfulness_half_unsupported": f_bad,
                "correctness_right": c_good["verdict"],
                "correctness_wrong": c_bad["verdict"],
                "judge_usage": judge.stats.as_dict(),
            },
            indent=2,
        )
    )


def main() -> None:
    app()


if __name__ == "__main__":
    main()
