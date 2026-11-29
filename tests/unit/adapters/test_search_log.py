"""P04b-T2: ``MongoSearchLog`` over a duck-typed fake collection (no sockets)."""

import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from pymongo.errors import AutoReconnect, OperationFailure

from contact_search.adapters.mongo.search_log import MongoSearchLog
from contact_search.domain.models import (
    SearchEvent,
    SearchRecord,
    SearchRecordResult,
    StoreError,
    StoreUnavailable,
)
from tests.fakes.search import scenario as scn

SID = "0123456789abcdef0123456789abcdef"
RECORD_FIELDS = {
    "search_id",
    "user_id",
    "tenant_id",
    "created_at",
    "query_class",
    "degraded",
    "relaxations",
    "results",
    "possible_new_lead_chunk_ids",
    "events",
}
FORBIDDEN = {"token", "embedding", "text", "passages", "parse", "parsed", "agent_ids", "prompt"}


# ---------------------------------------------------------------- duck-typed fake collection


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

    async def find_one(
        self, filter: dict[str, Any], projection: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        self._enter("find_one", filter, projection)
        value = filter["search_id"]["$eq"]
        for doc in self.docs:
            if doc.get("search_id") == value:
                out = copy.deepcopy(doc)
                out.pop("_id", None)
                return out
        return None

    async def insert_one(self, doc: dict[str, Any]) -> None:
        self._enter("insert_one", copy.deepcopy(doc))
        self.docs.append({**copy.deepcopy(doc), "_id": len(self.docs) + 1})

    async def update_one(self, filter: dict[str, Any], update: dict[str, Any]) -> None:
        self._enter("update_one", copy.deepcopy(filter), copy.deepcopy(update))
        for doc in self.docs:
            if doc.get("search_id") == filter["search_id"]["$eq"]:
                for key, item in update.get("$push", {}).items():
                    doc.setdefault(key, []).append(copy.deepcopy(item))
                return


@dataclass
class FakeDb:
    collections: dict[str, FakeCollection] = field(default_factory=dict)

    def __getitem__(self, name: str) -> FakeCollection:
        return self.collections.setdefault(name, FakeCollection())


def _record(*, descriptive: bool, search_id: str = SID) -> SearchRecord:
    return SearchRecord(
        search_id=search_id,
        user_id=scn.LEAD_A.user_id,
        tenant_id=scn.TENANT_A,
        created_at=scn.NOW,
        query_class="descriptive" if descriptive else "name",
        degraded=False,
        relaxations=("drop_timeframe",) if descriptive else (),
        query_text="pool near lakeview drive" if descriptive else None,
        results=(
            SearchRecordResult(contact_id=scn.DANA, evidence_chunk_ids=(scn.DANA_POOL_CHUNK,)),
            SearchRecordResult(contact_id=scn.MARIA, evidence_chunk_ids=()),
        ),
        possible_new_lead_chunk_ids=(scn.UNLINKED_CHUNK,) if descriptive else (),
    )


def _keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return {str(k) for k in value} | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for item in value for k in _keys(item)}
    return set()


def _log(db: FakeDb) -> MongoSearchLog:
    return MongoSearchLog(cast(Any, db))


async def test_s04_ac38_record_document_shape() -> None:
    db = FakeDb()
    log = _log(db)
    await log.write_search(_record(descriptive=True))
    await log.write_search(_record(descriptive=False, search_id="f" * 32))
    inserts = [args[0] for method, args in db["search_log"].calls if method == "insert_one"]
    assert len(inserts) == 2
    descriptive, name = inserts
    assert set(descriptive) == RECORD_FIELDS | {"query_text"}
    assert set(name) == RECORD_FIELDS
    assert descriptive["query_text"] == "pool near lakeview drive"
    assert descriptive["events"] == []
    assert descriptive["results"] == [
        {"contact_id": scn.DANA, "evidence_chunk_ids": [scn.DANA_POOL_CHUNK]},
        {"contact_id": scn.MARIA, "evidence_chunk_ids": []},
    ]
    assert descriptive["relaxations"] == ["drop_timeframe"]
    assert descriptive["possible_new_lead_chunk_ids"] == [scn.UNLINKED_CHUNK]
    assert descriptive["created_at"] == scn.NOW
    for doc in inserts:
        assert not _keys(doc) & FORBIDDEN


async def test_s04_ac38_record_roundtrip_by_eq() -> None:
    db = FakeDb()
    log = _log(db)
    record = _record(descriptive=True)
    await log.write_search(record)
    assert await log.get_search(SID) == record
    assert await log.get_search("0" * 32) is None
    finds = [args for method, args in db["search_log"].calls if method == "find_one"]
    assert finds[0][0] == {"search_id": {"$eq": SID}}


async def test_s04_ac38_naive_created_at_read_as_utc() -> None:
    db = FakeDb()
    log = _log(db)
    await log.write_search(_record(descriptive=False))
    db["search_log"].docs[0]["created_at"] = scn.NOW.replace(tzinfo=None)
    got = await log.get_search(SID)
    assert got is not None
    assert got.created_at == datetime(2026, 6, 1, 10, 15, tzinfo=UTC)


async def test_s04_ac39_event_pushed_with_time() -> None:
    db = FakeDb()
    log = _log(db)
    await log.write_search(_record(descriptive=True))
    event = SearchEvent(type="click", contact_id=scn.DANA, at=scn.NOW)
    await log.append_event(SID, event)
    await log.append_event(SID, event)
    updates = [args for method, args in db["search_log"].calls if method == "update_one"]
    assert updates[0] == (
        {"search_id": {"$eq": SID}},
        {"$push": {"events": {"type": "click", "contact_id": scn.DANA, "at": scn.NOW}}},
    )
    got = await log.get_search(SID)
    assert got is not None
    assert got.events == (event, event)


@pytest.mark.parametrize(
    ("method", "call"),
    [("insert_one", "write"), ("find_one", "get"), ("update_one", "append")],
)
@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (OperationFailure("E11000 duplicate key on host atlas:27017", code=11000), StoreError),
        (AutoReconnect("atlas:27017 closed"), StoreUnavailable),
    ],
    ids=["operation_failure", "network"],
)
async def test_s04_ac37_log_driver_errors_become_store_error(
    method: str, call: str, exc: BaseException, expected: type[StoreError]
) -> None:
    db = FakeDb()
    db["search_log"].raise_on[method] = exc
    log = _log(db)
    calls = {
        "write": lambda: log.write_search(_record(descriptive=False)),
        "get": lambda: log.get_search(SID),
        "append": lambda: log.append_event(
            SID, SearchEvent(type="open", contact_id=scn.DANA, at=scn.NOW)
        ),
    }
    with pytest.raises(StoreError) as info:
        await calls[call]()
    assert type(info.value) is expected
    assert info.value.args == (
        {"write": "write_search", "get": "get_search", "append": "append_event"}[call],
    )
    assert "atlas" not in str(info.value)
