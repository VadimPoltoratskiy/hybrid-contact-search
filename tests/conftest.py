"""Hermetic test harness (TEST-01, A.9).

Module level imports only stdlib, pytest, pytest_asyncio, pytest_socket and pymongo. Every
``contact_search`` import happens inside the fixture body that needs it.

Socket policy: the project ``addopts`` disable sockets globally (``--disable-socket
--allow-unix-socket``). ``integration`` and ``eval`` items get only an ``allow_hosts`` marker
for loopback. They never get ``enable_socket``, which pytest-socket checks first and which
would give them unrestricted network.
"""

import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from typing import TYPE_CHECKING, Any

import pymongo
import pytest
import pytest_asyncio

if TYPE_CHECKING:
    from contact_search.adapters.fake_models import HashingEmbedder, HeuristicChatModel
    from contact_search.adapters.gazetteer import Gazetteer
    from contact_search.config import Settings

pytest_plugins = ("pytester",)

# The environment as the session started, before any fixture changed it.
_ORIGINAL_ENV: dict[str, str] = dict(os.environ)

_LOOPBACK = ["127.0.0.1", "::1"]
_FALLBACK_URI = "mongodb://localhost:27017/?directConnection=true"
_CLEARED_ALWAYS = (
    "OPENAI_API_KEY",
    "LANGSMITH_TRACING",
    "LANGCHAIN_TRACING_V2",
    "LANGSMITH_API_KEY",
    "LANGCHAIN_API_KEY",
)
_KEPT_HCS = {"HCS_MONGODB_URI"}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if item.get_closest_marker("integration") or item.get_closest_marker("eval"):
            item.add_marker(pytest.mark.allow_hosts(_LOOPBACK))


