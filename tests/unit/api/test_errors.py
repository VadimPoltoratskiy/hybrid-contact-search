"""P04a-T8: fixed error bodies with no internals (S04-AC-41, OQ-3, OWASP A02/A09)."""

import pytest
from fastapi.testclient import TestClient

from contact_search.domain.models import StoreError
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import Harness, bearer, build_harness

AUTH = bearer(scn.TOKEN_LEAD_A)
POOL_QUERY = "house with a pool near Lakeview Drive"
LEAKS = (
    "Traceback",
    "pymongo",
    "Operation",
    "openai",
    "gpt-4.1-mini",
    "mongodb://",
    "hcs_fake",
    "hashing-v1",
    "heuristic-v1",
    scn.TOKEN_LEAD_A,
)
DRIVER_MESSAGE = (
    "pymongo.errors.OperationFailure: Operation failed on "
    "mongodb://user:pw@atlas:27017/hcs_fake, full error: {'ok': 0}"
)


def _client(h: Harness) -> TestClient:
    return TestClient(h.app, raise_server_exceptions=False)


def _assert_clean(text: str) -> None:
    for leak in LEAKS:
        assert leak not in text, leak


def test_s04_ac41_fixed_bodies_no_internals(monkeypatch: pytest.MonkeyPatch) -> None:
    # Store raising an unexpected driver-like error: 500 internal error.
    h = build_harness(store_kwargs={"raise_on": {"lexical_search": RuntimeError(DRIVER_MESSAGE)}})
    with _client(h) as client:
        response = client.post("/search", json={"query": "Pedersen"}, headers=AUTH)
    assert response.status_code == 500
    assert response.text == '{"detail":"internal error"}'
    _assert_clean(response.text)

    # Store raising the domain StoreError with driver-like text: 503 service unavailable.
    h = build_harness(store_kwargs={"raise_on": {"lexical_search": StoreError(DRIVER_MESSAGE)}})
    with _client(h) as client:
        response = client.post("/search", json={"query": "Pedersen"}, headers=AUTH)
    assert response.status_code == 503
    assert response.text == '{"detail":"service unavailable"}'

    # Model failures: parse degrades (200, no model text); explain is 503.
    model_error = RuntimeError("openai.APIError: gpt-4.1-mini rate limited, key sk-test")
    h = build_harness(parse_script={POOL_QUERY: model_error})
    with _client(h) as client:
        search = client.post("/search", json={"query": POOL_QUERY}, headers=AUTH)
        assert search.status_code == 200
        assert search.json()["degraded"] is True
        _assert_clean(search.text)
    h = build_harness(explain_script={POOL_QUERY: model_error})
    with _client(h) as client:
        body = client.post("/search", json={"query": POOL_QUERY}, headers=AUTH).json()
        dana = next(r for r in body["results"] if r["contact_id"] == scn.DANA)
        explain = client.post(
            f"/search/{body['search_id']}/explain",
            json={"contact_id": scn.DANA, "chunk_ids": [p["chunk_id"] for p in dana["evidence"]]},
            headers=AUTH,
        )
    assert explain.status_code == 503
    assert explain.text == '{"detail":"explanation unavailable"}'

    # A validator bug: 500 internal error, nothing leaked.
    def broken(raw: object, *, today: object) -> object:
        raise RuntimeError("Traceback (most recent call last): settings mongodb://x hcs_fake")

    monkeypatch.setattr("contact_search.query.semantic.validate_parsed_query", broken)
    h = build_harness()
    with _client(h) as client:
        response = client.post("/search", json={"query": POOL_QUERY}, headers=AUTH)
    assert response.status_code == 500
    assert response.text == '{"detail":"internal error"}'


def test_s04_ac41_error_responses_carry_security_headers() -> None:
    h = build_harness(store_kwargs={"raise_on": {"lexical_search": RuntimeError(DRIVER_MESSAGE)}})
    with _client(h) as client:
        responses = [
            client.post("/search", json={"query": "Pedersen"}, headers=AUTH),  # 500
            client.post("/search", json={"query": "Pedersen"}),  # 401
            client.get("/nope"),  # 404
            client.post("/search", json={"query": 5}, headers=AUTH),  # 422
        ]
    assert [r.status_code for r in responses] == [500, 401, 404, 422]
    assert responses[0].text == '{"detail":"internal error"}'
    for response in responses:
        assert response.headers["content-security-policy"].startswith("default-src 'self'")
        assert response.headers["x-content-type-options"] == "nosniff"


def test_s04_ac41_other_statuses_use_reason_phrase(api_client: TestClient) -> None:
    wrong_method = api_client.get("/search", headers=AUTH)
    assert wrong_method.status_code == 405
    assert wrong_method.json() == {"detail": "method not allowed"}
    missing = api_client.get("/nope")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "not found"}
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert api_client.get(path).status_code == 404
