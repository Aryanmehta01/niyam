"""The HTTP contract of SPEC §6, exercised through the real app (lifespan, middleware, SSE) on the seed DB."""

from __future__ import annotations

import json

import psycopg
import pytest
from fastapi.testclient import TestClient

from niyam.api.ratelimit import TokenBucketLimiter
from niyam.config import get_settings
from niyam.generation import llm
from niyam.generation.prompt import parse_sources
from tests.fixtures.seed import seed_env  # noqa: F401 - pytest fixture

pytestmark = pytest.mark.db

KYC_Q = "How often must KYC be updated for high risk customers?"
HIT_KEYS = {
    "chunk_id",
    "document_id",
    "title",
    "source_type",
    "department",
    "entity",
    "superseded_by",
    "issued_on",
    "url",
    "heading_path",
    "text",
    "score",
    "rank",
    "ranks",
}
HIT_LITE_KEYS = {"chunk_id", "document_id", "title", "heading_path", "score", "rank"}
ANSWER_KEYS = {
    "question",
    "config",
    "abstained",
    "abstain_reason",
    "answer_markdown",
    "citations",
    "context_chunk_ids",
    "timings_ms",
    "model",
    "usage",
}
DOCUMENT_KEYS = {
    "id",
    "source_type",
    "rbi_id",
    "title",
    "department",
    "reference_no",
    "issued_on",
    "url",
    "pdf_url",
    "n_chunks",
    "fetched_at",
    "meta",
    "entity",
    "superseded_by",
    "superseded_source",
    "superseded_evidence",
}


@pytest.fixture(scope="module")
def client(seed_env):  # noqa: F811
    from niyam.api.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


def sse(response) -> list[tuple[str, dict]]:
    events, name = [], None
    for line in response.iter_lines():
        if line.startswith("event:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("data:") and name:
            events.append((name, json.loads(line.split(":", 1)[1])))
            name = None
    return events


def ask(client, body, **kwargs) -> list[tuple[str, dict]]:
    with client.stream("POST", "/api/ask", json=body, **kwargs) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        return sse(response)


# ---- meta ---------------------------------------------------------------------------------------
def test_health(client):
    body = client.get("/api/health").json()
    assert {"status", "version", "documents", "chunks", "models", "index_built_at"} <= set(body)
    assert body["status"] == "ok" and body["documents"] == 6 and body["chunks"] == 20
    assert body["models"] == {
        "embedding": "BAAI/bge-small-en-v1.5",
        "reranker": get_settings().reranker_model,
        "llm": "fake-1",
    }
    assert body["index_built_at"] and body["lexical_backend"] == "bm25s" and body["llm_available"] is True
    assert body["abstain_threshold"] == {"value": -3.0, "source": "env"}


def test_openapi_docs_and_request_ids(client):
    assert client.get("/api/docs").status_code == 200
    paths = client.get("/api/openapi.json").json()["paths"]
    assert {
        "/api/health",
        "/api/corpus/stats",
        "/api/documents",
        "/api/documents/{document_id}",
        "/api/chunks/{chunk_id}",
        "/api/search",
        "/api/ask",
        "/api/evals/runs",
        "/api/evals/runs/{run_id}",
        "/api/evals/latest",
    } <= set(paths)
    assert (
        client.get("/api/health", headers={"X-Request-ID": "client-supplied-id-1"}).headers["x-request-id"]
        == "client-supplied-id-1"
    )
    generated = client.get("/api/health", headers={"X-Request-ID": "bad id\twith spaces"}).headers[
        "x-request-id"
    ]
    assert len(generated) == 32 and generated != client.get("/api/health").headers["x-request-id"]
    assert client.get("/api/nope").headers["x-request-id"]


def test_cors_allow_list(client):
    allowed = client.options(
        "/api/ask", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"}
    )
    assert (
        allowed.status_code == 200
        and allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
    )
    denied = client.options(
        "/api/ask", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}
    )
    assert "access-control-allow-origin" not in denied.headers
    assert (
        "access-control-allow-origin"
        not in client.get("/api/health", headers={"Origin": "https://evil.example"}).headers
    )


