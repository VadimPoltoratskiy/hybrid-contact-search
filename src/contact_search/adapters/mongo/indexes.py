"""Managed collections, secondary indexes and the two Atlas search indexes (SPEC-03).

Adapter layer (ARCH-04): imports stdlib, pymongo, ``domain`` and its ``mongo`` siblings only.
Settings arrive as plain values (``dims``, ``db_name``). The definition bodies live in
``indexes/*.json``; the index name is the file stem, and the type and target collection are
fixed here (``MANAGED_SEARCH_INDEXES``).

- ``apply_indexes`` is idempotent: a missing index is created, a matching one is left alone, a
  changed ``contacts_search`` is updated in place, and a changed ``contact_chunks_vec`` is
  dropped and recreated under the same name (ADR-008 "Decision update (2026-11-29)"). A
  ``numDimensions`` change is refused before any search-index write (D14). A listed entry with
  status ``DOES_NOT_EXIST`` or ``DELETING`` (stale, e.g. right after ``dropDatabase``) counts as
  absent: apply waits until it leaves the listing, then creates it, and its ``numDimensions``
  is never compared (S03-AC-28).
- ``ensure_collections`` adds the four ``contact_chunks`` place indexes (``tenant_geohash6``,
  ``tenant_geohash5``, ``tenant_zip``, ``tenant_city``) that serve the degraded place chunk
  query; a plain index whose key pattern already exists under any name is left alone
  (S03-AC-26, S03-AC-27, ADR-015).
- ``probe_search_service`` is read-only; ``wait_for_search_service`` retries it only on network
  errors and ``RETRYABLE_STARTUP_CODES``. Index conflicts are real errors and never retried.
- ``wait_ready`` waits until an index is ``READY`` and queryable (with the desired definition);
  ``wait_searchable`` waits until mongot returns every tenant's documents.
"""

import asyncio
import copy
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from pymongo import ASCENDING, IndexModel
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import (
    AutoReconnect,
    ConnectionFailure,
    OperationFailure,
    ServerSelectionTimeoutError,
)
from pymongo.operations import SearchIndexModel

from contact_search.adapters.mongo.client import (
    SearchNotVisible,
    ensure_collection,
    wait_until_searchable,
)

Doc = dict[str, Any]
Database = AsyncDatabase[Doc]
Collection = AsyncCollection[Doc]
SearchKind = Literal["search", "vectorSearch"]
ApplyStatus = Literal["created", "updated", "unchanged"]
Sleep = Callable[[float], Awaitable[None]]
Clock = Callable[[], float]

# Fixed values (S03-Q8): module constants, not settings. Bootstrap reads them at call time.
APPLY_WAIT_S: Final = 120
SEARCHABLE_WAIT_S: Final = 30
STARTUP_RETRY_S: Final = 30
VECTOR_CANDIDATE_CEILING: Final = 10000

SEARCH_INDEX: Final = "contacts_search"
VECTOR_INDEX: Final = "contact_chunks_vec"

MANAGED_SEARCH_INDEXES: Final[tuple[tuple[str, str, SearchKind], ...]] = (
    ("contacts", SEARCH_INDEX, "search"),
    ("contact_chunks", VECTOR_INDEX, "vectorSearch"),
)
MANAGED_COLLECTIONS: Final[tuple[str, ...]] = (
    "contacts",
    "contact_chunks",
    "ingest_state",
    "dead_letter",
    "search_log",
)

