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
- A ``READY`` and ``queryable`` listing is trusted only after the read-only explain liveness
  probe (``probe_index_live``: mongot ``lucene`` metadata) confirms it, at most one probe per
  listing read and no settle window (S03-AC-31). An unconfirmed (ghost) entry takes the stale
  path: never ``unchanged``, never updated, never dimension-checked (S03-AC-29).
- A stale entry that keeps the same id for ``STUCK_ENTRY_S`` is dropped by name, only when a
  re-read just before the drop still shows that id with a stale status; code 27 counts as gone
  (S03-AC-32). The whole stale, ghost and stuck path of one index is bounded by
  ``APPLY_WAIT_S`` from its first stale or ghost observation, and the error names the index,
  its last status and whether a guarded drop was issued (S03-AC-33).
- ``ensure_collections`` adds the four ``contact_chunks`` place indexes (``tenant_geohash6``,
  ``tenant_geohash5``, ``tenant_zip``, ``tenant_city``) that serve the degraded place chunk
  query; a plain index whose key pattern already exists under any name is left alone
  (S03-AC-26, S03-AC-27, ADR-015).
- ``probe_search_service`` is read-only; ``wait_for_search_service`` retries it only on network
  errors and ``RETRYABLE_STARTUP_CODES``. Index conflicts are real errors and never retried.
- ``wait_ready`` waits until an index is ``READY`` and queryable (with the desired definition)
  and the liveness probe confirms it; an unconfirmed ``READY`` times out as "not served by the
  search engine" (S03-AC-30). ``wait_searchable`` waits until mongot returns every tenant's
  documents.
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
# A stale entry listed under the same id for this long is stuck (S03-AC-32, S03-Q13).
STUCK_ENTRY_S: Final = 10.0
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
_STILL_LISTED: Final = "stale search-index entry still listed"
_CREATE_RACE: Final = "create reported an existing index"
_INDEX_NOT_FOUND: Final = 27
_NOT_SERVED: Final = "listed READY but not served by the search engine"
_DROP_ISSUED: Final = "guarded drop issued"
_NO_DROP: Final = "no guarded drop issued"
_MANAGED_NAMES: Final = frozenset(name for _c, name, _k in MANAGED_SEARCH_INDEXES)
EntryState = Literal["absent", "stale", "ghost", "live"]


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


# ---------------------------------------------------------------- liveness probe


def _has_lucene_metadata(reply: object) -> bool:
    """``True`` only when some explain stage carries ``explain.metadata.lucene``. Never raises."""
    if not isinstance(reply, Mapping):
        return False
    stages = reply.get("stages")
    if not isinstance(stages, list):
        return False
    for stage in stages:
        if not isinstance(stage, Mapping) or len(stage) != 1:
            continue
        body = next(iter(stage.values()))
        if not isinstance(body, Mapping):
            continue
        explain = body.get("explain")
        if not isinstance(explain, Mapping):
            continue
        metadata = explain.get("metadata")
        if isinstance(metadata, Mapping) and "lucene" in metadata:
            return True
    return False


async def probe_index_live(
    coll: Collection, name: str, kind: SearchKind, listed: Mapping[str, Any]
) -> bool:
    """Read-only liveness probe: does mongot actually serve ``name`` (S03-AC-31)?

    Sends one ``explain`` (``queryPlanner``) of a one-document ``$search`` / ``$vectorSearch``
    aggregate; it returns no documents and writes nothing. Confirmed only when the reply carries
    mongot ``lucene`` metadata. The vector probe uses the **listed** ``numDimensions`` (never the
    configured dims), so a live index with other dims is confirmed and then refused by D14.
    ``OperationFailure`` means not confirmed; network errors propagate. The explain output is
    never logged or copied anywhere.
    """
    pipeline: list[Doc]
    if kind == "search":
        pipeline = [
            {"$search": {"index": name, "exists": {"path": "tenant_id"}}},
            {"$limit": 1},
        ]
    else:
        dims = vector_dims(listed.get("latestDefinition"))
        if dims is None or dims < 1:
            return False
        pipeline = [
            {
                "$vectorSearch": {
                    "index": name,
                    "path": "embedding",
                    "queryVector": [1.0] + [0.0] * (dims - 1),  # never a zero vector (cosine)
                    "numCandidates": 1,
                    "limit": 1,
                }
            }
        ]
    try:
        reply = await coll.database.command(
            "explain",
            {"aggregate": coll.name, "pipeline": pipeline, "cursor": {}},
            verbosity="queryPlanner",
        )
    except OperationFailure:
        return False
    return _has_lucene_metadata(reply)


