"""SPEC-03 pure-logic tests (PLAN-SPEC-03 Open question 2, default location).

Marked ``integration`` because they live under ``tests/integration`` (TEST-01 layout), but they
use no Atlas fixture and open no socket: a fake clock and sleep, scripted probes and listers,
and a stub collection. They run without Docker.
"""

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pymongo.errors import (
    AutoReconnect,
    ConnectionFailure,
    DuplicateKeyError,
    NetworkTimeout,
    OperationFailure,
    ServerSelectionTimeoutError,
    WriteError,
)

from contact_search.adapters.mongo import indexes
from contact_search.adapters.mongo.indexes import (
    RETRYABLE_STARTUP_CODES,
    STUCK_ENTRY_S,
    DimensionMismatch,
    IndexNotReady,
    SearchServiceUnavailable,
    apply_indexes,
    definitions_match,
    desired_definition,
    load_definitions,
    probe_index_live,
    read_vector_dims,
    vector_dims,
    wait_for_search_service,
    wait_ready,
)
from contact_search.adapters.mongo.ingest_store import MongoIngestStore, store_errors
from contact_search.adapters.mongo.seed import parse_contacts
from contact_search.domain import geohash
from contact_search.domain.models import StoreError, StoreUnavailable

pytestmark = pytest.mark.integration

INDEX_DIR = Path(__file__).resolve().parents[2] / "indexes"
SECRET_HOST = "10.9.8.7:27999"


class FakeClock:
    """``clock()`` returns virtual seconds; ``sleep`` advances them and records each call."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class _Cursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    async def to_list(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._docs)


def _explain(lucene: bool) -> dict[str, Any]:
    """The spike's explain reply shape; ``lucene`` only when mongot serves the index."""
    body: dict[str, Any] = {"metadata": {}}
    if lucene:
        body = {
            "query": {"type": "FieldExistsQuery", "args": {"field": "tenant_id"}},
            "metadata": {"lucene": {"totalSegments": 1, "totalDocs": 0}},
        }
    return {"stages": [{"$_internalSearchMongotRemote": {"explain": body}}]}


class _ScriptedDatabase:
    """``coll.database``: ``command`` serves the owning collection's ``explains`` script."""

    def __init__(self, owner: "ScriptedCollection") -> None:
        self._owner = owner

    async def command(self, name: str, value: Any = 1, **kw: Any) -> Any:
        owner = self._owner
        owner.probe_calls.append({"name": name, "value": copy.deepcopy(value), **kw})
        item = owner.explains.pop(0) if len(owner.explains) > 1 else owner.explains[0]
        if isinstance(item, BaseException):
            raise item
        return copy.deepcopy(item)


class ScriptedCollection:
    """Stub search-index API: ``listings`` are returned in order, the last one repeats.

    ``explains`` scripts the liveness probe the same way (an exception instance is raised);
    probe commands go to ``probe_calls``, never to ``calls``.
    """

    def __init__(
        self,
        name: str,
        listings: list[list[dict[str, Any]]],
        explains: list[object] | None = None,
    ) -> None:
        self.name = name
        self.listings = listings
        self.explains: list[object] = explains if explains is not None else [_explain(True)]
        self.calls: list[tuple[str, Any]] = []
        self.probe_calls: list[dict[str, Any]] = []

    @property
    def database(self) -> _ScriptedDatabase:
        return _ScriptedDatabase(self)

    async def list_search_indexes(self, name: str | None = None) -> _Cursor:
        self.calls.append(("list", name))
        docs = self._next_listing()
        return _Cursor(docs)

    def _next_listing(self) -> list[dict[str, Any]]:
        return self.listings.pop(0) if len(self.listings) > 1 else self.listings[0]

    async def create_search_index(self, model: Any) -> str:
        self.calls.append(("create", model.document["name"]))
        return str(model.document["name"])

    async def update_search_index(self, name: str, definition: dict[str, Any]) -> None:
        self.calls.append(("update", name))

    async def drop_search_index(self, name: str) -> None:
        self.calls.append(("drop", name))


class ScriptedDb(dict[str, ScriptedCollection]):
    pass


def _base() -> dict[str, dict[str, Any]]:
    return load_definitions(INDEX_DIR)


class ClockedCollection(ScriptedCollection):
    """Listing driven by the shared ``FakeClock``: ``schedule(now, dropped) -> docs``.

    ``drop_search_index`` records the call, sets ``dropped`` (and ``dropped_at``) and raises
    ``drop_error`` when one is scripted.
    """

    def __init__(
        self,
        name: str,
        clock: FakeClock,
        schedule: Callable[[float, bool], list[dict[str, Any]]],
        *,
        explains: list[object] | None = None,
        drop_error: Exception | None = None,
    ) -> None:
        super().__init__(name, [[]], explains)
        self.clock = clock
        self.schedule = schedule
        self.dropped = False
        self.dropped_at: list[float] = []
        self.drop_error = drop_error

    def _next_listing(self) -> list[dict[str, Any]]:
        return self.schedule(self.clock.now, self.dropped)

    async def drop_search_index(self, name: str) -> None:
        self.calls.append(("drop", name))
        self.dropped = True
        self.dropped_at.append(self.clock.now)
        if self.drop_error is not None:
            raise self.drop_error


def _listed(
    name: str, definition: dict[str, Any], status: str = "READY", *, id: str = "abc"
) -> dict[str, Any]:
    return {
        "id": id,
        "name": name,
        "status": status,
        "queryable": status == "READY",
        "latestDefinition": copy.deepcopy(definition),
    }


def _server_search_definition(desired: dict[str, Any]) -> dict[str, Any]:
    """What the server echoes: the desired body plus analyzer defaults it adds."""
    server = copy.deepcopy(desired)
    server["analyzer"] = "lucene.standard"
    server["searchAnalyzer"] = "lucene.standard"
    for spec in server["mappings"]["fields"].values():
        if spec["type"] == "string":
            spec.update({"indexOptions": "offsets", "store": True, "norms": "include"})
    return server


def _server_vector_definition(desired: dict[str, Any]) -> dict[str, Any]:
    server = copy.deepcopy(desired)
    server["fields"] = list(reversed(server["fields"]))
    for spec in server["fields"]:
        if spec["type"] == "vector":
            spec["quantization"] = "none"
    return server


# ---------------------------------------------------------------- S03-AC-2


@pytest.mark.parametrize("dims", [512, 256])
def test_s03_ac2_desired_definition_sets_dims(dims: int) -> None:
    base = _base()
    before = json.dumps(base, sort_keys=True)
    desired = desired_definition("contact_chunks_vec", base["contact_chunks_vec"], dims=dims)
    vector = [f for f in desired["fields"] if f["type"] == "vector"]
    assert vector == [
        {"type": "vector", "path": "embedding", "numDimensions": dims, "similarity": "cosine"}
    ]
    filters = [f["path"] for f in desired["fields"] if f["type"] == "filter"]
    assert len(filters) == 11
    assert set(filters) == {
        "tenant_id",
        "agent_ids",
        "zip",
        "city",
        "neighbourhood",
        "geohash5",
        "geohash6",
        "property_type",
        "features",
        "intent",
        "event_date",
    }
    assert json.dumps(base, sort_keys=True) == before  # a deep copy; the base is untouched
    assert vector_dims(desired) == dims
    search = desired_definition("contacts_search", base["contacts_search"], dims=dims)
    assert search == base["contacts_search"]