SECONDARY_INDEXES: Final[dict[str, tuple[IndexModel, ...]]] = {
    "contacts": (
        IndexModel([("contact_id", ASCENDING)], name="contact_id_unique", unique=True),
        IndexModel([("tenant_id", ASCENDING), ("email", ASCENDING)], name="tenant_email"),
        IndexModel([("tenant_id", ASCENDING), ("phone", ASCENDING)], name="tenant_phone"),
        IndexModel([("tenant_id", ASCENDING), ("geohash6", ASCENDING)], name="tenant_geohash6"),
    ),
    "contact_chunks": (
        IndexModel([("chunk_id", ASCENDING)], name="chunk_id_unique", unique=True),
        IndexModel([("doc_id", ASCENDING), ("ordinal", ASCENDING)], name="doc_id_ordinal"),
        IndexModel([("tenant_id", ASCENDING), ("geohash6", ASCENDING)], name="tenant_geohash6"),
        IndexModel([("tenant_id", ASCENDING), ("geohash5", ASCENDING)], name="tenant_geohash5"),
        IndexModel([("tenant_id", ASCENDING), ("zip", ASCENDING)], name="tenant_zip"),
        IndexModel([("tenant_id", ASCENDING), ("city", ASCENDING)], name="tenant_city"),
    ),
    "ingest_state": (),  # the default _id index carries the per-kind layout
    "dead_letter": (
        IndexModel(
            [("run_id", ASCENDING), ("stage", ASCENDING), ("doc_id", ASCENDING)],
            name="run_stage_doc_unique",
            unique=True,
            partialFilterExpression={"doc_id": {"$type": "string"}},
        ),
        IndexModel([("run_id", ASCENDING)], name="run_id"),
    ),
    "search_log": (IndexModel([("search_id", ASCENDING)], name="search_id_unique", unique=True),),
}

# OperationFailure codes that mean "mongod or mongot is not ready yet". Never 85/86 (index
# conflicts) and never a code that also means a malformed request (2, 9, 40324).
RETRYABLE_STARTUP_CODES: Final[frozenset[int]] = frozenset(
    {
        6,  # HostUnreachable
        7,  # HostNotFound
        89,  # NetworkTimeout
        91,  # ShutdownInProgress
        189,  # PrimarySteppedDown
        10107,  # NotWritablePrimary
        11600,  # InterruptedAtShutdown
        11602,  # InterruptedDueToReplStateChange
        13436,  # NotPrimaryOrSecondary
        # Captured 2026-11-29 on mongodb/mongodb-atlas-local:8.0.38@sha256:7320595f400f
        # (mongot 1.80.0): after `docker compose restart`, `$listSearchIndexes` fails with
        # 125 CommandFailed "PlanExecutor error during aggregation :: caused by :: Error
        # connecting to Search" for about 2-13 s. Only the read-only probe retries on it.
        125,
    }
)

_NETWORK_ERRORS: Final = (ConnectionFailure, ServerSelectionTimeoutError, AutoReconnect)
_NAMESPACE_NOT_FOUND: Final = 26
_INDEX_ALREADY_EXISTS: Final = 68
_BACKOFF_START_S: Final = 0.5
_BACKOFF_MAX_S: Final = 5.0
_MESSAGE_MAX: Final = 300
_PROBE_CHUNKS: Final = 5
_PROBE_LIMIT: Final = 20
_PROBE_CANDIDATES: Final = 200
_PROBE_POLL_S: Final = 0.25

# Listed statuses of a search index that no longer exists (S03-AC-28, S03-Q12). Only these two:
# PENDING, BUILDING, READY, STALE, FAILED and a missing status keep today's behaviour.
_STALE_STATUSES: Final = frozenset({"DOES_NOT_EXIST", "DELETING"})
_GONE_AFTER_DROP: Final = "still listed after drop"
_GONE_STALE: Final = "stale entry still listed"
_CREATE_RACE: Final = "create reported an existing index"


# ---------------------------------------------------------------- exceptions


class DimensionMismatch(Exception):
    """The existing vector index has other dimensions than configured (D14). Never a URI."""

    def __init__(self, index_dims: int | None, configured_dims: int, db_name: str) -> None:
        self.index_dims = index_dims
        self.configured_dims = configured_dims
        self.db_name = db_name
        super().__init__(self.message())

    def message(self) -> str:
        shown = "missing" if self.index_dims is None else str(self.index_dims)
        return (
            f"{VECTOR_INDEX} has numDimensions={shown} but HCS_EMBED_DIMS="
            f"{self.configured_dims} (HCS_DB={self.db_name}). Use a database per provider "
            "or migrate per DESIGN 7.5 (separate database)."
        )


