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
    DimensionMismatch,
    IndexNotReady,
    SearchServiceUnavailable,
    apply_indexes,
    definitions_match,
    desired_definition,
    load_definitions,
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


class ScriptedCollection:
    """Stub search-index API: ``listings`` are returned in order, the last one repeats."""

    def __init__(self, name: str, listings: list[list[dict[str, Any]]]) -> None:
        self.name = name
        self.listings = listings
        self.calls: list[tuple[str, Any]] = []

    async def list_search_indexes(self, name: str | None = None) -> _Cursor:
        self.calls.append(("list", name))
        docs = self.listings.pop(0) if len(self.listings) > 1 else self.listings[0]
        return _Cursor(docs)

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


def _listed(name: str, definition: dict[str, Any], status: str = "READY") -> dict[str, Any]:
    return {
        "id": "abc",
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
    assert clock.now >= 120
    assert _writes(contacts, chunks) == []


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
