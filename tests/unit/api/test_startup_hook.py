"""P04g-T6: the optional ``create_app`` startup hook (S04-AC-59, S04-AC-60, S04-AC-62).

The hook runs in the FastAPI lifespan, which ``TestClient`` enters only inside ``with``.
Hermetic: the scenario harness only (TEST-01).
"""

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contact_search.api.app import StartupHook, create_app
from contact_search.query.warmup import WARMUP_EMBED_TEXT, WARMUP_QUERY
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import Harness, bearer, build_harness


def _app(h: Harness, startup: StartupHook | None = None) -> FastAPI:
    return create_app(
        search=h.search,
        explain=h.explain,
        feedback=h.feedback,
        registry=h.tokens,
        startup=startup,
    )


def _events(caplog: pytest.LogCaptureFixture, event: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "event", None) == event]


def _search_ok(client: TestClient) -> None:
    response = client.post("/search", json={"query": "Pedersen"}, headers=bearer(scn.TOKEN_LEAD_A))
    assert response.status_code == 200


# ---------------------------------------------------------------- S04-AC-59


def test_s04_ac59_startup_hook_runs_before_first_request() -> None:
    events: list[str] = []

    async def hook() -> None:
        events.append("warm")

    h = build_harness()
    with TestClient(_app(h, hook)) as client:
        assert events == ["warm"]  # before any request
        response = client.get("/healthz")
        assert response.status_code == 200
        _search_ok(client)
    assert events == ["warm"]  # exactly once


def test_s04_ac59_lifespan_runs_warm_up() -> None:
    h = build_harness()
    with TestClient(_app(h, h.search.warm_up)) as client:
        assert h.chat.parse_calls == [(WARMUP_QUERY, scn.TODAY)]
        assert h.embedder.calls == [("embed_query", WARMUP_EMBED_TEXT)]
        assert client.get("/healthz").status_code == 200


# ---------------------------------------------------------------- S04-AC-60


def test_s04_ac60_failing_hook_does_not_stop_app(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="contact_search")

    async def hook() -> None:
        raise RuntimeError("secret")

    h = build_harness()
    with TestClient(_app(h, hook)) as client:
        assert client.get("/healthz").status_code == 200
        _search_ok(client)
    failed = _events(caplog, "startup_hook_failed")
    assert len(failed) == 1
    assert failed[0].__dict__["error_type"] == "RuntimeError"
    for record in caplog.records:
        assert "secret" not in record.getMessage() + repr(record.__dict__)

    caplog.clear()
    h = build_harness(parse_script={WARMUP_QUERY: RuntimeError("provider down")})
    with TestClient(_app(h, h.search.warm_up)) as client:
        assert client.get("/healthz").status_code == 200
        _search_ok(client)
    assert len(_events(caplog, "model_warmup_failed")) == 1
    assert _events(caplog, "startup_hook_failed") == []


# ---------------------------------------------------------------- S04-AC-62


def test_s04_ac62_no_hook_no_lifespan_calls() -> None:
    h = build_harness()
    with TestClient(_app(h)) as client:
        assert h.model_calls() == 0
        assert client.get("/healthz").status_code == 200
    assert h.model_calls() == 0