# ---- corpus -------------------------------------------------------------------------------------
def test_corpus_stats_come_from_the_database(client, seed_env, monkeypatch):  # noqa: F811
    from niyam.api import routes

    path = seed_env["data_dir"] / "processed" / "corpus_stats.json"
    path.unlink(missing_ok=True)
    monkeypatch.setitem(routes._stats_cache, "value", None)
    stats = client.get("/api/corpus/stats").json()  # no ingest artefact on disk: still served
    assert stats["documents"] == 6 and stats["chunks"] == 20 and stats["computed_from"] == "database"
    assert stats["documents_by_type"] == {
        "faq": 1,
        "master_circular": 2,
        "master_direction": 2,
        "notification": 1,
    }
    assert stats["chunks_by_type"]["master_direction"] == 11 and stats["documents_by_year"] == {
        "2022": 1,
        "2023": 3,
        "2024": 2,
    }
    assert stats["documents_by_department"]["Department of Regulation"] == 2
    assert sum(b["count"] for b in stats["token_histogram"]) == 20 and stats["token_histogram"][0] == {
        "min": 0,
        "max": 50,
        "count": stats["token_histogram"][0]["count"],
    }
    assert stats["issued_range"] == {"min": "2022-06-10", "max": "2024-04-01"} and stats["tokens"] > 0
    assert stats["chunk_tokens"]["min"] <= stats["chunk_tokens"]["median"] <= stats["chunk_tokens"]["max"]

    # ingest's richer file is merged in only when it describes the same corpus
    path.write_text(
        json.dumps({"documents": 6, "chunks": 20, "coverage_gaps": {"annex_pdfs_not_ingested": 3}})
    )
    try:
        assert client.get("/api/corpus/stats").json()["computed_from"] == "database"  # cached
        monkeypatch.setitem(routes._stats_cache, "value", None)
        merged = client.get("/api/corpus/stats").json()
        assert (
            merged["coverage_gaps"] == {"annex_pdfs_not_ingested": 3}
            and merged["computed_from"] == "corpus_stats.json"
        )
        assert merged["documents_by_type"]["faq"] == 1
        path.write_text(
            json.dumps({"documents": 999, "chunks": 5, "coverage_gaps": {}})
        )  # stale file from another corpus
        monkeypatch.setitem(routes._stats_cache, "value", None)
        stale = client.get("/api/corpus/stats").json()
        assert (
            stale["documents"] == 6 and "coverage_gaps" not in stale and stale["computed_from"] == "database"
        )
    finally:
        path.unlink()
        routes._stats_cache["value"] = None


def test_documents_list_filter_and_paging(client):
    everything = client.get("/api/documents").json()
    assert (
        everything["total"] == 6
        and len(everything["items"]) == 6
        and set(everything["items"][0]) == DOCUMENT_KEYS
    )
    dates = [d["issued_on"] for d in everything["items"]]
    assert dates == sorted(dates, reverse=True)
    found = client.get("/api/documents", params={"query": "OMBUDSMAN"}).json()
    assert found["total"] == 2 and {d["id"] for d in found["items"]} == {
        "seed-mc-ombudsman-2023",
        "seed-mc-ombudsman-2024",
    }
    assert (
        client.get("/api/documents", params={"query": "SEED.DPSS"}).json()["total"] == 1
    )  # reference number
    assert (
        client.get("/api/documents", params={"query": "100%_"}).json()["total"] == 0
    )  # wildcards are literal
    faq = client.get("/api/documents", params={"source_type": "faq"}).json()
    assert faq["total"] == 1 and faq["items"][0]["id"] == "seed-faq-digital-lending"
    page = client.get("/api/documents", params={"limit": 2, "offset": 4}).json()
    assert page["total"] == 6 and [d["id"] for d in page["items"]] == [
        d["id"] for d in everything["items"][4:6]
    ]
    assert client.get("/api/documents", params={"source_type": "blog"}).status_code == 422
    assert client.get("/api/documents", params={"limit": 1000}).status_code == 422


