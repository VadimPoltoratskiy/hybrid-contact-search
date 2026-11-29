"""P04a-T8: bearer auth is fail-closed and resolves before the body (S04-AC-2, A07)."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.fakes.search import scenario as scn
from tests.fakes.search.app import Harness

SID = "0" * 32
ROUTES = {
    "search": ("/search", {"query": "Pedersen"}),
    "explain": (f"/search/{SID}/explain", {"contact_id": scn.DANA, "chunk_ids": ["x:1:0"]}),
    "events": (f"/search/{SID}/events", {"type": "click", "contact_id": scn.DANA}),
}
SCHEMA_INVALID = {
    "search": {"query": 5, "tenant_id": "x"},
    "explain": {"contact_id": scn.DANA, "chunk_ids": ["a", "b", "c", "d"]},
    "events": {"type": "purchase", "contact_id": scn.DANA},
}
UNAUTHORIZED = {"detail": "unauthorized"}


def _untouched(h: Harness) -> None:
    assert h.store.calls == []
    assert h.model_calls() == 0
    assert h.log.calls == []


@pytest.mark.parametrize("route", list(ROUTES))
@pytest.mark.parametrize(
    "header",
    [None, "Basic x", "Bearer", "Bearer ", "Bearer unknown-token", f"Token {scn.TOKEN_LEAD_A}"],
    ids=["missing", "basic", "bearer-no-space", "bearer-empty", "unknown", "other-scheme"],
)
def test_s04_ac2_bad_auth_is_401(
    route: str, header: str | None, api_client: TestClient, harness: Harness
) -> None:
    path, body = ROUTES[route]
    headers = {} if header is None else {"Authorization": header}
    response = api_client.post(path, json=body, headers=headers)
    assert response.status_code == 401
    assert response.json() == UNAUTHORIZED
    assert scn.TOKEN_LEAD_A not in response.text
    _untouched(harness)


@pytest.mark.parametrize("route", list(ROUTES))
def test_s04_ac2_no_token_schema_invalid_json_is_401(
    route: str, api_client: TestClient, harness: Harness
) -> None:
    path, _ = ROUTES[route]
    response = api_client.post(path, json=SCHEMA_INVALID[route])
    assert response.status_code == 401
    assert response.json() == UNAUTHORIZED
    _untouched(harness)


@pytest.mark.parametrize("route", list(ROUTES))
def test_s04_ac2_no_token_malformed_json_is_401(
    route: str, api_client: TestClient, harness: Harness
) -> None:
    path, _ = ROUTES[route]
    response = api_client.post(
        path, content=b'{"query":', headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 401
    assert response.json() == UNAUTHORIZED
    _untouched(harness)


async def test_s04_ac2_scheme_is_case_insensitive(
    async_client: httpx.AsyncClient, harness: Harness
) -> None:
    response = await async_client.post(
        "/search",
        content=json.dumps({"query": "Pedersen"}),
        headers={"Authorization": f"bEaReR {scn.TOKEN_LEAD_A}"},
    )
    assert response.status_code == 200
    assert harness.store.calls_to("lexical_search")