# ---------------------------------------------------------------- S03-AC-4


def test_s03_ac4_definitions_match_ignores_server_defaults() -> None:
    base = _base()
    search = desired_definition("contacts_search", base["contacts_search"], dims=512)
    vec = desired_definition("contact_chunks_vec", base["contact_chunks_vec"], dims=512)
    assert definitions_match(search, _server_search_definition(search))
    assert definitions_match(vec, _server_vector_definition(vec))
    assert definitions_match(search, copy.deepcopy(search))
    assert not definitions_match(search, None)
    assert not definitions_match(vec, {})


# ---------------------------------------------------------------- S03-AC-5


def test_s03_ac5_definitions_match_detects_extra_and_missing_field() -> None:
    base = _base()
    search = desired_definition("contacts_search", base["contacts_search"], dims=512)
    vec = desired_definition("contact_chunks_vec", base["contact_chunks_vec"], dims=512)

    extra_server = _server_search_definition(search)
    extra_server["mappings"]["fields"]["beds"] = {"type": "token"}
    assert not definitions_match(search, extra_server)  # extra server field

    missing_server = _server_search_definition(search)
    del missing_server["mappings"]["fields"]["zip"]
    assert not definitions_match(search, missing_server)  # missing server field

    nested = _server_search_definition(search)
    nested["mappings"]["fields"]["address"]["fields"]["street"] = {"type": "string"}
    assert not definitions_match(search, nested)  # extra field inside a document

    changed = _server_search_definition(search)
    changed["mappings"]["fields"]["city"]["normalizer"] = "lowercase"
    assert definitions_match(search, changed)  # server-only key: still a subset
    del changed["mappings"]["fields"]["email"]["normalizer"]
    assert not definitions_match(search, changed)  # a desired key the server lacks

    dynamic = _server_search_definition(search)
    dynamic["mappings"]["dynamic"] = True
    assert not definitions_match(search, dynamic)

    vec_with_beds = copy.deepcopy(vec)
    vec_with_beds["fields"].append({"type": "filter", "path": "beds"})
    assert not definitions_match(vec_with_beds, _server_vector_definition(vec))
    assert not definitions_match(vec, _server_vector_definition(vec_with_beds))

    other_dims = desired_definition("contact_chunks_vec", base["contact_chunks_vec"], dims=256)
    assert not definitions_match(other_dims, _server_vector_definition(vec))


async def test_s03_ac5_vector_change_drops_then_creates_after_gone() -> None:
    base = _base()
    search = desired_definition("contacts_search", base["contacts_search"], dims=512)
    old_vec = desired_definition("contact_chunks_vec", base["contact_chunks_vec"], dims=512)
    new_base = copy.deepcopy(base)
    new_base["contact_chunks_vec"]["fields"].append({"type": "filter", "path": "beds"})
    old_listing = [_listed("contact_chunks_vec", _server_vector_definition(old_vec))]
    contacts = ScriptedCollection(
        "contacts", [[_listed("contacts_search", _server_search_definition(search))]]
    )
    # Listed for the initial read, then twice after the drop, then gone.
    chunks = ScriptedCollection("contact_chunks", [old_listing, old_listing, old_listing, []])
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    clock = FakeClock()

    result = await apply_indexes(
        db,
        new_base,
        dims=512,
        db_name="hcs_test_offline",
        sleep=clock.sleep,
        clock=clock,
    )

    assert result == [
        ("contacts", "contacts_search", "unchanged"),
        ("contact_chunks", "contact_chunks_vec", "updated"),
    ]
    assert chunks.calls == [
        ("list", "contact_chunks_vec"),
        ("drop", "contact_chunks_vec"),
        ("list", "contact_chunks_vec"),
        ("list", "contact_chunks_vec"),
        ("list", "contact_chunks_vec"),
        ("create", "contact_chunks_vec"),
    ]
    assert all(call[0] != "update" for call in chunks.calls + contacts.calls)
    assert contacts.calls == [("list", "contacts_search")]


async def test_s03_ac5_search_change_updates_in_place_offline() -> None:
    base = _base()
    vec = desired_definition("contact_chunks_vec", base["contact_chunks_vec"], dims=512)
    search = desired_definition("contacts_search", base["contacts_search"], dims=512)
    changed = copy.deepcopy(base)
    changed["contacts_search"]["mappings"]["fields"]["beds"] = {"type": "token"}
    contacts = ScriptedCollection(
        "contacts", [[_listed("contacts_search", _server_search_definition(search))]]
    )
    chunks = ScriptedCollection(
        "contact_chunks", [[_listed("contact_chunks_vec", _server_vector_definition(vec))]]
    )
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    result = await apply_indexes(db, changed, dims=512, db_name="x")
    assert result[0] == ("contacts", "contacts_search", "updated")
    assert contacts.calls == [("list", "contacts_search"), ("update", "contacts_search")]
    assert chunks.calls == [("list", "contact_chunks_vec")]


# ---------------------------------------------------------------- S03-AC-6 (offline extra)


async def test_s03_ac6_dimension_mismatch_before_any_search_index_write() -> None:
    base = _base()
    vec512 = desired_definition("contact_chunks_vec", base["contact_chunks_vec"], dims=512)
    contacts = ScriptedCollection("contacts", [[]])  # contacts_search missing: would be created
    chunks = ScriptedCollection(
        "contact_chunks", [[_listed("contact_chunks_vec", _server_vector_definition(vec512))]]
    )
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    with pytest.raises(DimensionMismatch) as info:
        await apply_indexes(db, base, dims=256, db_name="hcs_test_dims")
    text = info.value.message()
    assert "512" in text
    assert "256" in text
    assert "HCS_DB=hcs_test_dims" in text
    assert "DESIGN 7.5" in text
    assert "mongodb://" not in text
    writes = [c for c in contacts.calls + chunks.calls if c[0] != "list"]
    assert writes == []


async def test_s03_ac3_create_race_reports_unchanged() -> None:
    base = _base()
    search = desired_definition("contacts_search", base["contacts_search"], dims=512)
    vec = desired_definition("contact_chunks_vec", base["contact_chunks_vec"], dims=512)

    class RacingCollection(ScriptedCollection):
        async def create_search_index(self, model: Any) -> str:
            self.calls.append(("create", model.document["name"]))
            raise OperationFailure("Index already exists", code=68)

    contacts = RacingCollection(
        "contacts", [[], [_listed("contacts_search", _server_search_definition(search))]]
    )
    chunks = RacingCollection(
        "contact_chunks", [[], [_listed("contact_chunks_vec", _server_vector_definition(vec))]]
    )
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    result = await apply_indexes(db, base, dims=512, db_name="x")
    assert [r[2] for r in result] == ["unchanged", "unchanged"]


# ---------------------------------------------------------------- S03-AC-9


def _failure(code: int) -> OperationFailure:
    return OperationFailure(f"failure on {SECRET_HOST}", code=code)


def _scripted_probe(errors: list[Exception]) -> tuple[Callable[[Any], Any], list[int]]:
    calls: list[int] = []

    async def probe(db: Any) -> None:
        calls.append(1)
        if errors:
            raise errors.pop(0)

    return probe, calls