def test_document_and_chunk_detail(client):
    doc = client.get("/api/documents/seed-md-kyc").json()
    assert DOCUMENT_KEYS | {"chunks"} == set(doc) and doc["n_chunks"] == len(doc["chunks"]) == 6
    assert [c["ordinal"] for c in doc["chunks"]] == list(range(6)) and set(doc["chunks"][0]) == {
        "id",
        "ordinal",
        "heading_path",
        "text",
    }
    assert client.get("/api/documents/missing").status_code == 404

    first, middle, last = doc["chunks"][0], doc["chunks"][2], doc["chunks"][5]
    chunk = client.get(f"/api/chunks/{middle['id']}").json()
    assert {"id", "document_id", "ordinal", "heading_path", "text", "document", "prev", "next"} <= set(chunk)
    assert (
        chunk["text"] == middle["text"]
        and chunk["document"]["id"] == "seed-md-kyc"
        and set(chunk["document"]) == DOCUMENT_KEYS
    )
    assert (
        chunk["prev"]["text"] == doc["chunks"][1]["text"]
        and chunk["next"]["text"] == doc["chunks"][3]["text"]
    )
    assert client.get(f"/api/chunks/{first['id']}").json()["prev"] is None
    assert client.get(f"/api/chunks/{last['id']}").json()["next"] is None
    assert client.get("/api/chunks/999999").status_code == 404
    assert client.get("/api/chunks/abc").status_code == 422


# ---- search ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("config", "stages"),
    [
        ("dense", {"dense"}),
        ("bm25", {"bm25"}),
        ("hybrid", {"bm25", "dense", "fused"}),
        ("hybrid_rerank", {"bm25", "dense", "fused", "reranked"}),
    ],
)
def test_search_contract_per_config(client, config, stages):
    body = client.post("/api/search", json={"question": KYC_Q, "config": config, "top_k": 4}).json()
    assert set(body) == {"config", "stages", "results", "timings_ms"} and body["config"] == config
    assert set(body["stages"]) == stages  # only the stages that ran
    assert 1 <= len(body["results"]) <= 4 and set(body["results"][0]) == HIT_KEYS
    assert set(body["stages"][sorted(stages)[0]][0]) == HIT_KEYS
    top = body["results"][0]
    assert top["document_id"] == "seed-md-kyc" and top["rank"] == 1 and set(top["ranks"]) == stages
    assert top["issued_on"] == "2024-02-15" and body["timings_ms"]["total"] > 0


def test_search_defaults_filters_and_validation(client):
    default = client.post("/api/search", json={"question": KYC_Q}).json()
    assert default["config"] == "hybrid_rerank" and len(default["results"]) <= 8
    filtered = client.post(
        "/api/search",
        json={"question": "fees", "filters": {"source_type": "faq", "issued_from": "2023-01-01"}},
    ).json()
    assert filtered["results"] and {h["source_type"] for h in filtered["results"]} == {"faq"}
    limited = client.post(
        "/api/search", json={"question": KYC_Q, "config": "hybrid", "stage_limit": 2}
    ).json()
    assert all(len(hits) <= 2 for hits in limited["stages"].values())
    for bad in (
        {"question": ""},
        {"question": "   "},
        {"question": "x", "config": "semantic"},
        {"question": "x", "top_k": 0},
        {"question": "x" * 1001},
        {"question": "x", "filters": {"source_type": "blog"}},
        {"question": "x", "filters": {"issued_from": "yesterday"}},
        {},
    ):
        assert client.post("/api/search", json=bad).status_code == 422, bad


# ---- ask (SSE) ------------------------------------------------------------------------------------
def test_ask_event_sequence_and_payloads(client):
    events = ask(client, {"question": KYC_Q}, headers={"X-Request-ID": "ask-contract-test-1"})
    names = [name for name, _ in events]
    assert names[:5] == ["stage", "stage", "stage", "stage", "context"]
    assert [data["name"] for name, data in events[:4]] == ["bm25", "dense", "fused", "reranked"]
    assert (
        names[-1] == "final"
        and set(names[5:-1]) == {"token"}
        and names.count("final") == 1
        and "error" not in names
    )
    for _, stage in events[:4]:
        assert (
            set(stage) == {"name", "hits", "ms"}
            and set(stage["hits"][0]) == HIT_LITE_KEYS
            and stage["ms"] >= 0
        )
    context = events[4][1]
    assert set(context) == {"chunks"} and set(context["chunks"][0]) == HIT_KEYS
    final = events[-1][1]
    assert set(final) == ANSWER_KEYS and final["abstained"] is False and final["abstain_reason"] is None
    assert final["context_chunk_ids"] == [c["chunk_id"] for c in context["chunks"]]
    assert set(final["timings_ms"]) == {"bm25", "dense", "fuse", "rerank", "generate", "total"}
    assert set(final["usage"]) == {"input_tokens", "output_tokens"} and final["model"] == "fake-1"
    citation = final["citations"][0]
    assert set(citation) == {
        "marker",
        "chunk_id",
        "document_id",
        "title",
        "heading_path",
        "quote",
        "url",
        "issued_on",
    }
    cited = next(c for c in context["chunks"] if c["chunk_id"] == citation["chunk_id"])
    assert citation["quote"] in cited["text"]  # the citation shown is verified against the chunk
    assert "[1]" in final["answer_markdown"] and "".join(
        d["text"] for n, d in events if n == "token"
    ).endswith("[1]")


