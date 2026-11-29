"""Hermetic API fixtures (in-process ASGI, no TCP). PLAN-SPEC-06 ``test_static.py`` uses them."""

from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.fakes.search.app import Harness, build_harness


@pytest.fixture
def harness() -> Harness:
    return build_harness()


@pytest.fixture
def api_client(harness: Harness) -> Iterator[TestClient]:
    with TestClient(harness.app) as client:
        yield client


@pytest.fixture
async def async_client(harness: Harness) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=harness.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
