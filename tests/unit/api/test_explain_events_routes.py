"""P04a-T8: explain and events over HTTP (AC-8, S04-AC-31..S04-AC-33, S04-AC-39, S04-AC-40)."""

from typing import Any

from fastapi.testclient import TestClient

from contact_search.adapters.fake_models import Delay
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import Harness, bearer, build_harness
from tests.fakes.search.stores import InMemorySearchLog

AUTH = bearer(scn.TOKEN_LEAD_A)
POOL_QUERY = "house with a pool near Lakeview Drive"
NOT_FOUND = '{"detail":"not found"}'


def _search(client: TestClient, query: str = POOL_QUERY, token: str = scn.TOKEN_LEAD_A) -> Any:
    response = client.post("/search", json={"query": query}, headers=bearer(token))
    assert response.status_code == 200
    return response.json()


def _dana_evidence(body: Any) -> list[str]:
    dana = next(r for r in body["results"] if r["contact_id"] == scn.DANA)
    return [p["chunk_id"] for p in dana["evidence"]]


def test_ac08_http_explain_roundtrip(api_client: TestClient, harness: Harness) -> None:
    body = _search(api_client)
    assert harness.chat.explain_calls == []
    requested = _dana_evidence(body)[:2]
    response = api_client.post(
        f"/search/{body['search_id']}/explain",
        json={"contact_id": scn.DANA, "chunk_ids": [*requested, requested[0]]},
        headers=AUTH,
    )
    assert response.status_code == 200
    explanation = response.json()
    assert set(explanation) == {"text", "citations"}
    assert explanation["citations"]
    assert set(explanation["citations"]) <= set(requested)
    assert "\n" not in explanation["text"]
    assert len(explanation["text"]) <= 300
    ((_, passages),) = harness.chat.explain_calls
    assert [p.chunk_id for p in passages] == requested


def test_s04_ac31_byte_identical_404_bodies(api_client: TestClient, harness: Harness) -> None:
    body = _search(api_client)
    sid = body["search_id"]
    evidence = _dana_evidence(body)
    restricted = _search(
        api_client, "Email from Priya about selling her townhouse", scn.TOKEN_RESTRICTED_A
    )
    cases = [
        ("0" * 32, scn.TOKEN_LEAD_A, scn.DANA, evidence),  # unknown search
        (sid, scn.TOKEN_RESTRICTED_A, scn.DANA, evidence),  # other user, same tenant
        (sid, scn.TOKEN_LEAD_B, scn.DANA, evidence),  # other tenant
        (sid, scn.TOKEN_LEAD_A, scn.LEE, evidence),  # contact without that evidence
        (sid, scn.TOKEN_LEAD_A, scn.DANA, ["x:1:0"]),  # no surviving chunk
        (restricted["search_id"], scn.TOKEN_RESTRICTED_A, scn.PRIYA, [scn.CROSS_VISIBILITY_CHUNK]),
    ]
    bodies = set()
    for search_id, token, contact_id, chunk_ids in cases:
        response = api_client.post(
            f"/search/{search_id}/explain",
            json={"contact_id": contact_id, "chunk_ids": chunk_ids},
            headers=bearer(token),
        )
        assert response.status_code == 404
        bodies.add(response.content)
    assert bodies == {NOT_FOUND.encode()}
    assert harness.chat.explain_calls == []


def test_s04_ac32_http_503_explanation_unavailable() -> None:
    for scripted in (
        {"text": "x", "citations": ["bogus:1:0"]},
        {"text": "", "citations": [scn.DANA_POOL_CHUNK]},
        RuntimeError("openai failure gpt-4.1-mini"),
        Delay(5.0),
    ):
        h = build_harness(explain_script={POOL_QUERY: scripted}, search_timeout_ms=200)
        with TestClient(h.app) as client:
            body = _search(client)
            response = client.post(
                f"/search/{body['search_id']}/explain",
                json={"contact_id": scn.DANA, "chunk_ids": _dana_evidence(body)},
                headers=AUTH,
            )
        assert response.status_code == 503
        assert response.text == '{"detail":"explanation unavailable"}'


def test_s04_ac33_http_flag_off_404() -> None:
    h = build_harness(semantic_enabled=False)
    with TestClient(h.app) as client:
        body = _search(client, "Pedersen")
        response = client.post(
            f"/search/{body['search_id']}/explain",
            json={"contact_id": scn.DANA, "chunk_ids": [scn.DANA_POOL_CHUNK]},
            headers=AUTH,
        )
    assert response.status_code == 404
    assert response.text == NOT_FOUND
    assert h.chat.explain_calls == []


def test_s04_ac39_http_204_404_422(api_client: TestClient, harness: Harness) -> None:
    body = _search(api_client, "Pedersen")
    sid = body["search_id"]
    ok = api_client.post(
        f"/search/{sid}/events", json={"type": "click", "contact_id": scn.DANA}, headers=AUTH
    )
    assert ok.status_code == 204
    assert ok.content == b""
    assert [e.at for e in harness.log.events[sid]] == [scn.NOW]
    foreign = api_client.post(
        f"/search/{sid}/events",
        json={"type": "click", "contact_id": scn.DANA},
        headers=bearer(scn.TOKEN_LEAD_B),
    )
    assert foreign.status_code == 404
    assert foreign.text == NOT_FOUND
    not_in_results = api_client.post(
        f"/search/{sid}/events", json={"type": "open", "contact_id": scn.MARIA}, headers=AUTH
    )
    assert not_in_results.status_code == 404
    assert not_in_results.text == NOT_FOUND
    bad_type = api_client.post(
        f"/search/{sid}/events", json={"type": "purchase", "contact_id": scn.DANA}, headers=AUTH
    )
    assert bad_type.status_code == 422
    assert bad_type.json() == {"detail": "invalid request"}
    assert len(harness.log.events[sid]) == 1


def test_s04_ac40_http_write_failure_200_then_404() -> None:
    log = InMemorySearchLog(raise_on_write=RuntimeError("search_log down"))
    h = build_harness(log=log)
    with TestClient(h.app) as client:
        body = _search(client)
        assert body["results"]
        sid = body["search_id"]
        explain = client.post(
            f"/search/{sid}/explain",
            json={"contact_id": scn.DANA, "chunk_ids": _dana_evidence(body)},
            headers=AUTH,
        )
        event = client.post(
            f"/search/{sid}/events", json={"type": "click", "contact_id": scn.DANA}, headers=AUTH
        )
    assert explain.status_code == 404
    assert explain.text == NOT_FOUND
    assert event.status_code == 404
    assert event.text == NOT_FOUND