@pytest.mark.parametrize("code", sorted(RETRYABLE_STARTUP_CODES))
async def test_s03_ac9_retry_backoff_on_operation_failure(code: int) -> None:
    clock = FakeClock()
    probe, calls = _scripted_probe([_failure(code) for _ in range(3)])
    await wait_for_search_service(
        object(),
        retry_s=30,
        sleep=clock.sleep,
        clock=clock,
        probe=probe,
    )
    assert len(calls) == 4
    assert clock.sleeps == [0.5, 1.0, 2.0]


@pytest.mark.parametrize(
    "error",
    [
        ServerSelectionTimeoutError("no server"),
        AutoReconnect("reconnect"),
        NetworkTimeout("timeout"),
        ConnectionFailure("refused"),
    ],
)
async def test_s03_ac9_retry_on_network_errors_then_unavailable(error: Exception) -> None:
    clock = FakeClock()
    probe, calls = _scripted_probe([error] * 1000)
    with pytest.raises(SearchServiceUnavailable) as info:
        await wait_for_search_service(
            object(),
            retry_s=30,
            sleep=clock.sleep,
            clock=clock,
            probe=probe,
        )
    assert clock.now == pytest.approx(30.0)
    assert clock.sleeps[:5] == [0.5, 1.0, 2.0, 4.0, 5.0]
    assert max(clock.sleeps) == 5.0
    assert len(calls) > 5
    assert "docker compose up -d --wait" in info.value.message()
    assert SECRET_HOST not in str(info.value)


@pytest.mark.parametrize("code", [85, 86])
async def test_s03_ac9_index_conflict_not_retried(code: int) -> None:
    assert {85, 86}.isdisjoint(RETRYABLE_STARTUP_CODES)
    assert {2, 9, 40324}.isdisjoint(RETRYABLE_STARTUP_CODES)
    clock = FakeClock()
    probe, calls = _scripted_probe([_failure(code)])
    with pytest.raises(OperationFailure) as info:
        await wait_for_search_service(
            object(),
            retry_s=30,
            sleep=clock.sleep,
            clock=clock,
            probe=probe,
        )
    assert info.value.code == code
    assert not isinstance(info.value, SearchServiceUnavailable)
    assert len(calls) == 1
    assert clock.sleeps == []


# ---------------------------------------------------------------- S03-AC-7 / S03-AC-8


async def test_s03_ac8_failed_raises_immediately_with_server_message() -> None:
    clock = FakeClock()
    coll = ScriptedCollection(
        "contacts",
        [
            [{"name": "contacts_search", "status": "BUILDING", "queryable": False}],
            [
                {
                    "name": "contacts_search",
                    "status": "FAILED",
                    "queryable": False,
                    "message": "bad mapping",
                }
            ],
        ],
    )
    with pytest.raises(IndexNotReady) as info:
        await wait_ready(
            coll,
            "contacts_search",
            sleep=clock.sleep,
            clock=clock,
        )
    assert info.value.index == "contacts_search"
    assert info.value.status == "FAILED"
    assert info.value.server_message == "bad mapping"
    assert "bad mapping" in info.value.message()
    assert clock.sleeps == [1.0]  # one poll after BUILDING, none after FAILED


async def test_s03_ac8_stuck_pending_times_out_at_120s() -> None:
    clock = FakeClock()
    coll = ScriptedCollection(
        "contacts", [[{"name": "contacts_search", "status": "PENDING", "queryable": False}]]
    )
    with pytest.raises(IndexNotReady) as info:
        await wait_ready(
            coll,
            "contacts_search",
            sleep=clock.sleep,
            clock=clock,
        )
    assert indexes.APPLY_WAIT_S == 120
    assert clock.now == 120.0
    assert info.value.status == "PENDING"
    assert info.value.index == "contacts_search"


async def test_s03_ac8_missing_index_reports_missing_offline() -> None:
    clock = FakeClock()
    coll = ScriptedCollection("contacts", [[]])
    with pytest.raises(IndexNotReady) as info:
        await wait_ready(
            coll,
            "contacts_search",
            timeout_s=3,
            sleep=clock.sleep,
            clock=clock,
        )
    assert info.value.status == "MISSING"
    assert coll.calls
    assert all(c[0] == "list" for c in coll.calls)


async def test_s03_ac7_wait_ready_requires_desired_definition_offline() -> None:
    base = _base()
    search = desired_definition("contacts_search", base["contacts_search"], dims=512)
    new = copy.deepcopy(search)
    new["mappings"]["fields"]["beds"] = {"type": "token"}
    old_ready = _listed("contacts_search", _server_search_definition(search))
    new_ready = _listed("contacts_search", _server_search_definition(new))
    clock = FakeClock()
    coll = ScriptedCollection("contacts", [[old_ready], [old_ready], [new_ready]])
    elapsed = await wait_ready(
        coll,
        "contacts_search",
        desired=new,
        sleep=clock.sleep,
        clock=clock,
    )
    assert elapsed == 2.0
    assert len(coll.calls) == 3


# ---------------------------------------------------------------- S03-AC-11


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ServerSelectionTimeoutError(f"{SECRET_HOST}: timed out"), StoreUnavailable),
        (AutoReconnect(f"{SECRET_HOST}: reconnect"), StoreUnavailable),
        (NetworkTimeout(f"{SECRET_HOST}: network timeout"), StoreUnavailable),
        (ConnectionFailure(f"{SECRET_HOST}: refused"), StoreUnavailable),
        (OperationFailure(f"bad value from {SECRET_HOST}", code=2), StoreError),
        (WriteError(f"write failed on {SECRET_HOST}", code=121), StoreError),
        (DuplicateKeyError(f"E11000 on {SECRET_HOST}", code=11000), StoreError),
    ],
)
async def test_s03_ac11_pymongo_errors_map_to_store_errors(
    error: Exception, expected: type[StoreError]
) -> None:
    import traceback

    with pytest.raises(StoreError) as info:
        async with store_errors():
            raise error
    exc = info.value
    assert type(exc) is expected
    if expected is StoreError:
        assert not isinstance(exc, StoreUnavailable)
        assert str(exc) == f"mongo store error: {type(error).__name__}"
    else:
        assert str(exc) == "mongo store unavailable"
    assert exc.__cause__ is None
    formatted = "".join(traceback.format_exception(exc))
    assert SECRET_HOST not in formatted
    assert SECRET_HOST not in str(exc)


async def test_s03_ac11_non_pymongo_errors_pass_through() -> None:
    with pytest.raises(ValueError, match="boom"):
        async with store_errors():
            raise ValueError("boom")


# ---------------------------------------------------------------- S03-AC-16


def _row(**overrides: Any) -> str:
    row: dict[str, Any] = {
        "contact_id": "c_1",
        "tenant_id": "brk_001",
        "agent_ids": ["agt_101"],
        "first_name": "Dana",
        "last_name": "Pedersen",
        "email": "Dana.Pedersen@Example.TEST",
        "phone": "(512) 555-0142",
        "zip": "40712",
        "city": "Harrow Bay",
        "address": {
            "street": "14 Lakeview Drive",
            "neighbourhood": "Lakeview",
            "location": {"type": "Point", "coordinates": [-97.81234, 30.31456]},
        },
    }
    for key, value in overrides.items():
        if value is _DROP:
            row.pop(key, None)
        else:
            row[key] = value
    return json.dumps(row)


