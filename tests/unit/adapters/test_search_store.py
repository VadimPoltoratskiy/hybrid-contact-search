"""P04b-T2: ``MongoSearchStore`` over duck-typed fake collections (no sockets)."""

import copy
import inspect
import traceback
import typing
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, cast

import pytest
from pymongo.errors import AutoReconnect, OperationFailure

from contact_search import ports
from contact_search.adapters.mongo.pipelines import (
    CHUNK_PROJECTION,
    CONTACT_PROJECTION,
    PLACE_CHUNK_PROJECTION,
    chunk_fetch_filter,
    hydrate_filter,
    lexical_pipeline,
    place_chunk_filter,
    vector_pipeline,
)
from contact_search.adapters.mongo.search_store import MongoSearchStore
from contact_search.domain.models import (
    ContactLink,
    LexicalQuery,
    LocationFilter,
    PlaceChunk,
    SecurityScope,
    StoreError,
    StoreUnavailable,
    VectorQuery,
)
from contact_search.domain.security import scope_from_auth
from tests.fakes.search import scenario as scn

SCOPE = scope_from_auth(scn.LEAD_A)
EMPTY = scope_from_auth(scn.EMPTY_A)
VECTOR = tuple([1.0] + [0.0] * 511)
DRIVER_TEXT = "Operation failed on host atlas:27017 index contact_chunks_vec is not queryable"


# ---------------------------------------------------------------- duck-typed fake collections


class FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        return [copy.deepcopy(d) for d in self._docs]


@dataclass
class FakeCollection:
    docs: list[dict[str, Any]] = field(default_factory=list)
    raise_on: dict[str, BaseException] = field(default_factory=dict)
    calls: list[tuple[str, tuple[Any, ...]]] = field(default_factory=list)

    def _enter(self, method: str, *args: Any) -> None:
        self.calls.append((method, args))
        exc = self.raise_on.get(method)
        if exc is not None:
            raise exc

    async def aggregate(self, pipeline: list[dict[str, Any]]) -> FakeCursor:
        self._enter("aggregate", pipeline)
        return FakeCursor(self.docs)

    def find(self, filter: dict[str, Any], projection: dict[str, Any] | None = None) -> FakeCursor:
        self._enter("find", filter, projection)
        return FakeCursor(self.docs)


@dataclass
class FakeDb:
    collections: dict[str, FakeCollection] = field(default_factory=dict)

    def __getitem__(self, name: str) -> FakeCollection:
        return self.collections.setdefault(name, FakeCollection())

    def all_calls(self) -> list[tuple[str, tuple[Any, ...]]]:
        return [c for coll in self.collections.values() for c in coll.calls]


def _store(db: FakeDb) -> MongoSearchStore:
    return MongoSearchStore(cast(Any, db))


def _chunk_doc(event_date: datetime, **extra: Any) -> dict[str, Any]:
    return {
        "chunk_id": "showing_notes:1001:0",
        "doc_id": "showing_notes:1001",
        "links": [{"contact_id": scn.DANA, "confidence": 1.0, "method": "contact_id"}],
        "text": "pool",
        "source": "showing_notes",
        "event_date": event_date,
        **extra,
    }


# ---------------------------------------------------------------- S04-AC-1


def test_s04_ac1_mongo_search_store_methods_require_scope() -> None:
    port_methods = {
        n for n, _ in inspect.getmembers(ports.SearchStore, inspect.isfunction) if n[0] != "_"
    }
    own = {n for n, _ in inspect.getmembers(MongoSearchStore, inspect.isfunction) if n[0] != "_"}
    assert port_methods <= own
    for name in sorted(own):
        fn = getattr(MongoSearchStore, name)
        params = list(inspect.signature(fn).parameters.values())
        assert params[1].name == "scope", name
        assert params[1].default is inspect.Parameter.empty, name
        assert typing.get_type_hints(fn)["scope"] is SecurityScope, name
        assert inspect.iscoroutinefunction(fn), name


# ---------------------------------------------------------------- S04-AC-4


async def test_s04_ac4_empty_agents_no_query() -> None:
    db = FakeDb()
    store = _store(db)
    assert await store.lexical_search(EMPTY, LexicalQuery(name_text="dana", limit=50)) == []
    assert await store.vector_search(EMPTY, VectorQuery(vector=VECTOR)) == []
    assert await store.hydrate_contacts(EMPTY, [scn.DANA]) == []
    assert await store.fetch_chunks(EMPTY, ["showing_notes:1001:0"]) == []
    assert db.all_calls() == []