@pytest.mark.parametrize(
    ("config", "stages"), [("dense", ["dense"]), ("bm25", ["bm25"]), ("hybrid", ["bm25", "dense", "fused"])]
)
def test_ask_emits_one_stage_event_per_stage_that_ran(client, config, stages):
    events = ask(client, {"question": KYC_Q, "config": config})
    assert [d["name"] for n, d in events if n == "stage"] == stages and events[-1][1]["config"] == config


def test_ask_abstains_on_low_confidence_and_on_filtered_out_corpus(client):
    final = ask(client, {"question": "What is the capital of France?"})[-1][1]
    assert final["abstained"] is True and final["abstain_reason"] == "low_retrieval_confidence"
    assert final["answer_markdown"] == "Not found in the indexed RBI documents." and final["citations"] == []
    events = ask(client, {"question": KYC_Q, "filters": {"issued_to": "1990-01-01"}})
    assert events[-1][1]["abstain_reason"] == "no_results" and events[-2] == ("context", {"chunks": []})


def test_ask_drops_fabricated_citations(client):
    def responder(prompt, system, schema):
        cid, _ = parse_sources(prompt)[0]
        return json.dumps(
            {
                "answerable": True,
                "answer": "Every two years [1]. Also every single week [2].",
                "citations": [
                    {
                        "source": cid,
                        "quote": "at least once in every two years for high risk customers",
                    },
                    {"source": 2, "quote": "KYC shall be refreshed every single week"},
                ],
            }
        )

    original = client.app.state.llm
    client.app.state.llm = llm.FakeLLM(responder=responder)
    try:
        final = ask(client, {"question": KYC_Q})[-1][1]
    finally:
        client.app.state.llm = original
    assert final["answer_markdown"] == "Every two years [1]." and len(final["citations"]) == 1


def test_ask_degrades_gracefully_when_the_llm_is_down(client):
    original = client.app.state.llm
    client.app.state.llm = llm.FakeLLM(fail=True)
    try:
        events = ask(client, {"question": KYC_Q})
    finally:
        client.app.state.llm = original
    names = [n for n, _ in events]
    assert "error" not in names and names[-1] == "final" and "context" in names
    final = events[-1][1]
    assert (
        final["abstained"] is True
        and final["abstain_reason"] == "llm_unavailable"
        and len(final["context_chunk_ids"]) > 0
    )


def test_ask_reports_unexpected_failures_in_band(client, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("database exploded: secret-internal-detail")
        yield  # pragma: no cover

    monkeypatch.setattr("niyam.api.routes.answer_events", boom)
    events = ask(client, {"question": KYC_Q})
    assert [n for n, _ in events] == ["error"] and set(events[0][1]) == {"message"}
    assert "secret-internal-detail" not in events[0][1]["message"]


def test_ask_validation_happens_before_the_stream_opens(client):
    assert client.post("/api/ask", json={"question": ""}).status_code == 422
    assert client.post("/api/ask", json={"question": "x", "config": "nope"}).status_code == 422


def test_query_log_row_without_personal_data(client):
    ask(
        client,
        {"question": KYC_Q, "filters": {"source_type": "master_direction"}},
        headers={"X-Request-ID": "query-log-test-01"},
    )
    with psycopg.connect(get_settings().database_url, row_factory=psycopg.rows.dict_row) as conn:
        row = conn.execute("SELECT * FROM query_log WHERE request_id = 'query-log-test-01'").fetchone()
        columns = {
            r["column_name"]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'query_log'"
            )
        }
    assert row["question"] == KYC_Q and row["config"] == "hybrid_rerank" and row["abstained"] is False
    assert (
        row["filters"] == {"source_type": "master_direction"}
        and row["model"] == "fake-1"
        and len(row["answer_hash"]) == 64
    )
    assert row["retrieved"] and set(row["retrieved"][0]) == {"chunk_id", "score", "rank"}
    assert (
        set(row["timings_ms"]) == {"bm25", "dense", "fuse", "rerank", "generate", "total"}
        and row["usage"]["input_tokens"] > 0
    )
    assert not any(word in column for column in columns for word in ("ip", "agent", "user", "header"))
    assert "testclient" not in json.dumps(row, default=str)


