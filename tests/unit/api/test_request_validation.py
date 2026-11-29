"""P04a-T8: strict request bodies (S04-AC-3, S04-AC-11, OWASP A08)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.fakes.search import scenario as scn
from tests.fakes.search.app import Harness, bearer

SID = "0" * 32
INVALID = {"detail": "invalid request"}
AUTH = bearer(scn.TOKEN_LEAD_A)


def _untouched(h: Harness) -> None:
    assert h.store.calls == []
    assert h.model_calls() == 0
    assert h.log.calls == []


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/search", {"query": "x", "tenant_id": "brk_2"}),
        ("/search", {"query": "x", "agent_ids": ["agt_201"]}),
        ("/search", {"query": {"$ne": None}}),
        ("/search", {"query": 5}),
        ("/search", {"query": ["Pedersen"]}),
        ("/search", {}),
        ("/search", ["Pedersen"]),
        (f"/search/{SID}/explain", {"contact_id": scn.DANA, "chunk_ids": ["a"], "text": "x"}),
        (f"/search/{SID}/explain", {"contact_id": scn.DANA, "chunk_ids": ["a", "b", "c", "d"]}),
        (f"/search/{SID}/explain", {"contact_id": scn.DANA, "chunk_ids": []}),
        (f"/search/{SID}/explain", {"contact_id": "", "chunk_ids": ["a"]}),
        (f"/search/{SID}/explain", {"contact_id": scn.DANA, "chunk_ids": [""]}),
        (f"/search/{SID}/explain", {"contact_id": scn.DANA, "chunk_ids": [1]}),
        (f"/search/{SID}/events", {"type": "click", "contact_id": scn.DANA, "scope": {}}),
        (f"/search/{SID}/events", {"type": "click", "contact_id": scn.DANA, "user_id": "u"}),
        (f"/search/{SID}/events", {"type": "purchase", "contact_id": scn.DANA}),
        (f"/search/{SID}/events", {"type": "click", "contact_id": 7}),
    ],
)
def test_s04_ac3_schema_violations_are_422(
    path: str, body: Any, api_client: TestClient, harness: Harness
) -> None:
    response = api_client.post(path, json=body, headers=AUTH)
    assert response.status_code == 422
    assert response.json() == INVALID
    _untouched(harness)


@pytest.mark.parametrize("path", ["/search", f"/search/{SID}/explain", f"/search/{SID}/events"])
@pytest.mark.parametrize("raw", [b'{"query":', b"", b"not json", b'{"query": "x"} trailing'])
def test_s04_ac3_malformed_json_with_token_is_422(
    path: str, raw: bytes, api_client: TestClient, harness: Harness
) -> None:
    headers = {**AUTH, "Content-Type": "application/json"}
    response = api_client.post(path, content=raw, headers=headers)
    assert response.status_code == 422
    assert response.json() == INVALID
    _untouched(harness)


def test_s04_ac11_http_301_vs_300_and_whitespace(api_client: TestClient, harness: Harness) -> None:
    for bad in ("a" * 301, "   ", "\t\n", "\u0000\u200b"):
        response = api_client.post("/search", json={"query": bad}, headers=AUTH)
        assert response.status_code == 422
        assert response.json() == INVALID
    _untouched(harness)
    ok = api_client.post("/search", json={"query": "a" * 300}, headers=AUTH)
    assert ok.status_code == 200