_DROP = object()


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("{not json", "malformed json"),
        ("[1, 2]", "malformed json"),
        (_row(contact_id=_DROP), "missing contact_id"),
        (_row(contact_id=""), "missing contact_id"),
        (_row(contact_id=7), "wrong type"),
        (_row(tenant_id=_DROP), "missing tenant_id"),
        (_row(tenant_id={"$ne": None}), "wrong type"),
        (_row(last_name=_DROP), "missing name"),
        (_row(first_name=5), "wrong type"),
        (_row(agent_ids=[]), "missing agent_id"),
        (_row(agent_ids=_DROP), "missing agent_id"),
        (_row(agent_ids="agt_101"), "wrong type"),
        (_row(agent_ids=["agt_101", 3]), "wrong type"),
        (_row(email={"$ne": None}), "wrong type"),
        (_row(email="not-an-email"), "invalid email"),
        (_row(phone="12"), "invalid phone"),
        (_row(zip=40712), "wrong type"),
        (_row(address="14 Lakeview Drive"), "wrong type"),
        (
            _row(address={"location": {"type": "Point", "coordinates": [-97.8, 91.0]}}),
            "bad coordinates",
        ),
        (
            _row(address={"location": {"type": "Point", "coordinates": [-181.0, 30.0]}}),
            "bad coordinates",
        ),
        (
            _row(address={"location": {"type": "Point", "coordinates": [True, 30.0]}}),
            "bad coordinates",
        ),
        (
            '{"contact_id": "c_1", "tenant_id": "brk_001", "agent_ids": ["a"], '
            '"first_name": "D", "last_name": "P", '
            '"address": {"location": {"type": "Point", "coordinates": [NaN, 30.0]}}}',
            "bad coordinates",
        ),
        (_row(address={"location": {"type": "Polygon", "coordinates": []}}), "bad coordinates"),
        (_row(address={"location": {"type": "Point", "coordinates": [1.0]}}), "bad coordinates"),
    ],
)
def test_s03_ac16_parse_contacts_reasons(line: str, reason: str) -> None:
    parsed = parse_contacts([line])
    assert parsed.documents == []
    assert parsed.read == 1
    assert parsed.rejected == 1
    assert parsed.rejected_by_reason == {reason: 1}


def test_s03_ac16_parse_contacts_valid_row_shape_and_duplicates() -> None:
    lines = [
        _row(),
        _row(first_name="Other"),  # duplicate contact_id: the first row wins
        _row(contact_id="c_2", email="", phone=_DROP, address=_DROP, extra_key="x"),
        _row(contact_id="c_3", tenant_id="brk_002", **{"$where": "1"}),
        "",
    ]
    parsed = parse_contacts(lines)
    assert parsed.read == 4
    assert parsed.rejected_by_reason == {"duplicate contact_id": 1}
    assert [d["contact_id"] for d in parsed.documents] == ["c_1", "c_2", "c_3"]
    first = parsed.documents[0]
    assert list(first) == [
        "contact_id",
        "tenant_id",
        "agent_ids",
        "first_name",
        "last_name",
        "email",
        "phone",
        "zip",
        "city",
        "address",
        "geohash6",
    ]
    assert first["first_name"] == "Dana"
    assert first["email"] == "dana.pedersen@example.test"
    assert first["phone"] == "+15125550142"
    assert first["address"]["location"] == {
        "type": "Point",
        "coordinates": [-97.81234, 30.31456],
    }
    assert first["geohash6"] == geohash.encode(30.31456, -97.81234, 6)
    second = parsed.documents[1]
    assert "email" not in second
    assert "phone" not in second
    assert "address" not in second
    assert "geohash6" not in second
    assert "extra_key" not in second
    assert all(not k.startswith("$") for d in parsed.documents for k in d)
    assert parsed.read_by_tenant == {"brk_001": 3, "brk_002": 1}
    assert parsed.rejected_by_tenant == {"brk_001": 1}
    assert parsed.seen_ids_by_tenant == {"brk_001": ["c_1", "c_1", "c_2"], "brk_002": ["c_3"]}


# ---------------------------------------------------------------- S03-AC-28


def _desired_pair(dims: int = 512) -> tuple[dict[str, Any], dict[str, Any]]:
    base = _base()
    search = desired_definition("contacts_search", base["contacts_search"], dims=dims)
    vec = desired_definition("contact_chunks_vec", base["contact_chunks_vec"], dims=dims)
    return search, vec


def _stale_search(status: str) -> dict[str, Any]:
    search, _vec = _desired_pair()
    return _listed("contacts_search", _server_search_definition(search), status)


def _stale_vec(status: str, dims: int = 512) -> dict[str, Any]:
    _search, vec = _desired_pair(dims)
    return _listed("contact_chunks_vec", _server_vector_definition(vec), status)


def _writes(*colls: ScriptedCollection) -> list[tuple[str, Any]]:
    return [c for coll in colls for c in coll.calls if c[0] != "list"]


async def _assert_stale_then_gone_creates_both(status: str) -> None:
    stale_search, stale_vec = _stale_search(status), _stale_vec(status)
    # Listed for the initial read and one poll, then gone.
    contacts = ScriptedCollection("contacts", [[stale_search], [stale_search], []])
    chunks = ScriptedCollection("contact_chunks", [[stale_vec], [stale_vec], []])
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    clock = FakeClock()

    result = await apply_indexes(
        db, _base(), dims=512, db_name="hcs_test_offline", sleep=clock.sleep, clock=clock
    )

    assert result == [
        ("contacts", "contacts_search", "created"),
        ("contact_chunks", "contact_chunks_vec", "created"),
    ]
    assert contacts.calls == [
        ("list", "contacts_search"),
        ("list", "contacts_search"),
        ("list", "contacts_search"),
        ("create", "contacts_search"),
    ]
    assert chunks.calls == [
        ("list", "contact_chunks_vec"),
        ("list", "contact_chunks_vec"),
        ("list", "contact_chunks_vec"),
        ("create", "contact_chunks_vec"),
    ]
    assert all(c[0] not in {"update", "drop"} for c in contacts.calls + chunks.calls)
    assert clock.sleeps
    assert sum(clock.sleeps) < 120


async def test_s03_ac28_does_not_exist_then_gone_creates_both() -> None:
    await _assert_stale_then_gone_creates_both("DOES_NOT_EXIST")


async def test_s03_ac28_deleting_then_gone_creates() -> None:
    await _assert_stale_then_gone_creates_both("DELETING")


@pytest.mark.parametrize("status", ["DOES_NOT_EXIST", "DELETING"])
async def test_s03_ac28_stale_vec_other_dims_no_refusal(status: str) -> None:
    stale256 = _stale_vec(status, dims=256)
    assert vector_dims(stale256["latestDefinition"]) == 256
    contacts = ScriptedCollection("contacts", [[]])
    chunks = ScriptedCollection("contact_chunks", [[stale256], []])
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    clock = FakeClock()

    result = await apply_indexes(
        db, _base(), dims=512, db_name="hcs_test_offline", sleep=clock.sleep, clock=clock
    )

    assert result == [
        ("contacts", "contacts_search", "created"),
        ("contact_chunks", "contact_chunks_vec", "created"),
    ]
    assert _writes(chunks) == [("create", "contact_chunks_vec")]


