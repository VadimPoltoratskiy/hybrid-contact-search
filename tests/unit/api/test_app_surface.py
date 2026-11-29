"""P04a-T8: unauthenticated surface, static mount and security headers (S04-AC-42, S06-AC-2)."""

from pathlib import Path

from fastapi.testclient import TestClient

from contact_search.api.app import CONTENT_SECURITY_POLICY
from tests.fakes.search.app import Harness, build_harness

CSP = (
    "default-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'"
)


def _no_calls(h: Harness) -> None:
    assert h.store.calls == []
    assert h.model_calls() == 0
    assert h.log.calls == []


def test_s04_ac42_healthz_without_token() -> None:
    h = build_harness()
    with TestClient(h.app) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    _no_calls(h)


def test_s04_ac42_root_without_token_empty_static_dir(tmp_path: Path) -> None:
    h = build_harness(static_dir=tmp_path)
    with TestClient(h.app) as client:
        response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["content-security-policy"] == CSP == CONTENT_SECURITY_POLICY
    assert response.headers["x-content-type-options"] == "nosniff"
    _no_calls(h)


def test_s04_ac42_root_serves_index_and_static_assets(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<!doctype html><title>fixture page</title>")
    (tmp_path / "app.js").write_text("// fixture")
    h = build_harness(static_dir=tmp_path)
    with TestClient(h.app) as client:
        root = client.get("/")
        asset = client.get("/static/app.js")
        missing_dir = build_harness(static_dir=tmp_path / "absent")
        with TestClient(missing_dir.app) as other:
            placeholder = other.get("/")
            no_mount = other.get("/static/app.js")
    assert root.status_code == 200
    assert "fixture page" in root.text
    assert root.headers["content-type"].startswith("text/html")
    assert root.headers["content-security-policy"] == CSP
    assert asset.status_code == 200
    assert asset.text == "// fixture"
    assert asset.headers["x-content-type-options"] == "nosniff"
    assert placeholder.status_code == 200
    assert placeholder.headers["content-type"].startswith("text/html")
    assert no_mount.status_code == 404
    _no_calls(h)


def test_s04_ac42_headers_on_api_and_error_responses(api_client: TestClient) -> None:
    for response in (api_client.get("/healthz"), api_client.post("/search", json={})):
        assert response.headers["content-security-policy"] == CSP
        assert response.headers["x-content-type-options"] == "nosniff"
    assert "access-control-allow-origin" not in api_client.get("/healthz").headers