class SearchServiceUnavailable(Exception):
    """mongod or mongot did not answer the read-only probe within the startup budget."""

    def __init__(self, retry_s: float) -> None:
        self.retry_s = retry_s
        super().__init__(self.message())

    def message(self) -> str:
        return (
            f"search service not reachable after {self.retry_s:g}s; "
            "run `docker compose up -d --wait`"
        )


class IndexNotReady(Exception):
    """A search index is not READY and queryable (timeout, FAILED or MISSING)."""

    def __init__(self, index: str, status: str, server_message: str = "") -> None:
        self.index = index
        self.status = status
        self.server_message = server_message
        super().__init__(self.message())

    def message(self) -> str:
        text = f"{self.index} not queryable (last status {self.status})"
        return f"{text}: {self.server_message}" if self.server_message else text


class NotSearchable(Exception):
    """mongot did not return a tenant's documents in time (S03-AC-10)."""

    def __init__(self, index: str, tenant: str, expected: int, observed: int) -> None:
        self.index = index
        self.tenant = tenant
        self.expected = expected
        self.observed = observed
        super().__init__(self.message())

    def message(self) -> str:
        return (
            f"{self.index}: tenant={self.tenant} searchable {self.observed}/{self.expected} "
            "(expected count not reached in time)"
        )


@dataclass(frozen=True)
class SearchableLine:
    """One ``hcs indexes wait`` row: ``(collection, index, tenant, observed, expected)``."""

    collection: str
    index: str
    tenant: str
    observed: int
    expected: int


# ---------------------------------------------------------------- definitions


def load_definitions(directory: Path) -> dict[str, dict[str, Any]]:
    """Read ``<directory>/<index_name>.json`` for both managed search indexes."""
    out: dict[str, dict[str, Any]] = {}
    for _coll, name, _kind in MANAGED_SEARCH_INDEXES:
        raw = json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"{name}.json must hold a JSON object")
        out[name] = raw
    return out


def desired_definition(name: str, base: Mapping[str, Any], *, dims: int) -> dict[str, Any]:
    """A deep copy of ``base`` whose vector ``numDimensions`` is ``dims`` (S03-AC-2)."""
    out = copy.deepcopy(dict(base))
    fields = out.get("fields")
    if isinstance(fields, list):
        for field in fields:
            if isinstance(field, dict) and field.get("type") == "vector":
                field["numDimensions"] = dims
    return out


def _value_subset(desired: object, server: object) -> bool:
    if isinstance(desired, dict):
        return isinstance(server, dict) and all(
            k in server and _value_subset(v, server[k]) for k, v in desired.items()
        )
    if isinstance(desired, list):
        return (
            isinstance(server, list)
            and len(desired) == len(server)
            and all(_value_subset(d, s) for d, s in zip(desired, server, strict=True))
        )
    return desired == server


def _search_field_match(desired: object, server: object) -> bool:
    if not isinstance(desired, dict) or not isinstance(server, dict):
        return False
    for key, value in desired.items():
        if key == "fields" and desired.get("type") == "document":
            if not _search_fields_match(value, server.get("fields")):
                return False
        elif key not in server or not _value_subset(value, server[key]):
            return False
    return True


def _search_fields_match(desired: object, server: object) -> bool:
    if not isinstance(desired, dict) or not isinstance(server, dict):
        return False
    if set(desired) != set(server):
        return False
    return all(_search_field_match(desired[k], server[k]) for k in desired)


def _paths(fields: list[Any]) -> list[str] | None:
    paths: list[str] = []
    for field in fields:
        if not isinstance(field, dict) or not isinstance(field.get("path"), str):
            return None
        paths.append(field["path"])
    return paths


