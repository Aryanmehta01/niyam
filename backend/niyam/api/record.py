"""Record real API responses into the frontend's sample-data format (web/public/samples/).

    uv run python -m niyam.api.record --base-url http://localhost:8000 \\
        -q "How often must KYC be updated for a high-risk customer?" \\
        --questions questions.txt --replace

Everything written is a verbatim response of the running API: nothing is invented or edited. Files:

    manifest.json                       when, from where, corpus size, models (provenance)
    health.json  corpus_stats.json      GET /api/health, /api/corpus/stats
    documents.json                      {total, items}: every document (paged GET /api/documents)
    documents/<id>.json                 GET /api/documents/{id}, for documents that appear in a recording
    chunks/<id>.json                    GET /api/chunks/{id}, for every chunk that appears in a recording
    ask/<slug>.<config>.json            {question, config, events: [{t_ms, event, data}]}
    ask/index.json                      {questions: [{slug, question, configs, abstains}]}
    evals/runs.json  evals/runs/<id>.json  evals/latest.json (only if a headline run exists)

Safety: an existing, non-empty output directory (e.g. the placeholder set) is left alone unless
--replace is given, and even then it is swapped in only after the whole recording succeeded. A server
running the fake LLM is refused unless --allow-fake, and a recording in which the LLM was
unavailable is an error, not a sample.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
import unicodedata
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

CONFIGS = ("hybrid_rerank", "hybrid", "dense", "bm25")  # the first one is what the UI replays by default
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT = REPO_ROOT / "web" / "public" / "samples"


class RecordingError(Exception):
    pass


# ---- pure helpers -------------------------------------------------------------------------------
def slugify(question: str, max_words: int = 7) -> str:
    text = unicodedata.normalize("NFKD", question).encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", text)
    return "-".join(words[:max_words])[:64].strip("-") or "question"


def load_questions(inline: Iterable[str], files: Iterable[Path]) -> list[dict[str, str]]:
    """Questions from -q and from files (plain text, one per line, `#` comments; or a JSON list of
    strings or of {"question", "slug"?}). Slugs are made unique."""
    raw: list[dict[str, str]] = [{"question": q} for q in inline]
    for path in files:
        text = path.read_text(encoding="utf-8")
        if text.lstrip().startswith("["):
            for item in json.loads(text):
                raw.append(
                    {"question": item}
                    if isinstance(item, str)
                    else {k: str(item[k]) for k in ("question", "slug") if k in item}
                )
        else:
            raw.extend(
                {"question": line.strip()}
                for line in text.splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            )
    out: list[dict[str, str]] = []
    seen_questions: set[str] = set()
    seen_slugs: set[str] = set()
    for item in raw:
        question = " ".join(item.get("question", "").split())
        if not question or question.lower() in seen_questions:
            continue
        seen_questions.add(question.lower())
        base = slugify(item.get("slug") or question)
        slug, n = base, 2
        while slug in seen_slugs:
            slug, n = f"{base}-{n}", n + 1
        seen_slugs.add(slug)
        out.append({"slug": slug, "question": question})
    return out


def parse_sse(lines: Iterable[str]) -> Iterator[tuple[str, str]]:
    """(event, data) pairs from SSE lines, per the WHATWG rules the browser applies."""
    event: str | None = None
    data: list[str] = []
    for raw in lines:
        line = raw.rstrip("\r\n")
        if line == "":
            if event is not None or data:
                yield event or "message", "\n".join(data)
            event, data = None, []
        elif line.startswith(":"):
            continue  # comment / keep-alive ping
        else:
            field, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if field == "event":
                event = value
            elif field == "data":
                data.append(value)
    if event is not None or data:
        yield event or "message", "\n".join(data)


def chunk_ids_of(events: list[dict[str, Any]]) -> tuple[set[int], set[str]]:
    """Every chunk id and document id a recording can make the UI ask for."""
    chunks: set[int] = set()
    documents: set[str] = set()
    for ev in events:
        data = ev["data"]
        hits = (
            data.get("hits", [])
            if ev["event"] == "stage"
            else data.get("chunks", [])
            if ev["event"] == "context"
            else data.get("citations", [])
            if ev["event"] == "final"
            else []
        )
        for hit in hits:
            chunks.add(int(hit["chunk_id"]))
            documents.add(str(hit["document_id"]))
    return chunks, documents


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


class Pacer:
    """At most `rpm` LLM-backed requests per minute, evenly spaced."""

    def __init__(self, rpm: float, sleep=time.sleep, clock=time.monotonic) -> None:
        self.interval = 60.0 / max(rpm, 0.1)
        self._sleep, self._clock = sleep, clock
        self._last: float | None = None

    def wait(self) -> None:
        now = self._clock()
        if self._last is not None and now - self._last < self.interval:
            self._sleep(self.interval - (now - self._last))
        self._last = self._clock()


# ---- recording ------------------------------------------------------------------------------------
class Recorder:
    def __init__(
        self, client: httpx.Client, out: Path, pacer: Pacer, *, ask_timeout: float = 180.0, log=print
    ) -> None:
        self.client, self.out, self.pacer, self.ask_timeout, self.log = client, out, pacer, ask_timeout, log

    def get(self, path: str, **params: Any) -> Any:
        response = self.client.get(path, params=params or None)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    def record_ask(self, question: str, config: str) -> list[dict[str, Any]]:
        for attempt in range(1, 4):
            self.pacer.wait()
            started = time.perf_counter()
            events: list[dict[str, Any]] = []
            with self.client.stream(
                "POST",
                "/api/ask",
                json={"question": question, "config": config},
                headers={"Accept": "text/event-stream"},
                timeout=self.ask_timeout,
            ) as response:
                if response.status_code == 429:
                    delay = float(response.headers.get("retry-after", "10"))
                    self.log(f"    rate limited by the API; waiting {delay:.0f}s")
                    time.sleep(delay + 0.5)
                    continue
                response.raise_for_status()
                for event, data in parse_sse(response.iter_lines()):
                    events.append(
                        {
                            "t_ms": round((time.perf_counter() - started) * 1000),
                            "event": event,
                            "data": json.loads(data),
                        }
                    )
            names = [e["event"] for e in events]
            if "error" in names:
                raise RecordingError(
                    f"the API sent an error event for {question!r} [{config}]: {events[-1]['data']}"
                )
            if not names or names[-1] != "final" or "context" not in names:
                raise RecordingError(f"incomplete stream for {question!r} [{config}]: {names[-5:]}")
            final = events[-1]["data"]
            if final.get("abstain_reason") == "llm_unavailable":
                if attempt < 3:
                    self.log("    LLM unavailable; retrying after 30s")
                    time.sleep(30)
                    continue
                raise RecordingError(
                    f"the LLM was unavailable for {question!r} [{config}]; not recording an outage as a sample"
                )
            return events
        raise RecordingError(f"still rate limited after 3 attempts for {question!r} [{config}]")

    def run(self, questions: list[dict[str, str]], configs: list[str], base_url: str) -> dict[str, Any]:
        health = self.get("/api/health")
        write_json(self.out / "health.json", health)
        write_json(self.out / "corpus_stats.json", self.get("/api/corpus/stats"))

        items: list[dict[str, Any]] = []
        total = None
        while total is None or len(items) < total:
            page = self.get("/api/documents", limit=100, offset=len(items))
            total = page["total"]
            if not page["items"]:
                break
            items.extend(page["items"])
        write_json(self.out / "documents.json", {"total": len(items), "items": items})
        self.log(f"documents.json: {len(items)} documents")

        index: list[dict[str, Any]] = []
        chunk_ids: set[int] = set()
        document_ids: set[str] = set()
        for q in questions:
            abstains: dict[str, bool] = {}
            for config in configs:
                self.log(f"ask  {q['slug']}.{config}")
                events = self.record_ask(q["question"], config)
                write_json(
                    self.out / "ask" / f"{q['slug']}.{config}.json",
                    {"question": q["question"], "config": config, "events": events},
                )
                final = events[-1]["data"]
                abstains[config] = bool(final["abstained"])
                self.log(
                    f"    {len(events)} events, {'ABSTAINED: ' + str(final.get('abstain_reason')) if final['abstained'] else str(len(final['citations'])) + ' citations'}, {events[-1]['t_ms']} ms"
                )
                chunks, documents = chunk_ids_of(events)
                chunk_ids |= chunks
                document_ids |= documents
            index.append(
                {
                    "slug": q["slug"],
                    "question": q["question"],
                    "configs": configs,
                    "abstains": abstains[configs[0]],
                }
            )
        write_json(self.out / "ask" / "index.json", {"questions": index})

        for chunk_id in sorted(chunk_ids):
            chunk = self.get(f"/api/chunks/{chunk_id}")
            if chunk is not None:
                write_json(self.out / "chunks" / f"{chunk_id}.json", chunk)
        for document_id in sorted(document_ids):
            document = self.get(f"/api/documents/{quote(document_id, safe='')}")
            if document is not None:
                write_json(self.out / "documents" / f"{document_id}.json", document)
        self.log(f"chunks/: {len(chunk_ids)}  documents/: {len(document_ids)}")

        runs = self.get("/api/evals/runs") or []
        write_json(self.out / "evals" / "runs.json", runs)
        for run in runs:
            full = self.get(f"/api/evals/runs/{quote(str(run['id']), safe='')}")
            if full is not None:
                write_json(self.out / "evals" / "runs" / f"{run['id']}.json", full)
        latest = self.get("/api/evals/latest")
        if latest is not None:
            write_json(self.out / "evals" / "latest.json", latest)
        else:
            self.log("evals/latest.json: not written (no headline run is marked on the server)")

        manifest = {
            "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "recorded_by": "python -m niyam.api.record",
            "base_url": base_url,
            "api_version": health.get("version"),
            "corpus": {"documents": health.get("documents"), "chunks": health.get("chunks")},
            "models": health.get("models"),
            "questions": len(index),
            "configs": configs,
            "eval_runs": len(runs),
            "headline_run": latest.get("id") if isinstance(latest, dict) else None,
        }
        write_json(self.out / "manifest.json", manifest)
        return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m niyam.api.record", description=(__doc__ or "").split("\n\n")[0]
    )
    parser.add_argument(
        "--base-url", default="http://localhost:8000", help="a running Niyam API (default %(default)s)"
    )
    parser.add_argument(
        "-q", "--question", action="append", default=[], help="a question to record (repeatable)"
    )
    parser.add_argument(
        "--questions",
        action="append",
        default=[],
        type=Path,
        help="file of questions: one per line, or a JSON list",
    )
    parser.add_argument(
        "--configs",
        default=",".join(CONFIGS),
        help="comma-separated; the first is the UI default (default %(default)s)",
    )
    parser.add_argument(
        "--out", type=Path, default=DEFAULT_OUT, help="output directory (default web/public/samples)"
    )
    parser.add_argument(
        "--replace", action="store_true", help="replace an existing sample set (e.g. the placeholders)"
    )
    parser.add_argument(
        "--rpm",
        type=float,
        default=float(os.environ.get("LLM_RPM") or 10),
        help="LLM requests per minute to stay under (default: $LLM_RPM or 10)",
    )
    parser.add_argument(
        "--allow-fake",
        action="store_true",
        help="record from a server running the fake LLM (not real answers)",
    )
    args = parser.parse_args(argv)

    configs = [c.strip() for c in args.configs.split(",") if c.strip()]
    unknown = [c for c in configs if c not in CONFIGS]
    if unknown or not configs:
        parser.error(f"unknown config(s) {unknown}; choose from {', '.join(CONFIGS)}")
    questions = load_questions(args.question, args.questions)
    if not questions:
        parser.error("give at least one question with -q or --questions")
    out: Path = args.out.resolve()
    if out.exists() and any(out.iterdir()) and not args.replace:
        print(
            f"refusing to overwrite {out}: it already holds a sample set. Pass --replace to replace it.",
            file=sys.stderr,
        )
        return 2

    base_url = args.base_url.rstrip("/")
    staging = out.with_name(out.name + ".recording")
    shutil.rmtree(staging, ignore_errors=True)
    try:
        with httpx.Client(base_url=base_url, timeout=30.0, headers={"Accept": "application/json"}) as client:
            health = client.get("/api/health").raise_for_status().json()
            model = str((health.get("models") or {}).get("llm", ""))
            if (health.get("llm_provider") == "fake" or model.startswith("fake")) and not args.allow_fake:
                raise RecordingError(
                    "the server is running the fake LLM; samples must be real responses (use --allow-fake only for a dry run)"
                )
            if not health.get("documents"):
                raise RecordingError("the server has no corpus indexed; nothing real to record")
            if health.get("llm_available") is False:
                raise RecordingError("the server reports that its LLM is not available (missing key?)")
            n_calls = len(questions) * len(configs)
            print(
                f"recording {len(questions)} question(s) x {len(configs)} config(s) = {n_calls} LLM-backed requests "
                f"at <= {args.rpm:g}/min (about {n_calls * 60 / max(args.rpm, 0.1) / 60:.1f} min) from {base_url}"
            )
            manifest = Recorder(client, staging, Pacer(args.rpm)).run(questions, configs, base_url)
    except (RecordingError, httpx.HTTPError, ValueError, KeyError) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        print(f"recording failed, nothing was changed in {out}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    previous = out.with_name(out.name + ".previous")
    shutil.rmtree(previous, ignore_errors=True)
    if out.exists():
        out.rename(previous)
    staging.rename(out)
    shutil.rmtree(previous, ignore_errors=True)
    print(
        f"wrote {out}: {manifest['questions']} questions, corpus {manifest['corpus']}, llm {manifest['models']['llm']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