@pytest.mark.parametrize("status", ["DOES_NOT_EXIST", "DELETING"])
async def test_s03_ac28_ingest_guard_reads_stale_as_missing(status: str) -> None:
    stale256 = _stale_vec(status, dims=256)
    chunks = ScriptedCollection("contact_chunks", [[stale256]])
    db = ScriptedDb(
        contact_chunks=chunks,
        ingest_state=ScriptedCollection("ingest_state", [[]]),
        dead_letter=ScriptedCollection("dead_letter", [[]]),
    )

    assert await read_vector_dims(db) is None
    store = MongoIngestStore(db, embed_dims=512)
    assert await store.vector_index_dimensions() is None
    assert chunks.calls == [("list", "contact_chunks_vec"), ("list", "contact_chunks_vec")]

    live = ScriptedCollection("contact_chunks", [[_stale_vec("READY", dims=256)]])
    assert await read_vector_dims(ScriptedDb(contact_chunks=live)) == 256


async def test_s03_ac28_still_listed_after_limit_raises() -> None:
    contacts = ScriptedCollection("contacts", [[_stale_search("DOES_NOT_EXIST")]])
    chunks = ScriptedCollection("contact_chunks", [[_stale_vec("DOES_NOT_EXIST")]])
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    clock = FakeClock()

    with pytest.raises(IndexNotReady) as info:
        await apply_indexes(
            db, _base(), dims=512, db_name="hcs_test_offline", sleep=clock.sleep, clock=clock
        )

    assert info.value.index == "contacts_search"
    assert info.value.status == "DOES_NOT_EXIST"
    assert "contacts_search" in info.value.message()
    assert "DOES_NOT_EXIST" in info.value.message()
    assert "guarded drop issued" in info.value.message()  # S03-AC-32: one drop after the threshold
    assert clock.now >= 120
    assert _writes(contacts) == [("drop", "contacts_search")]
    assert _writes(chunks) == []


class _RaceOnce(ScriptedCollection):
    """The first ``create_search_index`` reports code 68; later ones succeed."""

    async def create_search_index(self, model: Any) -> str:
        self.calls.append(("create", model.document["name"]))
        if sum(1 for c in self.calls if c[0] == "create") == 1:
            raise OperationFailure("Index already exists", code=68)
        return str(model.document["name"])


async def test_s03_ac28_create_race_after_stale_rereads() -> None:
    search, _vec = _desired_pair()
    live = _listed("contacts_search", _server_search_definition(search))
    stale = _stale_search("DOES_NOT_EXIST")
    clock = FakeClock()

    # Stale, then gone, then (after the 68) a live READY matching entry: unchanged.
    contacts = _RaceOnce("contacts", [[stale], [], [live]])
    chunks = ScriptedCollection("contact_chunks", [[_stale_vec("READY")]])
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    result = await apply_indexes(db, _base(), dims=512, db_name="x", sleep=clock.sleep, clock=clock)
    assert result[0] == ("contacts", "contacts_search", "unchanged")
    assert contacts.calls == [
        ("list", "contacts_search"),
        ("list", "contacts_search"),
        ("create", "contacts_search"),
        ("list", "contacts_search"),
    ]

    # Stale, gone, 68, re-read stale again, gone, retry create succeeds: created.
    contacts = _RaceOnce("contacts", [[stale], [], [stale], []])
    chunks = ScriptedCollection("contact_chunks", [[_stale_vec("READY")]])
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    result = await apply_indexes(db, _base(), dims=512, db_name="x", sleep=clock.sleep, clock=clock)
    assert result[0] == ("contacts", "contacts_search", "created")
    assert contacts.calls == [
        ("list", "contacts_search"),
        ("list", "contacts_search"),
        ("create", "contacts_search"),
        ("list", "contacts_search"),
        ("list", "contacts_search"),
        ("create", "contacts_search"),
    ]
    assert all(c[0] not in {"update", "drop"} for c in contacts.calls)


async def test_s03_ac28_create_race_second_68_raises_last_status() -> None:
    class AlwaysRace(ScriptedCollection):
        async def create_search_index(self, model: Any) -> str:
            self.calls.append(("create", model.document["name"]))
            raise OperationFailure("Index already exists", code=68)

    stale = _stale_search("DELETING")
    contacts = AlwaysRace("contacts", [[], [stale], []])
    chunks = ScriptedCollection("contact_chunks", [[_stale_vec("READY")]])
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    clock = FakeClock()
    with pytest.raises(IndexNotReady) as info:
        await apply_indexes(db, _base(), dims=512, db_name="x", sleep=clock.sleep, clock=clock)
    assert info.value.index == "contacts_search"
    assert info.value.status == "DELETING"
    assert [c[0] for c in contacts.calls].count("create") == 2


@pytest.mark.parametrize("status", ["PENDING", "BUILDING", "READY", "STALE", "FAILED"])
async def test_s03_ac28_other_statuses_unchanged(status: str) -> None:
    contacts = ScriptedCollection("contacts", [[_stale_search(status)]])
    chunks = ScriptedCollection("contact_chunks", [[_stale_vec(status)]])
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    clock = FakeClock()
    result = await apply_indexes(db, _base(), dims=512, db_name="x", sleep=clock.sleep, clock=clock)
    assert [r[2] for r in result] == ["unchanged", "unchanged"]
    assert _writes(contacts, chunks) == []
    assert clock.sleeps == []

    contacts = ScriptedCollection("contacts", [[]])
    chunks = ScriptedCollection("contact_chunks", [[_stale_vec(status, dims=256)]])
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    with pytest.raises(DimensionMismatch) as info:
        await apply_indexes(db, _base(), dims=512, db_name="x", sleep=clock.sleep, clock=clock)
    assert info.value.index_dims == 256
    assert _writes(contacts, chunks) == []


async def test_s03_ac28_missing_status_is_not_stale() -> None:
    entry = _stale_vec("READY", dims=256)
    del entry["status"]
    chunks = ScriptedCollection("contact_chunks", [[entry]])
    db = ScriptedDb(contacts=ScriptedCollection("contacts", [[]]), contact_chunks=chunks)
    with pytest.raises(DimensionMismatch):
        await apply_indexes(db, _base(), dims=512, db_name="x")
    assert await read_vector_dims(db) == 256


async def test_s03_ac28_wait_ready_semantics_kept() -> None:
    clock = FakeClock()
    coll = ScriptedCollection("contacts", [[_stale_search("DOES_NOT_EXIST")], []])
    with pytest.raises(IndexNotReady) as info:
        await wait_ready(coll, "contacts_search", timeout_s=3, sleep=clock.sleep, clock=clock)
    assert info.value.status == "MISSING"
    assert all(c[0] == "list" for c in coll.calls)
    assert len(coll.calls) > 1


# ---------------------------------------------------------------- S03-AC-29..S03-AC-33 helpers

LIVE = _explain(True)
GHOST = _explain(False)
POLL_S = 0.25  # apply_indexes default


def _search_entry(status: str = "READY", *, id: str = "abc") -> dict[str, Any]:
    search, _vec = _desired_pair()
    return _listed("contacts_search", _server_search_definition(search), status, id=id)


def _vec_entry(status: str = "READY", *, id: str = "abc", dims: int = 512) -> dict[str, Any]:
    _search, vec = _desired_pair(dims)
    entry = _listed("contact_chunks_vec", _server_vector_definition(vec), status, id=id)
    entry["type"] = "vectorSearch"
    return entry


