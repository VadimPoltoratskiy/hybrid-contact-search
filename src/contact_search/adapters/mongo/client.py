"""Mongo client helpers for atlas-local (ADR-008, ADR-012). Imports pymongo and domain only.

Index apply, the queryable wait and the dimensions read live in ``mongo/indexes.py`` (P03).
mongot reads writes through change streams, so ``$search`` and ``$vectorSearch`` lag behind
writes: callers use ``wait_until_searchable`` instead of sleeping.
"""

import asyncio
import time
from collections.abc import Sequence
from typing import Any, Final, Literal

from pymongo import AsyncMongoClient
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import (
    CollectionInvalid,
    ConnectionFailure,
    OperationFailure,
    ServerSelectionTimeoutError,
)
from pymongo.monitoring import CommandListener

DEFAULT_URI: Final = "mongodb://localhost:27017/?directConnection=true"
_MAX_CANDIDATES: Final = 10000
_NAMESPACE_EXISTS: Final = 48

SearchKind = Literal["search", "vectorSearch"]


class AtlasUnavailable(Exception):
    """Atlas cannot be reached. The message never contains the URI."""

    def __init__(self) -> None:
        super().__init__("Atlas is not reachable: run `docker compose up -d --wait`")


class SearchNotVisible(TimeoutError):
    """mongot did not reach the expected searchable count in time."""

    def __init__(self, index: str, tenant_id: str, expected: int, observed: int) -> None:
        self.index = index
        self.tenant_id = tenant_id
        self.expected = expected
        self.observed = observed
        super().__init__(
            f"index {index!r}: expected {expected} searchable documents for tenant "
            f"{tenant_id!r}, observed {observed}"
        )


def create_client(
    uri: str,
    *,
    server_selection_timeout_ms: int | None = None,
    event_listeners: Sequence[CommandListener] = (),
) -> AsyncMongoClient[dict[str, Any]]:
    """A lazy (not yet connected) client with ``tz_aware=True`` and ``appname="hcs"``."""
    kwargs: dict[str, Any] = {"tz_aware": True, "appname": "hcs"}
    if server_selection_timeout_ms is not None:
        kwargs["serverSelectionTimeoutMS"] = server_selection_timeout_ms
    if event_listeners:
        kwargs["event_listeners"] = list(event_listeners)
    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(uri, **kwargs)
    return client


async def ping(client: AsyncMongoClient[dict[str, Any]]) -> None:
    try:
        await client.admin.command("ping")
    except (ServerSelectionTimeoutError, ConnectionFailure):
        raise AtlasUnavailable from None


async def ensure_collection(db: AsyncDatabase[dict[str, Any]], name: str) -> None:
    """Create the collection if it does not exist (idempotent, race-safe)."""
    try:
        await db.create_collection(name)
    except CollectionInvalid:
        pass
    except OperationFailure as exc:
        if exc.code != _NAMESPACE_EXISTS:
            raise


def probe_vector(dims: int) -> list[float]:
    """``[1.0, 0.0, ...]``: a valid non-zero query vector of ``dims`` components."""
    if dims < 1:
        raise ValueError("dims must be >= 1")
    return [1.0] + [0.0] * (dims - 1)


async def count_searchable(
    coll: AsyncCollection[dict[str, Any]],
    *,
    kind: SearchKind,
    index: str,
    tenant_id: str,
    dims: int | None = None,
    cap: int = _MAX_CANDIDATES,
) -> int:
    """How many of the tenant's documents mongot currently returns for ``index``."""
    if kind == "search":
        pipeline: list[dict[str, Any]] = [
            {
                "$searchMeta": {
                    "index": index,
                    "count": {"type": "total"},
                    "equals": {"path": "tenant_id", "value": tenant_id},
                }
            }
        ]
        docs = await (await coll.aggregate(pipeline)).to_list()
        if not docs:
            return 0
        return int(docs[0].get("count", {}).get("total", 0))
    if dims is None:
        raise ValueError("dims is required for kind='vectorSearch'")
    limit = max(1, min(_MAX_CANDIDATES, cap))
    pipeline = [
        {
            "$vectorSearch": {
                "index": index,
                "path": "embedding",
                "queryVector": probe_vector(dims),
                "numCandidates": limit,
                "limit": limit,
                "filter": {"tenant_id": {"$eq": tenant_id}},
            }
        },
        {"$count": "n"},
    ]
    docs = await (await coll.aggregate(pipeline)).to_list()
    return int(docs[0]["n"]) if docs else 0


async def wait_until_searchable(
    coll: AsyncCollection[dict[str, Any]],
    *,
    kind: SearchKind,
    index: str,
    tenant_id: str,
    expected: int,
    dims: int | None = None,
    timeout_s: float = 30,
    poll_s: float = 0.25,
) -> None:
    """Poll until mongot returns exactly ``expected`` documents for the tenant.

    The cap is ``expected + 1``, so a lingering deleted document makes the count exceed
    ``expected`` instead of being hidden by the limit.
    """
    cap = min(_MAX_CANDIDATES, expected + 1)
    deadline = time.monotonic() + timeout_s
    observed = -1
    while True:
        observed = await count_searchable(
            coll, kind=kind, index=index, tenant_id=tenant_id, dims=dims, cap=cap
        )
        if observed == expected:
            return
        if time.monotonic() >= deadline:
            raise SearchNotVisible(index, tenant_id, expected, observed)
        await asyncio.sleep(poll_s)