def definitions_match(desired: Mapping[str, Any], latest: object) -> bool:
    """``True`` when the server definition already carries ``desired``.

    Server-added defaults are ignored (key-subset per field), but an extra or a missing field
    counts as a difference (S03-AC-1, S03-AC-4, S03-AC-5).
    """
    if not isinstance(latest, dict):
        return False
    if "mappings" in desired:
        want, have = desired["mappings"], latest.get("mappings")
        if not isinstance(want, dict) or not isinstance(have, dict):
            return False
        if want.get("dynamic", False) != have.get("dynamic", False):
            return False
        return _search_fields_match(want.get("fields", {}), have.get("fields", {}))
    want_fields, have_fields = desired.get("fields"), latest.get("fields")
    if not isinstance(want_fields, list) or not isinstance(have_fields, list):
        return False
    want_paths, have_paths = _paths(want_fields), _paths(have_fields)
    if want_paths is None or have_paths is None:
        return False
    if len(set(have_paths)) != len(have_paths) or set(want_paths) != set(have_paths):
        return False
    server_by_path = {f["path"]: f for f in have_fields}
    return all(_value_subset(f, server_by_path[f["path"]]) for f in want_fields)


def vector_dims(latest: object) -> int | None:
    """``numDimensions`` of the vector field in a ``latestDefinition``; ``None`` if absent."""
    if not isinstance(latest, dict) or not isinstance(latest.get("fields"), list):
        return None
    for field in latest["fields"]:
        if isinstance(field, dict) and field.get("type") == "vector":
            dims = field.get("numDimensions")
            if isinstance(dims, int) and not isinstance(dims, bool):
                return dims
            return None
    return None


# ---------------------------------------------------------------- listing helpers


def _is_stale(doc: Mapping[str, Any]) -> bool:
    """``True`` for a listed entry of an index that is gone or going (S03-AC-28)."""
    return str(doc.get("status") or "") in _STALE_STATUSES


def _status(doc: Mapping[str, Any]) -> str:
    return str(doc.get("status") or "UNKNOWN")


async def _list_index(coll: Collection, name: str) -> Doc | None:
    """The listed search index ``name``; ``None`` when it or the collection is missing."""
    try:
        docs = await (await coll.list_search_indexes(name)).to_list()
    except OperationFailure as exc:
        if exc.code == _NAMESPACE_NOT_FOUND:
            return None
        raise
    for doc in docs:
        if doc.get("name") == name:
            return dict(doc)
    return None


async def read_vector_dims(db: Database) -> int | None:
    """Server ``numDimensions`` of ``contact_chunks_vec``; ``None`` if the index is missing.

    A stale listed entry (status ``DOES_NOT_EXIST`` or ``DELETING``) also counts as missing, so
    the ingest guard refuses with the missing-index hint, never a dimension mismatch
    (S03-AC-28). Read-only: its first (and only) command is the ``$listSearchIndexes`` aggregate.
    """
    doc = await _list_index(db["contact_chunks"], VECTOR_INDEX)
    if doc is None or _is_stale(doc):
        return None
    return vector_dims(doc.get("latestDefinition"))


# ---------------------------------------------------------------- collections


async def ensure_collections(
    db: Database, *, collections: Sequence[str] = MANAGED_COLLECTIONS
) -> None:
    """Create missing managed collections and their named secondary indexes.

    Unmanaged collections and indexes are never touched. Called once, without retry; an
    ``OperationFailure`` (85 ``IndexOptionsConflict``, 86 ``IndexKeySpecsConflict``, ...)
    propagates unchanged and nothing is dropped.

    A plain model (no option but ``name``) whose key pattern equals the key of an existing index,
    under any name, is not sent: that index is left unchanged, and a second run creates nothing
    (S03-AC-26). Every other model goes to ``create_indexes`` as before, so a same-name index
    with other keys or other options still raises 85/86 (S03-AC-9).
    """
    for name in collections:
        if name not in SECONDARY_INDEXES:
            raise ValueError(f"unmanaged collection {name!r}")
    existing = set(await db.list_collection_names())
    for name in collections:
        if name not in existing:
            await ensure_collection(db, name)
    for name in collections:
        models = SECONDARY_INDEXES[name]
        if not models:
            continue
        info = await db[name].index_information()
        present = {_key_pattern(spec.get("key", ())) for spec in info.values()}
        wanted = [m for m in models if not (_is_plain(m) and _model_key(m) in present)]
        if wanted:
            await db[name].create_indexes(wanted)