@pytest.fixture(autouse=True)
def _hermetic_env(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _CLEARED_ALWAYS:
        monkeypatch.delenv(name, raising=False)
    is_eval = request.node.get_closest_marker("eval") is not None
    if not is_eval:
        for name in list(os.environ):
            if name.startswith("HCS_") and name not in _KEPT_HCS:
                monkeypatch.delenv(name)
        monkeypatch.setenv("HCS_DB", "hcs_test_default")
    monkeypatch.setenv("HCS_MODEL_PROVIDER", "fake")
    monkeypatch.setenv("HCS_TODAY", "2026-06-01")


# ---------------------------------------------------------------- settings and models


@pytest.fixture
def make_settings() -> Callable[..., "Settings"]:
    from contact_search.config import Settings

    def _make(**overrides: Any) -> Settings:
        return Settings(_env_file=None, **overrides)

    return _make


_MINI_GAZETTEER_ENTRIES: list[dict[str, Any]] = [
    {
        "place_id": "ct_0001",
        "kind": "city",
        "name": "Harrow Bay",
        "aliases": ["harrow bay"],
        "lat": 30.2950,
        "lng": -97.7900,
        "zip": None,
        "city": "Harrow Bay",
        "neighbourhood": None,
        "precision": "coarse",
    },
    {
        "place_id": "nb_0001",
        "kind": "neighbourhood",
        "name": "Lakeview",
        "aliases": ["lakeview"],
        "lat": 30.3139,
        "lng": -97.8107,
        "zip": "40712",
        "city": "Harrow Bay",
        "neighbourhood": "Lakeview",
        "precision": "fine",
    },
    {
        "place_id": "nb_0002",
        "kind": "neighbourhood",
        "name": "Old Mill",
        "aliases": ["old mill"],
        "lat": 30.3302,
        "lng": -97.8251,
        "zip": "40713",
        "city": "Harrow Bay",
        "neighbourhood": "Old Mill",
        "precision": "fine",
    },
    {
        "place_id": "st_0001",
        "kind": "street",
        "name": "Lakeview Drive",
        "aliases": ["lakeview drive", "lakeview dr"],
        "lat": 30.31456,
        "lng": -97.81234,
        "zip": "40712",
        "city": "Harrow Bay",
        "neighbourhood": "Lakeview",
        "precision": "fine",
    },
    {
        "place_id": "st_0002",
        "kind": "street",
        "name": "Birchwood Lane",
        "aliases": ["birchwood lane", "birchwood ln"],
        "lat": 30.3121,
        "lng": -97.8055,
        "zip": "40712",
        "city": "Harrow Bay",
        "neighbourhood": "Lakeview",
        "precision": "fine",
    },
    {
        "place_id": "st_0003",
        "kind": "street",
        "name": "Mill Road",
        "aliases": ["mill road", "mill rd"],
        "lat": 30.3315,
        "lng": -97.8270,
        "zip": "40713",
        "city": "Harrow Bay",
        "neighbourhood": "Old Mill",
        "precision": "fine",
    },
    {
        "place_id": "st_0004",
        "kind": "street",
        "name": "Quarry Street",
        "aliases": ["quarry street", "quarry st"],
        "lat": 30.3288,
        "lng": -97.8222,
        "zip": "40713",
        "city": "Harrow Bay",
        "neighbourhood": "Old Mill",
        "precision": "fine",
    },
    {
        "place_id": "zp_40712",
        "kind": "zip",
        "name": "40712",
        "aliases": ["40712"],
        "lat": 30.3101,
        "lng": -97.8065,
        "zip": "40712",
        "city": "Harrow Bay",
        "neighbourhood": None,
        "precision": "coarse",
    },
    {
        "place_id": "zp_40713",
        "kind": "zip",
        "name": "40713",
        "aliases": ["40713"],
        "lat": 30.3290,
        "lng": -97.8240,
        "zip": "40713",
        "city": "Harrow Bay",
        "neighbourhood": None,
        "precision": "coarse",
    },
]


@pytest.fixture
def mini_gazetteer_entries() -> list[dict[str, Any]]:
    return [dict(e, aliases=list(e["aliases"])) for e in _MINI_GAZETTEER_ENTRIES]


@pytest.fixture
def mini_gazetteer(mini_gazetteer_entries: list[dict[str, Any]]) -> "Gazetteer":
    from contact_search.adapters.gazetteer import Gazetteer

    return Gazetteer.from_entries(mini_gazetteer_entries)


@pytest.fixture
def fake_embedder() -> "HashingEmbedder":
    from contact_search.adapters.fake_models import HashingEmbedder

    return HashingEmbedder(512)


@pytest.fixture
def fake_chat(mini_gazetteer: "Gazetteer") -> "HeuristicChatModel":
    from contact_search.adapters.fake_models import HeuristicChatModel

    return HeuristicChatModel(mini_gazetteer)


# ---------------------------------------------------------------- Atlas (integration only)


def _drop_databases(uri: str, names: list[str]) -> None:
    if not names:
        return
    client: pymongo.MongoClient[dict[str, Any]] = pymongo.MongoClient(
        uri, serverSelectionTimeoutMS=3000
    )
    try:
        for name in names:
            client.drop_database(name)
    finally:
        client.close()


@pytest.fixture(scope="session")
def atlas_uri() -> str:
    uri = _ORIGINAL_ENV.get("HCS_MONGODB_URI") or _FALLBACK_URI
    client: pymongo.MongoClient[dict[str, Any]] = pymongo.MongoClient(
        uri, serverSelectionTimeoutMS=3000
    )
    try:
        client.admin.command("ping")
    except Exception:
        pytest.fail("Atlas not reachable: run `docker compose up -d --wait`", pytrace=False)
    finally:
        client.close()
    return uri


@pytest.fixture
def atlas_db_name(atlas_uri: str) -> Iterator[Callable[[], str]]:
    created: list[str] = []

    def _new() -> str:
        name = f"hcs_test_{uuid.uuid4().hex[:8]}"
        created.append(name)
        return name

    yield _new
    _drop_databases(atlas_uri, created)


@pytest.fixture(scope="module")
def atlas_module_db_name(atlas_uri: str) -> Iterator[str]:
    name = f"hcs_test_{uuid.uuid4().hex[:8]}"
    yield name
    _drop_databases(atlas_uri, [name])


@pytest.fixture(scope="session")
def e2e_db_name() -> str:
    return _ORIGINAL_ENV.get("HCS_DB") or "hcs_fake"


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def atlas_client(atlas_uri: str) -> AsyncIterator[Any]:
    from contact_search.adapters.mongo.client import create_client

    client = create_client(atlas_uri)
    try:
        yield client
    finally:
        await client.close()