def _probe_kind(name: str, listed: Mapping[str, Any]) -> SearchKind | None:
    """The listed ``type``, else the managed kind of ``name``, else ``None``."""
    listed_type = listed.get("type")
    if listed_type == "search":
        return "search"
    if listed_type == "vectorSearch":
        return "vectorSearch"
    for _coll, managed, kind in MANAGED_SEARCH_INDEXES:
        if managed == name:
            return kind
    return None


async def _classify(coll: Collection, name: str, kind: SearchKind, doc: Doc | None) -> EntryState:
    """Classify one listing read; probes only a ``READY`` and queryable entry, exactly once."""
    if doc is None:
        return "absent"
    if _is_stale(doc):
        return "stale"
    if doc.get("status") == "READY" and doc.get("queryable") is True:
        probe_kind = _probe_kind(name, doc) or kind
        return "live" if await probe_index_live(coll, name, probe_kind, doc) else "ghost"
    # PENDING, BUILDING, STALE, FAILED or a missing status keep today's behaviour (S03-Q12).
    return "live"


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


async def _guarded_drop(coll: Collection, name: str, tracked_id: str) -> bool:
    """Drop a stuck stale entry by name, only if a re-read still shows it (S03-AC-32).

    The re-read runs immediately before the drop and must show the same ``tracked_id`` with a
    stale status (``DOES_NOT_EXIST`` / ``DELETING``); any other id or status (``PENDING``,
    ``BUILDING``, ``READY``, ``STALE``, ``FAILED``) means no drop. It never probes. Code 27
    (index not found) counts as already gone. Returns whether the drop was issued.
    """
    if name not in _MANAGED_NAMES:
        raise ValueError(f"unmanaged search index {name!r}")
    again = await _list_index(coll, name)
    if again is None or again.get("id") != tracked_id or not _is_stale(again):
        return False
    try:
        await coll.drop_search_index(name)
    except OperationFailure as exc:
        if exc.code != _INDEX_NOT_FOUND:
            raise
    return True


async def _apply_one(
    coll: Collection,
    name: str,
    kind: SearchKind,
    desired: dict[str, Any],
    doc: Doc | None,
    state: EntryState,
    observed_at: float,
    *,
    dims: int,
    db_name: str,
    timeout_s: float,
    poll_s: float,
    stuck_s: float,
    sleep: Sleep,
    clock: Clock,
) -> ApplyStatus:
    """One bounded resolution loop over ``absent`` / ``live`` / ``stale`` / ``ghost`` reads.

    A create is sent only right after a read that shows the name absent. A stale or ghost entry
    is never ``unchanged``, never updated, never dropped by the S03-Q10 path and never
    dimension-checked; the loop is bounded by ``timeout_s`` from its first stale or ghost
    observation (S03-AC-28, S03-AC-29, S03-AC-32, S03-AC-33).
    """
    deadline: float | None = None
    tracked_id: str | None = None
    tracked_since = 0.0
    dropped_ids: set[str] = set()
    creates = 0
    last_status: str | None = _status(doc) if doc is not None else None

    async def reread() -> tuple[Doc | None, EntryState, float]:
        fresh = await _list_index(coll, name)
        return fresh, await _classify(coll, name, kind, fresh), clock()

    while True:
        if doc is None or state == "absent":
            creates += 1
            if await _create(coll, name, kind, desired):
                return "created"
            if creates >= 2:
                raise IndexNotReady(name, last_status or "MISSING", _CREATE_RACE)
            # Lost a create race: re-read and resolve the entry that is now listed.
            doc, state, observed_at = await reread()
            if doc is None:
                raise IndexNotReady(name, "MISSING", _CREATE_RACE)
            continue
        last_status = _status(doc)
        if state == "live":
            latest = doc.get("latestDefinition")
            if kind == "vectorSearch":
                index_dims = vector_dims(latest)
                if index_dims != dims:
                    # Never drop-recreate on a dims change (D14), even after a re-read.
                    raise DimensionMismatch(index_dims, dims, db_name)
            if definitions_match(desired, latest):
                return "unchanged"
            if kind == "search":
                await coll.update_search_index(name, desired)
                return "updated"
            # atlas-local rejects update_search_index on vectorSearch (ADR-008 decision update).
            await coll.drop_search_index(name)
            await _wait_gone(
                coll,
                name,
                timeout_s=timeout_s,
                poll_s=poll_s,
                sleep=sleep,
                clock=clock,
                reason=_GONE_AFTER_DROP,
            )
            await coll.create_search_index(
                SearchIndexModel(definition=desired, name=name, type=kind)
            )
            return "updated"
        # stale or ghost: wait it out, drop it once if it is stuck under the same id.
        if deadline is None:
            deadline = observed_at + timeout_s
        if state == "stale":
            entry_id = doc.get("id")
            if not isinstance(entry_id, str):
                tracked_id = None  # a missing id never starts the stuck clock
            elif entry_id != tracked_id:
                tracked_id, tracked_since = entry_id, observed_at
            if (
                tracked_id is not None
                and tracked_id not in dropped_ids
                and clock() - tracked_since >= stuck_s
                and await _guarded_drop(coll, name, tracked_id)
            ):
                dropped_ids.add(tracked_id)
        else:
            tracked_id = None  # a ghost phase never counts as stuck
        now = clock()
        if now >= deadline:
            reason = _NOT_SERVED if state == "ghost" else _STILL_LISTED
            drop_note = _DROP_ISSUED if dropped_ids else _NO_DROP
            raise IndexNotReady(
                name, last_status or "MISSING", f"{reason} after {timeout_s:g}s; {drop_note}"
            )
        await sleep(min(poll_s, deadline - now))
        doc, state, observed_at = await reread()