_PLAIN_INDEX_FIELDS: Final = frozenset({"key", "name"})
KeyPattern = tuple[tuple[str, Any], ...]


def _key_pattern(key: object) -> KeyPattern:
    """Ordered ``(field, direction)`` pairs of an index key (a mapping or a list of pairs)."""
    if isinstance(key, Mapping):
        items: list[Any] = list(key.items())
    elif isinstance(key, list | tuple):
        items = list(key)
    else:
        items = []
    return tuple((str(field), direction) for field, direction in items)


def _model_key(model: IndexModel) -> KeyPattern:
    return _key_pattern(model.document["key"])


def _is_plain(model: IndexModel) -> bool:
    return set(model.document) <= _PLAIN_INDEX_FIELDS


# ---------------------------------------------------------------- startup probe


async def probe_search_service(db: Database) -> None:
    """Read-only probe: list the managed collections, then list their search indexes.

    A missing collection is skipped, never created. Issues no write command.
    """
    names = set(await db.list_collection_names(filter={"name": {"$in": list(MANAGED_COLLECTIONS)}}))
    for coll_name, _index, _kind in MANAGED_SEARCH_INDEXES:
        if coll_name not in names:
            continue
        try:
            await (await db[coll_name].list_search_indexes()).to_list()
        except OperationFailure as exc:
            if exc.code != _NAMESPACE_NOT_FOUND:
                raise


async def wait_for_search_service(
    db: Database,
    *,
    retry_s: float = STARTUP_RETRY_S,
    sleep: Sleep = asyncio.sleep,
    clock: Clock = time.monotonic,
    probe: Callable[[Database], Awaitable[None]] = probe_search_service,
) -> None:
    """Run ``probe`` with exponential backoff (0.5 s, capped at 5 s) for up to ``retry_s``.

    Retries only network errors and ``OperationFailure`` codes in ``RETRYABLE_STARTUP_CODES``.
    Anything else propagates at once, unwrapped. Out of time: ``SearchServiceUnavailable``.
    """
    deadline = clock() + retry_s
    delay = _BACKOFF_START_S
    while True:
        try:
            await probe(db)
            return
        except _NETWORK_ERRORS:
            pass
        except OperationFailure as exc:
            if exc.code not in RETRYABLE_STARTUP_CODES:
                raise
        remaining = deadline - clock()
        if remaining <= 0:
            raise SearchServiceUnavailable(STARTUP_RETRY_S) from None
        await sleep(min(delay, remaining))
        delay = min(delay * 2, _BACKOFF_MAX_S)


# ---------------------------------------------------------------- apply


async def _wait_gone(
    coll: Collection,
    name: str,
    *,
    timeout_s: float,
    poll_s: float,
    sleep: Sleep,
    clock: Clock,
    reason: str,
) -> None:
    """Poll until ``name`` leaves the listing; at the deadline raise with the last status."""
    deadline = clock() + timeout_s
    while True:
        doc = await _list_index(coll, name)
        if doc is None:
            return
        if clock() >= deadline:
            raise IndexNotReady(name, _status(doc), reason)
        await sleep(poll_s)


async def _create(coll: Collection, name: str, kind: SearchKind, desired: dict[str, Any]) -> bool:
    """Create the index; ``False`` when the server reports it already exists (code 68)."""
    try:
        await coll.create_search_index(SearchIndexModel(definition=desired, name=name, type=kind))
    except OperationFailure as exc:
        if exc.code != _INDEX_ALREADY_EXISTS:
            raise
        return False
    return True