async def test_s04_ac4_no_ids_and_empty_should_send_no_query() -> None:
    db = FakeDb()
    store = _store(db)
    assert await store.lexical_search(SCOPE, LexicalQuery(limit=50)) == []
    assert await store.hydrate_contacts(SCOPE, []) == []
    assert await store.fetch_chunks(SCOPE, []) == []
    assert db.all_calls() == []


# ---------------------------------------------------------------- queries are the builders'


async def test_s04_ac5_store_sends_builder_pipelines_and_filters() -> None:
    db = FakeDb()
    store = _store(db)
    lex = LexicalQuery(name_text="dana", limit=50)
    vec = VectorQuery(vector=VECTOR, features=("pool",))
    await store.lexical_search(SCOPE, lex)
    await store.vector_search(SCOPE, vec)
    await store.hydrate_contacts(SCOPE, [scn.DANA])
    await store.fetch_chunks(SCOPE, ["showing_notes:1001:0"])
    assert db["contacts"].calls == [
        ("aggregate", (lexical_pipeline(SCOPE, lex),)),
        ("find", (hydrate_filter(SCOPE, [scn.DANA]), CONTACT_PROJECTION)),
    ]
    assert db["contact_chunks"].calls == [
        ("aggregate", (vector_pipeline(SCOPE, vec),)),
        ("find", (chunk_fetch_filter(SCOPE, ["showing_notes:1001:0"]), CHUNK_PROJECTION)),
    ]


# ---------------------------------------------------------------- S04-AC-36, S04-AC-37


async def test_s04_ac36_vector_operation_failure_becomes_store_error() -> None:
    db = FakeDb()
    db["contact_chunks"].raise_on["aggregate"] = OperationFailure(DRIVER_TEXT, code=8)
    with pytest.raises(StoreError) as info:
        await _store(db).vector_search(SCOPE, VectorQuery(vector=VECTOR))
    assert info.value.args == ("vector_search",)
    assert "atlas" not in str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True


async def test_s04_ac36_vector_unmappable_document_becomes_store_error() -> None:
    db = FakeDb()
    db["contact_chunks"].docs.append({"chunk_id": "x", "score": 0.5})
    with pytest.raises(StoreError) as info:
        await _store(db).vector_search(SCOPE, VectorQuery(vector=VECTOR))
    assert info.value.args == ("vector_search",)


@pytest.mark.parametrize(
    ("method", "collection", "operation", "call"),
    [
        ("aggregate", "contacts", "lexical_search", "lexical"),
        ("find", "contacts", "hydrate_contacts", "hydrate"),
        ("find", "contact_chunks", "fetch_chunks", "fetch"),
    ],
)
@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (OperationFailure(DRIVER_TEXT, code=2), StoreError),
        (AutoReconnect(DRIVER_TEXT), StoreUnavailable),
    ],
    ids=["operation_failure", "network"],
)
async def test_s04_ac37_lexical_and_hydrate_errors_become_store_error(
    method: str,
    collection: str,
    operation: str,
    call: str,
    exc: BaseException,
    expected: type[StoreError],
) -> None:
    db = FakeDb()
    db[collection].raise_on[method] = exc
    store = _store(db)
    calls = {
        "lexical": lambda: store.lexical_search(SCOPE, LexicalQuery(name_text="dana", limit=50)),
        "hydrate": lambda: store.hydrate_contacts(SCOPE, [scn.DANA]),
        "fetch": lambda: store.fetch_chunks(SCOPE, ["showing_notes:1001:0"]),
    }
    with pytest.raises(StoreError) as info:
        await calls[call]()
    assert type(info.value) is expected
    assert info.value.args == (operation,)
    for fragment in ("atlas", "27017", "Operation", "queryable"):
        assert fragment not in str(info.value)


# ---------------------------------------------------------------- mapping, S04-AC-27


async def test_s04_ac27_event_date_mapped_to_utc_date() -> None:
    minus5 = timezone(timedelta(hours=-5))
    cases = [
        (datetime(2026, 4, 18, tzinfo=UTC), date(2026, 4, 18)),
        (datetime(2026, 4, 18, 23, 0, tzinfo=minus5), date(2026, 4, 19)),
        (datetime(2026, 4, 18, tzinfo=UTC).replace(tzinfo=None), date(2026, 4, 18)),  # naive: UTC
    ]
    for stored, expected in cases:
        db = FakeDb()
        db["contact_chunks"].docs.append(_chunk_doc(stored, score=0.75))
        hits = await _store(db).vector_search(SCOPE, VectorQuery(vector=VECTOR))
        assert [h.event_date for h in hits] == [expected]
        assert hits[0].score == 0.75
        assert hits[0].links == (
            ContactLink(contact_id=scn.DANA, confidence=1.0, method="contact_id"),
        )

        views = await _store(db).fetch_chunks(SCOPE, ["showing_notes:1001:0"])
        assert [v.event_date for v in views] == [expected]
        assert views[0].doc_id == "showing_notes:1001"


