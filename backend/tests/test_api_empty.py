"""A fresh stack with no corpus (what CI smoke-tests): the API boots and answers in contract shape."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from tests.fixtures.seed import empty_env  # noqa: F401 - pytest fixture

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def client(empty_env):  # noqa: F811
    from niyam.api.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


def test_boots_and_reports_an_empty_corpus(client):
    health = client.get("/api/health").json()
    assert health["status"] == "ok" and health["documents"] == 0 and health["chunks"] == 0
    stats = client.get("/api/corpus/stats").json()
    assert stats["documents"] == 0 and stats["chunks"] == 0 and stats["documents_by_type"] == {}
    assert client.get("/api/documents").json() == {"total": 0, "items": []}


@pytest.mark.parametrize("config", ["dense", "bm25", "hybrid", "hybrid_rerank"])
def test_search_returns_an_empty_contract_shaped_result(client, config):
    response = client.post(
        "/api/search", json={"question": "What is the KYC updation period?", "config": config}
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"config", "stages", "results", "timings_ms"} and body["results"] == []
    assert all(hits == [] for hits in body["stages"].values()) and body["timings_ms"]["total"] >= 0


def test_ask_abstains_with_no_results(client):
    with client.stream("POST", "/api/ask", json={"question": "What is the KYC updation period?"}) as response:
        assert response.status_code == 200
        lines = list(response.iter_lines())
    names = [line.split(":", 1)[1].strip() for line in lines if line.startswith("event:")]
    assert names == ["stage", "stage", "stage", "stage", "context", "final"]
    final = json.loads(next(line for line in reversed(lines) if line.startswith("data:")).split(":", 1)[1])
    assert final["abstained"] is True and final["abstain_reason"] == "no_results"
    assert (
        final["answer_markdown"] == "Not found in the indexed RBI documents."
        and final["context_chunk_ids"] == []
    )
