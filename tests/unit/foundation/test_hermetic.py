"""S00-AC-9: the hermetic harness (TEST-01).

Inner sessions copy the project conftest and pytest configuration into the pytester rootdir,
because pytester's temporary rootdir has neither.
"""

import asyncio
import os
import re
import socket
from pathlib import Path

import pytest
import pytest_socket

REPO_ROOT = Path(__file__).resolve().parents[3]


def _inner_session(pytester: pytest.Pytester, source: str) -> pytest.RunResult:
    pytester.makeconftest((REPO_ROOT / "tests/conftest.py").read_text())
    pytester.makepyprojecttoml((REPO_ROOT / "pyproject.toml").read_text())
    path = pytester.makepyfile(test_inner=source)
    return pytester.runpytest_subprocess(str(path))


def test_s00_ac9_tcp_blocked_for_unmarked_tests() -> None:
    with pytest.raises(pytest_socket.SocketBlockedError):
        socket.create_connection(("127.0.0.1", 9))


async def test_s00_ac9_async_loop_works() -> None:
    await asyncio.sleep(0)


def test_s00_ac9_env_forced() -> None:
    assert os.environ["HCS_MODEL_PROVIDER"] == "fake"
    assert os.environ["HCS_TODAY"] == "2026-06-01"
    assert os.environ["HCS_DB"] == "hcs_test_default"
    assert "OPENAI_API_KEY" not in os.environ
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGSMITH_API_KEY"):
        assert name not in os.environ
    assert "HCS_DATA_DIR" not in os.environ


def test_s00_ac9_env_forced_even_with_inherited_key(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-not-a-key")
    monkeypatch.setenv("HCS_DATA_DIR", "/nonexistent-inherited")
    monkeypatch.setenv("HCS_DB", "hcs_fake")
    result = _inner_session(
        pytester,
        """
import os

def test_env():
    assert "OPENAI_API_KEY" not in os.environ
    assert os.environ["HCS_MODEL_PROVIDER"] == "fake"
    assert os.environ["HCS_DB"] == "hcs_test_default"
    assert "HCS_DATA_DIR" not in os.environ
""",
    )
    result.assert_outcomes(passed=1)


def test_s00_ac9_unknown_marker_rejected(pytester: pytest.Pytester) -> None:
    result = _inner_session(
        pytester,
        """
import pytest

@pytest.mark.slow
def test_marked():
    pass
""",
    )
    result.assert_outcomes(errors=1)
    assert result.ret != 0


def test_s00_ac9_integration_sockets_localhost_only(pytester: pytest.Pytester) -> None:
    result = _inner_session(
        pytester,
        """
import socket
import pytest
import pytest_socket

@pytest.mark.integration
def test_non_loopback_blocked():
    with pytest.raises(pytest_socket.SocketConnectBlockedError):
        socket.create_connection(("192.0.2.1", 9), timeout=1)

@pytest.mark.integration
def test_loopback_allowed():
    server = socket.create_server(("127.0.0.1", 0))
    try:
        port = server.getsockname()[1]
        client = socket.create_connection(("127.0.0.1", port), timeout=2)
        client.close()
    finally:
        server.close()
""",
    )
    result.assert_outcomes(passed=2)


def test_s00_ac9_no_openai_imports_in_unit_tests_or_fakes() -> None:
    pattern = re.compile(r"^\s*(import|from)\s+(openai|langchain_openai)\b")
    hits = [
        f"{path}:{i}"
        for root in (REPO_ROOT / "tests/unit", REPO_ROOT / "tests/fakes")
        for path in root.rglob("*.py")
        for i, line in enumerate(path.read_text().splitlines(), 1)
        if pattern.search(line)
    ]
    assert hits == []