async def apply_indexes(
    db: Database,
    definitions: Mapping[str, Mapping[str, Any]],
    *,
    dims: int,
    db_name: str,
    timeout_s: float = APPLY_WAIT_S,
    poll_s: float = 0.25,
    stuck_s: float = STUCK_ENTRY_S,
    sleep: Sleep = asyncio.sleep,
    clock: Clock = time.monotonic,
) -> list[tuple[str, str, ApplyStatus]]:
    """Create, keep or update both managed search indexes; ``contacts_search`` first.

    Raises ``DimensionMismatch`` before any search-index write when the existing, probe-confirmed
    vector index has other dimensions (S03-AC-6). Never drops ``contacts_search`` or unmanaged
    indexes, except the guarded drop of a stuck stale entry of a managed name (S03-AC-32). A
    ``READY`` and queryable listing counts only after ``probe_index_live`` confirms it; an
    unconfirmed (ghost) or stale (``DOES_NOT_EXIST`` / ``DELETING``) entry is never
    dimension-checked, never ``unchanged`` and never updated: it is waited out and then created,
    within ``timeout_s`` from its first observation (S03-AC-28, S03-AC-29, S03-AC-33).
    ``stuck_s`` is the stuck-entry threshold (a test hook, not a setting).
    """
    desired = {
        name: desired_definition(name, definitions[name], dims=dims)
        for _c, name, _k in MANAGED_SEARCH_INDEXES
    }
    listed: dict[str, tuple[Doc | None, float]] = {}
    for coll_name, name, _kind in MANAGED_SEARCH_INDEXES:
        doc = await _list_index(db[coll_name], name)
        listed[name] = (doc, clock())
    states: dict[str, EntryState] = {}
    for coll_name, name, kind in MANAGED_SEARCH_INDEXES:
        states[name] = await _classify(db[coll_name], name, kind, listed[name][0])
    vec = listed[VECTOR_INDEX][0]
    if vec is not None and states[VECTOR_INDEX] == "live":
        index_dims = vector_dims(vec.get("latestDefinition"))
        if index_dims != dims:
            raise DimensionMismatch(index_dims, dims, db_name)
    results: list[tuple[str, str, ApplyStatus]] = []
    for coll_name, name, kind in MANAGED_SEARCH_INDEXES:
        doc, observed_at = listed[name]
        status = await _apply_one(
            db[coll_name],
            name,
            kind,
            desired[name],
            doc,
            states[name],
            observed_at,
            dims=dims,
            db_name=db_name,
            timeout_s=timeout_s,
            poll_s=poll_s,
            stuck_s=stuck_s,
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
    """Poll until ``name`` is ``READY``, queryable and served; return the elapsed seconds.

    With ``desired``, the listed ``latestDefinition`` must also match it (S03-AC-7). A matching
    ``READY`` read runs exactly one ``probe_index_live``; only a confirmed probe returns, and an
    entry that never confirms times out as "listed READY but not served by the search engine"
    (S03-AC-30). FAILED raises at once; a timeout raises with the last status, ``MISSING`` when
    the index or the collection does not exist (S03-AC-8). Never creates or drops anything.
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
                kind = _probe_kind(name, doc)
                if kind is not None and await probe_index_live(coll, name, kind, doc):
                    return clock() - start
                message = _NOT_SERVED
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