async def _apply_one(
    coll: Collection,
    name: str,
    kind: SearchKind,
    desired: dict[str, Any],
    existing: Doc | None,
    *,
    timeout_s: float,
    poll_s: float,
    sleep: Sleep,
    clock: Clock,
) -> ApplyStatus:
    async def wait_gone(reason: str) -> None:
        await _wait_gone(
            coll, name, timeout_s=timeout_s, poll_s=poll_s, sleep=sleep, clock=clock, reason=reason
        )

    if existing is not None and _is_stale(existing):
        # A stale entry is absent (S03-AC-28): never "unchanged", never updated or dropped.
        await wait_gone(_GONE_STALE)
        existing = None
    if existing is None:
        if await _create(coll, name, kind, desired):
            return "created"
        # Lost a create race: re-read and treat the index as existing.
        existing = await _list_index(coll, name)
        if existing is None:
            raise IndexNotReady(name, "MISSING", _CREATE_RACE)
        if _is_stale(existing):
            last_status = _status(existing)
            await wait_gone(_GONE_STALE)
            if await _create(coll, name, kind, desired):
                return "created"
            raise IndexNotReady(name, last_status, _CREATE_RACE)
    if definitions_match(desired, existing.get("latestDefinition")):
        return "unchanged"
    if kind == "search":
        await coll.update_search_index(name, desired)
        return "updated"
    # atlas-local rejects update_search_index on vectorSearch (ADR-008 decision update).
    await coll.drop_search_index(name)
    await wait_gone(_GONE_AFTER_DROP)
    await coll.create_search_index(SearchIndexModel(definition=desired, name=name, type=kind))
    return "updated"


async def apply_indexes(
    db: Database,
    definitions: Mapping[str, Mapping[str, Any]],
    *,
    dims: int,
    db_name: str,
    timeout_s: float = APPLY_WAIT_S,
    poll_s: float = 0.25,
    sleep: Sleep = asyncio.sleep,
    clock: Clock = time.monotonic,
) -> list[tuple[str, str, ApplyStatus]]:
    """Create, keep or update both managed search indexes; ``contacts_search`` first.

    Raises ``DimensionMismatch`` before any search-index write when the existing vector index
    has other dimensions (S03-AC-6). Never drops ``contacts_search`` or unmanaged indexes. A
    stale listed entry (``DOES_NOT_EXIST`` / ``DELETING``) is never dimension-checked; it is
    waited out (``timeout_s``) and then created (S03-AC-28).
    """
    desired = {
        name: desired_definition(name, definitions[name], dims=dims)
        for _c, name, _k in MANAGED_SEARCH_INDEXES
    }
    existing = {
        name: await _list_index(db[coll], name) for coll, name, _k in MANAGED_SEARCH_INDEXES
    }
    vec = existing[VECTOR_INDEX]
    if vec is not None and not _is_stale(vec):
        index_dims = vector_dims(vec.get("latestDefinition"))
        if index_dims != dims:
            raise DimensionMismatch(index_dims, dims, db_name)
    results: list[tuple[str, str, ApplyStatus]] = []
    for coll_name, name, kind in MANAGED_SEARCH_INDEXES:
        status = await _apply_one(
            db[coll_name],
            name,
            kind,
            desired[name],
            existing[name],
            timeout_s=timeout_s,
            poll_s=poll_s,
            sleep=sleep,
            clock=clock,
        )
        results.append((coll_name, name, status))
    return results


# ---------------------------------------------------------------- waits


def _short(text: object) -> str:
    return str(text or "")[:_MESSAGE_MAX]