async def test_s04_ac27_lexical_and_contact_mapping() -> None:
    db = FakeDb()
    db["contacts"].docs.append(
        {"contact_id": scn.DANA, "first_name": "Dana", "last_name": "Pedersen", "score": 3.5}
    )
    hits = await _store(db).lexical_search(SCOPE, LexicalQuery(name_text="dana", limit=50))
    assert [(h.contact_id, h.first_name, h.last_name, h.score) for h in hits] == [
        (scn.DANA, "Dana", "Pedersen", 3.5)
    ]
    refs = await _store(db).hydrate_contacts(SCOPE, [scn.DANA])
    assert [(r.contact_id, r.first_name, r.last_name) for r in refs] == [
        (scn.DANA, "Dana", "Pedersen")
    ]


# ---------------------------------------------------------------- S04-AC-71, S04-AC-76

PLACE = LocationFilter(field="geohash6", values=("9v6kpd", "9v6kpe"))


async def test_s04_ac4_empty_agents_chunks_at_place_no_query() -> None:
    db = FakeDb()
    assert await _store(db).chunks_at_place(EMPTY, PLACE) == []
    assert db.all_calls() == []


async def test_s04_ac71_chunks_at_place_find_shape() -> None:
    db = FakeDb()
    assert await _store(db).chunks_at_place(SCOPE, PLACE) == []
    assert db["contact_chunks"].calls == [
        ("find", (place_chunk_filter(SCOPE, PLACE), PLACE_CHUNK_PROJECTION))
    ]
    assert db.all_calls() == db["contact_chunks"].calls
    assert all(method != "aggregate" for method, _ in db.all_calls())


async def test_s04_ac71_chunks_at_place_maps_documents() -> None:
    minus5 = timezone(timedelta(hours=-5))
    db = FakeDb()
    db["contact_chunks"].docs.extend(
        [
            _chunk_doc(
                datetime(2026, 4, 18, 23, 0, tzinfo=minus5),
                features=["pool", "solar"],
                property_type="house",
                intent="seller",
            ),
            {
                **_chunk_doc(datetime(2026, 4, 18, tzinfo=UTC).replace(tzinfo=None)),  # naive
                "chunk_id": "showing_notes:1002:0",
            },
        ]
    )
    chunks = await _store(db).chunks_at_place(SCOPE, PLACE)
    assert [type(c) for c in chunks] == [PlaceChunk, PlaceChunk]
    first, second = chunks
    assert first.event_date == date(2026, 4, 19)
    assert first.features == ("pool", "solar")
    assert first.property_type == "house"
    assert first.intent == "seller"
    assert first.links == (ContactLink(contact_id=scn.DANA, confidence=1.0, method="contact_id"),)
    assert second.event_date == date(2026, 4, 18)
    assert second.features == ()
    assert second.property_type is None
    assert second.intent is None


@pytest.mark.parametrize(
    ("db_setup", "expected"),
    [
        ("operation_failure", StoreError),
        ("network", StoreUnavailable),
        ("bad_property_type", StoreError),
    ],
)
async def test_s04_ac76_chunks_at_place_errors_are_store_errors(
    db_setup: str, expected: type[StoreError]
) -> None:
    db = FakeDb()
    if db_setup == "operation_failure":
        db["contact_chunks"].raise_on["find"] = OperationFailure(DRIVER_TEXT, code=2)
    elif db_setup == "network":
        db["contact_chunks"].raise_on["find"] = AutoReconnect(DRIVER_TEXT)
    else:
        db["contact_chunks"].docs.append(
            _chunk_doc(datetime(2026, 4, 18, tzinfo=UTC), property_type="castle")
        )
    with pytest.raises(StoreError) as info:
        await _store(db).chunks_at_place(SCOPE, PLACE)
    assert type(info.value) is expected
    assert info.value.args == ("chunks_at_place",)
    rendered = "".join(traceback.format_exception(info.value)) + repr(info.value)
    assert DRIVER_TEXT not in rendered
    assert "castle" not in str(info.value)
