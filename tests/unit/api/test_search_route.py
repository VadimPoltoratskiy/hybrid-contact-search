"""P04a-T8: ``POST /search`` over HTTP (AC-1, AC-13, S04-AC-29, S04-AC-37)."""

from typing import Any

import httpx
from fastapi.testclient import TestClient

from contact_search.api.schemas import search_response_json
from contact_search.domain.models import StoreError
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import Harness, bearer, build_harness

AUTH = bearer(scn.TOKEN_LEAD_A)
POOL_QUERY = "house with a pool near Lakeview Drive"
FORBIDDEN = {
    "tenant_id",
    "agent_ids",
    "user_id",
    "embedding",
    "links",
    "contact_ids",
    "confidence",
    "email",
    "phone",
    "_id",
}
TOP_KEYS = {"search_id", "query_class", "degraded", "relaxations", "results", "possible_new_leads"}
RESULT_KEYS = {"contact_id", "name", "score", "lexical_rank", "semantic_rank", "evidence"}
PASSAGE_KEYS = {"chunk_id", "text", "source", "event_date"}


def walk_keys(node: Any) -> set[str]:
    if isinstance(node, dict):
        keys = set(node)
        for value in node.values():
            keys |= walk_keys(value)
        return keys
    if isinstance(node, list):
        out: set[str] = set()
        for value in node:
            out |= walk_keys(value)
        return out
    return set()


def test_ac01_http_name_query_no_evidence_no_relaxations(
    api_client: TestClient, harness: Harness
) -> None:
    for query in ("Pedersn", "dana.pedersen@example.test", "(512) 555-0143"):
        body = api_client.post("/search", json={"query": query}, headers=AUTH).json()
        assert body["query_class"] in {"name", "email", "phone"}
        assert body["relaxations"] == []
        assert body["possible_new_leads"] == []
        assert body["results"][0]["contact_id"] == scn.DANA
        assert all(r["evidence"] == [] for r in body["results"])
        assert all("semantic_rank" not in r for r in body["results"])
    assert harness.model_calls() == 0
    assert harness.store.calls_to("vector_search") == []


async def test_ac13_http_flag_off_descriptive_equals_baseline() -> None:
    off = build_harness(semantic_enabled=False)
    transport = httpx.ASGITransport(app=off.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        for query in (POOL_QUERY, "Dana Pedersen pool near Lakeview Drive", "Pedersen"):
            got = (await client.post("/search", json={"query": query}, headers=AUTH)).json()
            expected = search_response_json(
                (await build_harness().search.run(scn.LEAD_A, query, "lexical")).response
            )
            del got["search_id"], expected["search_id"]
            assert got == expected
            assert got["degraded"] is False
            assert got["relaxations"] == []
    assert off.model_calls() == 0
    assert off.store.calls_to("vector_search") == []


def test_s04_ac29_exact_key_sets(api_client: TestClient, harness: Harness) -> None:
    search = api_client.post("/search", json={"query": POOL_QUERY}, headers=AUTH)
    body = search.json()
    assert set(body) == TOP_KEYS
    assert body["results"]
    assert body["possible_new_leads"]
    for result in body["results"]:
        assert {"contact_id", "name", "score", "evidence"} <= set(result) <= RESULT_KEYS
        for passage in result["evidence"]:
            assert set(passage) == PASSAGE_KEYS
    for lead in body["possible_new_leads"]:
        assert set(lead) == PASSAGE_KEYS
    assert walk_keys(body).isdisjoint(FORBIDDEN)

    dana = next(r for r in body["results"] if r["contact_id"] == scn.DANA)
    chunk_ids = [p["chunk_id"] for p in dana["evidence"]]
    sid = body["search_id"]
    explain = api_client.post(
        f"/search/{sid}/explain",
        json={"contact_id": scn.DANA, "chunk_ids": chunk_ids},
        headers=AUTH,
    )
    assert explain.status_code == 200
    assert set(explain.json()) == {"text", "citations"}
    assert walk_keys(explain.json()).isdisjoint(FORBIDDEN)
    event = api_client.post(
        f"/search/{sid}/events", json={"type": "open", "contact_id": scn.DANA}, headers=AUTH
    )
    assert event.status_code == 204
    assert event.content == b""


def test_s04_ac37_http_503_service_unavailable() -> None:
    for query in ("Pedersen", POOL_QUERY):
        h = build_harness(
            store_kwargs={"raise_on": {"lexical_search": StoreError("lexical_search")}}
        )
        with TestClient(h.app) as client:
            response = client.post("/search", json={"query": query}, headers=AUTH)
        assert response.status_code == 503
        assert response.json() == {"detail": "service unavailable"}
        assert h.log.records == {}
    hydrate = build_harness(store_kwargs={"raise_on": {"hydrate_contacts": StoreError("x")}})
    with TestClient(hydrate.app) as client:
        response = client.post("/search", json={"query": POOL_QUERY}, headers=AUTH)
    assert response.status_code == 503
    assert response.text == '{"detail":"service unavailable"}'