async def _run_apply(
    contacts: ScriptedCollection, chunks: ScriptedCollection, clock: FakeClock, *, dims: int = 512
) -> list[tuple[str, str, str]]:
    db = ScriptedDb(contacts=contacts, contact_chunks=chunks)
    return list(
        await apply_indexes(
            db, _base(), dims=dims, db_name="hcs_test_offline", sleep=clock.sleep, clock=clock
        )
    )


def _query_vector(probe: dict[str, Any]) -> list[float]:
    vector: list[float] = probe["value"]["pipeline"][0]["$vectorSearch"]["queryVector"]
    return vector


def _ready_list_reads(coll: ScriptedCollection, listings: list[list[dict[str, Any]]]) -> int:
    """How many list reads of a scripted collection returned a READY and queryable entry."""
    reads = sum(1 for c in coll.calls if c[0] == "list")
    served = [listings[min(i, len(listings) - 1)] for i in range(reads)]
    return sum(
        1 for docs in served if docs and docs[0]["status"] == "READY" and docs[0]["queryable"]
    )


# ---------------------------------------------------------------- S03-AC-29


async def test_s03_ac29_ghost_ready_then_does_not_exist_then_gone_creates_both() -> None:
    clock = FakeClock()
    contacts = ScriptedCollection(
        "contacts", [[_search_entry()], [_search_entry("DOES_NOT_EXIST")], []], [GHOST]
    )
    chunks = ScriptedCollection(
        "contact_chunks", [[_vec_entry()], [_vec_entry("DOES_NOT_EXIST")], []], [GHOST]
    )

    result = await _run_apply(contacts, chunks, clock)

    assert result == [
        ("contacts", "contacts_search", "created"),
        ("contact_chunks", "contact_chunks_vec", "created"),
    ]
    for coll, name in ((contacts, "contacts_search"), (chunks, "contact_chunks_vec")):
        assert coll.calls == [("list", name), ("list", name), ("list", name), ("create", name)]
        assert len(coll.probe_calls) == 1  # only the READY read was probed
    assert sum(clock.sleeps) < 120


async def test_s03_ac29_ghost_vec_other_dims_no_refusal() -> None:
    clock = FakeClock()
    contacts = ScriptedCollection("contacts", [[]])
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry(dims=256)], []], [GHOST])

    result = await _run_apply(contacts, chunks, clock, dims=512)

    assert [r[2] for r in result] == ["created", "created"]
    assert _writes(chunks) == [("create", "contact_chunks_vec")]
    assert len(_query_vector(chunks.probe_calls[0])) == 256  # probed with the listed dims


async def test_s03_ac29_ghost_changed_definition_not_updated() -> None:
    search, _vec = _desired_pair()
    other = copy.deepcopy(search)
    other["mappings"]["fields"]["beds"] = {"type": "token"}
    ghost = _listed("contacts_search", _server_search_definition(other))
    clock = FakeClock()
    contacts = ScriptedCollection("contacts", [[ghost], []], [GHOST])
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    result = await _run_apply(contacts, chunks, clock)

    assert result[0] == ("contacts", "contacts_search", "created")
    assert result[1] == ("contact_chunks", "contact_chunks_vec", "unchanged")
    assert _writes(contacts) == [("create", "contacts_search")]
    assert _writes(chunks) == []


async def test_s03_ac29_live_ready_stable_unchanged_never_dropped() -> None:
    clock = FakeClock()
    contacts = ScriptedCollection("contacts", [[_search_entry()]])
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    result = await _run_apply(contacts, chunks, clock)

    assert [r[2] for r in result] == ["unchanged", "unchanged"]
    assert _writes(contacts, chunks) == []
    assert clock.sleeps == []  # no settle window (S03-AC-31)
    assert len(contacts.probe_calls) == 1
    assert len(chunks.probe_calls) == 1


async def test_s03_ac29_live_vec_other_dims_still_refused() -> None:
    clock = FakeClock()
    contacts = ScriptedCollection("contacts", [[]])
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry(dims=256)]])

    with pytest.raises(DimensionMismatch) as info:
        await _run_apply(contacts, chunks, clock, dims=512)

    assert info.value.index_dims == 256
    assert _writes(contacts, chunks) == []
    assert len(chunks.probe_calls) == 1
    assert len(_query_vector(chunks.probe_calls[0])) == 256


async def test_s03_ac29_ghost_never_leaves_raises_after_limit() -> None:
    clock = FakeClock()
    contacts = ScriptedCollection("contacts", [[_search_entry()]], [GHOST])
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    with pytest.raises(IndexNotReady) as info:
        await _run_apply(contacts, chunks, clock)

    assert info.value.index == "contacts_search"
    assert info.value.status == "READY"
    text = info.value.message()
    assert "not served by the search engine" in text
    assert "no guarded drop issued" in text
    assert _writes(contacts, chunks) == []
    assert clock.now >= 120


# ---------------------------------------------------------------- S03-AC-30


async def test_s03_ac30_wait_ready_requires_probe_confirmation() -> None:
    clock = FakeClock()
    coll = ScriptedCollection("contacts", [[_search_entry()]], [GHOST, GHOST, LIVE])

    elapsed = await wait_ready(coll, "contacts_search", sleep=clock.sleep, clock=clock)

    assert elapsed == 2.0
    assert len(coll.probe_calls) == 3
    assert all(c[0] == "list" for c in coll.calls)


async def test_s03_ac30_wait_ready_ghost_times_out_not_served() -> None:
    clock = FakeClock()
    coll = ScriptedCollection("contacts", [[_search_entry()]], [GHOST])

    with pytest.raises(IndexNotReady) as info:
        await wait_ready(coll, "contacts_search", sleep=clock.sleep, clock=clock)

    assert info.value.status == "READY"
    assert info.value.index == "contacts_search"
    assert info.value.message() == (
        "contacts_search not queryable (last status READY): "
        "listed READY but not served by the search engine"
    )
    assert clock.now == 120.0
    assert all(c[0] == "list" for c in coll.calls)


async def test_s03_ac30_wait_ready_probes_only_ready_matching_reads() -> None:
    search, _vec = _desired_pair()
    new = copy.deepcopy(search)
    new["mappings"]["fields"]["beds"] = {"type": "token"}
    pending = _listed("contacts_search", _server_search_definition(new), "PENDING")
    building = _listed("contacts_search", _server_search_definition(new), "BUILDING")
    old_ready = _listed("contacts_search", _server_search_definition(search))
    new_ready = _listed("contacts_search", _server_search_definition(new))
    clock = FakeClock()
    coll = ScriptedCollection("contacts", [[pending], [building], [old_ready], [new_ready]])

    elapsed = await wait_ready(coll, "contacts_search", desired=new, sleep=clock.sleep, clock=clock)

    assert elapsed == 3.0
    assert len(coll.calls) == 4
    assert len(coll.probe_calls) == 1  # only the matching READY read


async def test_s03_ac30_wait_ready_vector_kind_from_listing() -> None:
    entry = _vec_entry(dims=64)
    entry["name"] = "custom_vec"  # not a managed name: the kind comes from the listed type
    clock = FakeClock()
    coll = ScriptedCollection("contact_chunks", [[entry]])

    assert await wait_ready(coll, "custom_vec", sleep=clock.sleep, clock=clock) == 0.0

    assert len(coll.probe_calls) == 1
    stage = coll.probe_calls[0]["value"]["pipeline"][0]
    assert set(stage) == {"$vectorSearch"}
    assert stage["$vectorSearch"]["index"] == "custom_vec"
    assert len(_query_vector(coll.probe_calls[0])) == 64