# ---- rate limiting --------------------------------------------------------------------------------
def test_rate_limit_on_ask_and_search_only(client):
    original = client.app.state.rate_limiter
    client.app.state.rate_limiter = TokenBucketLimiter(per_minute=2)
    try:
        codes = [
            client.post("/api/search", json={"question": KYC_Q, "config": "bm25"}).status_code
            for _ in range(2)
        ]
        limited = client.post("/api/ask", json={"question": KYC_Q})
        assert codes == [200, 200] and limited.status_code == 429
        assert int(limited.headers["retry-after"]) >= 1 and "detail" in limited.json()
        assert (
            client.get("/api/health").status_code == 200 and client.get("/api/documents").status_code == 200
        )
    finally:
        client.app.state.rate_limiter = original


def test_token_bucket_refills_per_key():
    bucket = TokenBucketLimiter(per_minute=60, burst=2)
    assert [bucket.check("a", now=0.0)[0] for _ in range(3)] == [True, True, False]
    allowed, retry_after = bucket.check("a", now=0.5)
    assert not allowed and retry_after == pytest.approx(0.5)
    assert bucket.check("a", now=1.0)[0] and bucket.check("b", now=0.0)[0]  # refilled; other keys unaffected
    small = TokenBucketLimiter(per_minute=60, max_keys=3)
    for i in range(10):
        small.check(f"k{i}", now=float(i * 100))
    assert len(small._buckets) <= 4  # idle buckets are pruned


# ---- evals ----------------------------------------------------------------------------------------
def run_file(run_id: str, created_at: str, **extra) -> dict:
    return {
        "id": run_id,
        "created_at": created_at,
        "label": run_id.split("_", 1)[-1],
        "git_sha": "abc123",
        "corpus": {"documents": 6, "chunks": 20},
        "golden": {"version": "v1", "n": 2, "by_type": {"factual": 2}},
        "configs": {"dense": {"retrieval": {}}, "hybrid_rerank": {"retrieval": {}}},
        "per_question": [{"id": "q1"}, {"id": "q2"}],
        **extra,
    }


def test_evals_endpoints(client, seed_env):  # noqa: F811
    runs = seed_env["evals_dir"] / "runs"
    for stale in runs.glob("*"):
        stale.unlink()
    assert client.get("/api/evals/runs").json() == []  # an empty directory is fine
    assert client.get("/api/evals/latest").status_code == 404
    assert client.get("/api/evals/runs/anything").status_code == 404

    (runs / "20261201T100000Z_baseline.json").write_text(
        json.dumps(run_file("20261201T100000Z_baseline", "2026-12-01T10:00:00Z", status="complete"))
    )
    (runs / "20261202T100000Z_demo.json").write_text(
        json.dumps(run_file("20261202T100000Z_demo", "2026-12-02T10:00:00Z", fake=True, status="partial"))
    )
    (runs / "calibration.json").write_text(json.dumps({"abstain_threshold": 0.5}))  # bookkeeping, not a run
    (runs / "20261201T100000Z_baseline.calibration.json").write_text(json.dumps({"curve": []}))
    (runs / "20261201T100000Z_baseline.md").write_text("| a | b |")
    try:
        listed = client.get("/api/evals/runs").json()
        assert [r["id"] for r in listed] == [
            "20261202T100000Z_demo",
            "20261201T100000Z_baseline",
        ]  # newest first
        assert listed[0] == {
            "id": "20261202T100000Z_demo",
            "created_at": "2026-12-02T10:00:00Z",
            "label": "demo",
            "n_questions": 2,
            "configs": ["dense", "hybrid_rerank"],
            "fake": True,
            "headline": False,
        }
        full = client.get("/api/evals/runs/20261202T100000Z_demo").json()
        assert (
            full["fake"] is True and full["status"] == "partial" and len(full["per_question"]) == 2
        )  # passed through untouched
        assert client.get("/api/evals/latest").status_code == 404  # nothing marked as headline yet
        (runs / "latest.json").write_text(
            json.dumps({"run_id": "20261201T100000Z_baseline", "file": "x", "marked_at": "now"})
        )
        assert client.get("/api/evals/latest").json()["id"] == "20261201T100000Z_baseline"
        assert [r["headline"] for r in client.get("/api/evals/runs").json()] == [False, True]
        for not_a_run in (
            "..%2F..%2Fpyproject",
            "calibration",
            "latest",
            "20261201T100000Z_baseline.calibration",
            "..",
            "%2e%2e%2fsecret",
            "missing",
        ):
            assert client.get(f"/api/evals/runs/{not_a_run}").status_code == 404, not_a_run
    finally:
        for path in runs.glob("*"):
            path.unlink()