async def wait_ready(
    coll: Collection,
    name: str,
    *,
    desired: Mapping[str, Any] | None = None,
    timeout_s: float = APPLY_WAIT_S,
    poll_s: float = 1.0,
    sleep: Sleep = asyncio.sleep,
    clock: Clock = time.monotonic,
) -> float:
    """Poll until ``name`` is ``READY`` and queryable; return the elapsed seconds.

    With ``desired``, the listed ``latestDefinition`` must also match it (S03-AC-7). FAILED
    raises at once; a timeout raises with the last status, ``MISSING`` when the index or the
    collection does not exist (S03-AC-8). Never creates anything.
    """
    start = clock()
    deadline = start + timeout_s
    status, message = "MISSING", ""
    while True:
        doc = await _list_index(coll, name)
        if doc is None:
            status, message = "MISSING", ""
        else:
            status = str(doc.get("status") or "UNKNOWN")
            message = _short(doc.get("message"))
            if status == "FAILED":
                raise IndexNotReady(name, "FAILED", message)
            ready = status == "READY" and doc.get("queryable") is True
            if ready and (
                desired is None or definitions_match(desired, doc.get("latestDefinition"))
            ):
                return clock() - start
        now = clock()
        if now >= deadline:
            raise IndexNotReady(name, status, message)
        await sleep(min(poll_s, deadline - now))


async def _content_probe(coll: Collection, *, tenant: str, expected: int, timeout_s: float) -> None:
    """Above the candidate ceiling: the newest chunks must be returned by their own vector."""
    cursor = (
        coll.find({"tenant_id": tenant}, projection={"_id": 0, "chunk_id": 1, "embedding": 1})
        .sort("_id", -1)
        .limit(_PROBE_CHUNKS)
    )
    probes = [d async for d in cursor if isinstance(d.get("embedding"), list)]
    deadline = time.monotonic() + timeout_s
    while True:
        found = 0
        for probe in probes:
            pipeline: list[Doc] = [
                {
                    "$vectorSearch": {
                        "index": VECTOR_INDEX,
                        "path": "embedding",
                        "queryVector": probe["embedding"],
                        "numCandidates": _PROBE_CANDIDATES,
                        "limit": _PROBE_LIMIT,
                        "filter": {"tenant_id": {"$eq": tenant}},
                    }
                },
                {"$project": {"_id": 0, "chunk_id": 1}},
            ]
            hits = await (await coll.aggregate(pipeline)).to_list()
            if any(h.get("chunk_id") == probe.get("chunk_id") for h in hits):
                found += 1
        if found == len(probes):
            return
        if time.monotonic() >= deadline:
            raise NotSearchable(VECTOR_INDEX, tenant, expected, found)
        await asyncio.sleep(_PROBE_POLL_S)


async def wait_searchable(
    db: Database,
    *,
    dims: int,
    timeout_s: float = SEARCHABLE_WAIT_S,
    candidate_ceiling: int = VECTOR_CANDIDATE_CEILING,
) -> list[SearchableLine]:
    """Wait until both indexes return each tenant's documents; one line per index and tenant.

    Tenants are the sorted union over ``contacts`` and ``contact_chunks``. The probe uses the
    server's ``numDimensions`` (``dims`` only when the vector index is missing).
    """
    tenants: set[str] = set()
    for coll_name, _index, _kind in MANAGED_SEARCH_INDEXES:
        for value in await db[coll_name].distinct("tenant_id"):
            if isinstance(value, str):
                tenants.add(value)
    server_dims = await read_vector_dims(db)
    probe_dims = server_dims if server_dims is not None else dims
    lines: list[SearchableLine] = []
    for coll_name, index, kind in MANAGED_SEARCH_INDEXES:
        coll = db[coll_name]
        for tenant in sorted(tenants):
            expected = await coll.count_documents({"tenant_id": tenant})
            if kind == "vectorSearch" and expected > candidate_ceiling:
                await _content_probe(coll, tenant=tenant, expected=expected, timeout_s=timeout_s)
            else:
                try:
                    await wait_until_searchable(
                        coll,
                        kind=kind,
                        index=index,
                        tenant_id=tenant,
                        expected=expected,
                        dims=probe_dims if kind == "vectorSearch" else None,
                        timeout_s=timeout_s,
                    )
                except SearchNotVisible as exc:
                    raise NotSearchable(index, tenant, exc.expected, exc.observed) from None
            lines.append(SearchableLine(coll_name, index, tenant, expected, expected))
    return lines