# ---------------------------------------------------------------- S03-AC-31


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (_explain(True), True),
        (_explain(False), False),
        ({"stages": [{"$_internalSearchMongotRemote": {"other": {}}}]}, False),
        ({"ok": 1.0}, False),
        ({"stages": {"$_internalSearchMongotRemote": {}}}, False),
        (OperationFailure("explain failed", code=8), False),
    ],
    ids=["lucene", "metadata-empty", "no-explain", "no-stages", "stages-not-list", "op-failure"],
)
async def test_s03_ac31_probe_confirms_only_with_lucene_metadata(
    reply: object, expected: bool
) -> None:
    coll = ScriptedCollection("contacts", [[]], [reply])
    assert await probe_index_live(coll, "contacts_search", "search", _search_entry()) is expected
    assert len(coll.probe_calls) == 1
    assert coll.calls == []


async def test_s03_ac31_probe_command_shape_read_only() -> None:
    contacts = ScriptedCollection("contacts", [[]])
    assert await probe_index_live(contacts, "contacts_search", "search", _search_entry())
    (call,) = contacts.probe_calls
    assert call["name"] == "explain"
    assert call["verbosity"] == "queryPlanner"
    assert call["value"]["aggregate"] == "contacts"
    assert call["value"]["cursor"] == {}
    assert call["value"]["pipeline"] == [
        {"$search": {"index": "contacts_search", "exists": {"path": "tenant_id"}}},
        {"$limit": 1},
    ]
    assert set(call) == {"name", "value", "verbosity"}

    chunks = ScriptedCollection("contact_chunks", [[]])
    assert await probe_index_live(chunks, "contact_chunks_vec", "vectorSearch", _vec_entry(dims=8))
    (call,) = chunks.probe_calls
    assert call["name"] == "explain"
    assert call["verbosity"] == "queryPlanner"
    assert call["value"]["aggregate"] == "contact_chunks"
    (stage,) = call["value"]["pipeline"]
    body = stage["$vectorSearch"]
    assert body["index"] == "contact_chunks_vec"
    assert body["path"] == "embedding"
    assert body["limit"] == 1
    assert body["numCandidates"] == 1
    assert body["queryVector"] == [1.0] + [0.0] * 7
    assert any(v != 0 for v in body["queryVector"])  # never a zero vector (cosine)
    assert contacts.calls == []  # no listing, no write
    assert chunks.calls == []


async def test_s03_ac31_vector_probe_without_listed_dims_not_confirmed() -> None:
    entry = _vec_entry()
    for field in entry["latestDefinition"]["fields"]:
        field.pop("numDimensions", None)
    chunks = ScriptedCollection("contact_chunks", [[]])
    assert await probe_index_live(chunks, "contact_chunks_vec", "vectorSearch", entry) is False
    assert chunks.probe_calls == []


async def test_s03_ac31_network_error_propagates() -> None:
    clock = FakeClock()
    contacts = ScriptedCollection("contacts", [[_search_entry()]], [AutoReconnect("reconnect")])
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])
    with pytest.raises(AutoReconnect):
        await _run_apply(contacts, chunks, clock)
    assert _writes(contacts, chunks) == []


async def test_s03_ac31_at_most_one_probe_per_listing_read() -> None:
    clock = FakeClock()
    contact_listings = [
        [_search_entry()],
        [_search_entry()],
        [_search_entry("DOES_NOT_EXIST")],
        [_search_entry("DOES_NOT_EXIST")],
        [],
    ]
    chunk_listings = [[_vec_entry()], [_vec_entry("DELETING")], []]
    contacts = ScriptedCollection("contacts", list(contact_listings), [GHOST])
    chunks = ScriptedCollection("contact_chunks", list(chunk_listings), [GHOST])

    result = await _run_apply(contacts, chunks, clock)

    assert [r[2] for r in result] == ["created", "created"]
    assert len(contacts.probe_calls) == _ready_list_reads(contacts, contact_listings) == 2
    assert len(chunks.probe_calls) == _ready_list_reads(chunks, chunk_listings) == 1


# ---------------------------------------------------------------- S03-AC-32


def _gone_after_drop(entry: dict[str, Any]) -> Callable[[float, bool], list[dict[str, Any]]]:
    def schedule(now: float, dropped: bool) -> list[dict[str, Any]]:
        return [] if dropped else [copy.deepcopy(entry)]

    return schedule


def _switch_after_loop_read(
    before: dict[str, Any], after: list[dict[str, Any]]
) -> Callable[[float, bool], list[dict[str, Any]]]:
    """``before`` until the first read at the threshold (the loop read); then ``after``."""
    seen = [0]

    def schedule(now: float, dropped: bool) -> list[dict[str, Any]]:
        if now < STUCK_ENTRY_S:
            return [copy.deepcopy(before)]
        seen[0] += 1
        return [copy.deepcopy(before)] if seen[0] == 1 else copy.deepcopy(after)

    return schedule


def _drop_preceded_by_list(coll: ScriptedCollection, name: str) -> bool:
    idx = coll.calls.index(("drop", name))
    return idx > 0 and coll.calls[idx - 1] == ("list", name)


async def test_s03_ac32_stuck_does_not_exist_guarded_drop_then_create() -> None:
    clock = FakeClock()
    contacts = ClockedCollection(
        "contacts", clock, _gone_after_drop(_search_entry("DOES_NOT_EXIST"))
    )
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    result = await _run_apply(contacts, chunks, clock)

    assert result == [
        ("contacts", "contacts_search", "created"),
        ("contact_chunks", "contact_chunks_vec", "unchanged"),
    ]
    assert len(contacts.dropped_at) == 1
    assert contacts.dropped_at[0] >= STUCK_ENTRY_S
    assert _drop_preceded_by_list(contacts, "contacts_search")
    assert _writes(contacts) == [("drop", "contacts_search"), ("create", "contacts_search")]
    assert clock.now < STUCK_ENTRY_S + 2
    assert contacts.probe_calls == []  # stale reads and the guard re-read are never probed


async def test_s03_ac32_normal_stale_clears_before_threshold_no_drop() -> None:
    clock = FakeClock()
    entry = _search_entry("DOES_NOT_EXIST")
    contacts = ClockedCollection("contacts", clock, lambda now, _d: [] if now >= 1.5 else [entry])
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    result = await _run_apply(contacts, chunks, clock)

    assert result[0] == ("contacts", "contacts_search", "created")
    assert _writes(contacts) == [("create", "contacts_search")]
    assert contacts.dropped_at == []


@pytest.mark.parametrize("same_id", [True, False], ids=["same-id", "new-id"])
@pytest.mark.parametrize("status", ["PENDING", "BUILDING", "READY", "STALE", "FAILED"])
async def test_s03_ac32_guard_reread_live_no_drop(status: str, same_id: bool) -> None:
    clock = FakeClock()
    reread = _search_entry(status, id="abc" if same_id else "new")
    contacts = ClockedCollection(
        "contacts",
        clock,
        _switch_after_loop_read(_search_entry("DOES_NOT_EXIST"), [reread]),
    )
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    result = await _run_apply(contacts, chunks, clock)

    assert result[0] == ("contacts", "contacts_search", "unchanged")
    assert _writes(contacts) == []
    assert contacts.dropped_at == []
    # The guard re-read itself is never probed; a READY entry is probed on the loop's next read.
    assert len(contacts.probe_calls) == (1 if status == "READY" else 0)