# ---- entity filter, superseded versions ---------------------------------------------------------
def test_entities_endpoint_filter_validation_and_superseded_fields(client):
    def set_meta(patches):
        with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
            for doc_id, patch in patches.items():
                conn.execute(
                    "UPDATE documents SET meta = (meta - 'entity' - 'superseded_by') || %s::jsonb WHERE id = %s",
                    (json.dumps(patch), doc_id),
                )
        from niyam.api import routes
        from niyam.retrieval import pipeline

        routes.reset_caches()
        pipeline._index_checked_at = 0.0

    set_meta(
        {
            "seed-md-kyc": {"entity": "Commercial Banks"},
            "seed-mc-ombudsman-2023": {"superseded_by": "seed-mc-ombudsman-2024"},
        }
    )
    try:
        entities = client.get("/api/entities").json()
        assert entities == {"items": [{"entity": "Commercial Banks", "documents": 1}], "without_entity": 4}

        body = {
            "question": "How often must KYC be updated?",
            "config": "hybrid",
            "filters": {"entity": "Commercial Banks"},
        }
        found = client.post("/api/search", json=body)
        assert found.status_code == 200
        top = next(h for h in found.json()["results"] if h["document_id"] == "seed-md-kyc")
        assert top["entity"] == "Commercial Banks"
        bad = client.post("/api/search", json={**body, "filters": {"entity": "Martians"}})
        assert bad.status_code == 422 and "/api/entities" in bad.json()["detail"]
        assert client.post("/api/ask", json={**body, "filters": {"entity": "Martians"}}).status_code == 422

        question = {"question": "Who can be appointed as Internal Ombudsman?", "config": "bm25", "top_k": 20}
        docs = {h["document_id"] for h in client.post("/api/search", json=question).json()["results"]}
        assert "seed-mc-ombudsman-2024" in docs and "seed-mc-ombudsman-2023" not in docs
        with_old = client.post("/api/search", json={**question, "include_superseded": True}).json()["results"]
        old = next(h for h in with_old if h["document_id"] == "seed-mc-ombudsman-2023")
        assert old["superseded_by"] == "seed-mc-ombudsman-2024"

        document = client.get("/api/documents/seed-mc-ombudsman-2023").json()
        assert document["superseded_by"] == "seed-mc-ombudsman-2024" and document["entity"] is None
        assert client.get("/api/documents/seed-md-kyc").json()["entity"] == "Commercial Banks"
        chunk_id = document["chunks"][0]["id"]
        assert (
            client.get(f"/api/chunks/{chunk_id}").json()["document"]["superseded_by"]
            == "seed-mc-ombudsman-2024"
        )
        listed = {d["id"]: d for d in client.get("/api/documents", params={"limit": 100}).json()["items"]}
        assert listed["seed-mc-ombudsman-2024"]["superseded_by"] is None
    finally:
        set_meta({"seed-md-kyc": {}, "seed-mc-ombudsman-2023": {}})
        client.post("/api/search", json={"question": "restore the index", "config": "bm25"})