async def test_s03_ac32_guard_reread_other_stale_id_no_drop_restarts_clock() -> None:
    clock = FakeClock()
    new_entry = _search_entry("DOES_NOT_EXIST", id="new")
    switch = _switch_after_loop_read(_search_entry("DOES_NOT_EXIST"), [new_entry])

    def schedule(now: float, dropped: bool) -> list[dict[str, Any]]:
        return [] if dropped else switch(now, dropped)

    contacts = ClockedCollection("contacts", clock, schedule)
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    result = await _run_apply(contacts, chunks, clock)

    assert result[0] == ("contacts", "contacts_search", "created")
    assert len(contacts.dropped_at) == 1
    # No drop at the first threshold; the new id is dropped one threshold after it was seen.
    assert contacts.dropped_at[0] >= 2 * STUCK_ENTRY_S
    assert contacts.dropped_at[0] <= 2 * STUCK_ENTRY_S + 2 * POLL_S
    assert _writes(contacts) == [("drop", "contacts_search"), ("create", "contacts_search")]


async def test_s03_ac32_guard_reread_gone_creates_without_drop() -> None:
    clock = FakeClock()
    contacts = ClockedCollection(
        "contacts", clock, _switch_after_loop_read(_search_entry("DOES_NOT_EXIST"), [])
    )
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    result = await _run_apply(contacts, chunks, clock)

    assert result[0] == ("contacts", "contacts_search", "created")
    assert _writes(contacts) == [("create", "contacts_search")]


async def test_s03_ac32_drop_code_27_treated_as_gone() -> None:
    clock = FakeClock()
    contacts = ClockedCollection(
        "contacts",
        clock,
        _gone_after_drop(_search_entry("DOES_NOT_EXIST")),
        drop_error=OperationFailure("index not found", code=27),
    )
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    result = await _run_apply(contacts, chunks, clock)

    assert result[0] == ("contacts", "contacts_search", "created")
    assert _writes(contacts) == [("drop", "contacts_search"), ("create", "contacts_search")]


async def test_s03_ac32_drop_other_code_propagates() -> None:
    clock = FakeClock()
    contacts = ClockedCollection(
        "contacts",
        clock,
        _gone_after_drop(_search_entry("DOES_NOT_EXIST")),
        drop_error=OperationFailure("bad value", code=8),
    )
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    with pytest.raises(OperationFailure) as info:
        await _run_apply(contacts, chunks, clock)

    assert info.value.code == 8
    assert _writes(contacts) == [("drop", "contacts_search")]


async def test_s03_ac32_entry_without_id_never_dropped() -> None:
    clock = FakeClock()
    entry = _search_entry("DOES_NOT_EXIST")
    del entry["id"]
    contacts = ScriptedCollection("contacts", [[entry]])
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    with pytest.raises(IndexNotReady) as info:
        await _run_apply(contacts, chunks, clock)

    assert info.value.status == "DOES_NOT_EXIST"
    assert "no guarded drop issued" in info.value.message()
    assert _writes(contacts, chunks) == []
    assert clock.now >= 120


async def test_s03_ac32_guarded_drop_refuses_unmanaged_name() -> None:
    coll = ScriptedCollection("contacts", [[_search_entry("DOES_NOT_EXIST")]])
    with pytest.raises(ValueError, match="other_index"):
        await indexes._guarded_drop(coll, "other_index", "abc")
    assert coll.calls == []


async def test_s03_ac32_ready_ghost_never_dropped() -> None:
    clock = FakeClock()
    contacts = ScriptedCollection("contacts", [[_search_entry()]])
    chunks = ClockedCollection(
        "contact_chunks", clock, lambda _n, _d: [_vec_entry()], explains=[GHOST]
    )

    with pytest.raises(IndexNotReady) as info:
        await _run_apply(contacts, chunks, clock)

    assert clock.now >= 120 > STUCK_ENTRY_S
    assert info.value.index == "contact_chunks_vec"
    assert info.value.status == "READY"
    assert "no guarded drop issued" in info.value.message()
    assert chunks.dropped_at == []
    assert _writes(contacts, chunks) == []


# ---------------------------------------------------------------- S03-AC-33


async def test_s03_ac33_stuck_after_drop_raises_with_drop_issued() -> None:
    clock = FakeClock()
    contacts = ScriptedCollection("contacts", [[_search_entry()]])
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry("DOES_NOT_EXIST")]])

    with pytest.raises(IndexNotReady) as info:
        await _run_apply(contacts, chunks, clock)

    assert info.value.index == "contact_chunks_vec"
    assert info.value.status == "DOES_NOT_EXIST"
    text = info.value.message()
    assert "contact_chunks_vec" in text
    assert "DOES_NOT_EXIST" in text
    assert "guarded drop issued" in text
    assert "no guarded drop" not in text
    assert 120 <= clock.now <= 120 + POLL_S
    assert _writes(chunks) == [("drop", "contact_chunks_vec")]
    assert all(c[0] != "create" for c in chunks.calls)


async def test_s03_ac33_limit_counted_from_first_observation() -> None:
    clock = FakeClock()
    ghost = _search_entry()
    stale = _search_entry("DOES_NOT_EXIST")
    contacts = ClockedCollection(
        "contacts",
        clock,
        lambda now, _d: [ghost] if now < 30 else [stale],
        explains=[GHOST],
        drop_error=OperationFailure("index not found", code=27),
    )
    chunks = ScriptedCollection("contact_chunks", [[_vec_entry()]])

    with pytest.raises(IndexNotReady) as info:
        await _run_apply(contacts, chunks, clock)

    assert info.value.index == "contacts_search"
    assert info.value.status == "DOES_NOT_EXIST"
    assert "guarded drop issued" in info.value.message()
    assert len(contacts.dropped_at) == 1
    assert contacts.dropped_at[0] >= 30 + STUCK_ENTRY_S  # the stuck clock starts at the stale id
    assert clock.now <= 120 + POLL_S  # not 120 s after the stale phase began
    assert all(c[0] != "create" for c in contacts.calls)


async def test_s03_ac33_second_index_limit_from_its_first_read() -> None:
    clock = FakeClock()
    contacts = ClockedCollection(
        "contacts", clock, _gone_after_drop(_search_entry("DOES_NOT_EXIST", id="s1"))
    )
    chunks = ClockedCollection(
        "contact_chunks", clock, _gone_after_drop(_vec_entry("DOES_NOT_EXIST", id="v1"))
    )

    result = await _run_apply(contacts, chunks, clock)

    assert [r[2] for r in result] == ["created", "created"]
    assert len(contacts.dropped_at) == 1
    assert STUCK_ENTRY_S <= contacts.dropped_at[0] < STUCK_ENTRY_S + 1
    # The vector entry was stale since the initial read (t=0): no second threshold wait.
    assert len(chunks.dropped_at) == 1
    assert chunks.dropped_at[0] < STUCK_ENTRY_S + 1
    assert _drop_preceded_by_list(chunks, "contact_chunks_vec")
    assert _writes(chunks) == [("drop", "contact_chunks_vec"), ("create", "contact_chunks_vec")]
