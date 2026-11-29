"""SPEC-03 T4 against atlas-local: ``MongoContactDirectory`` (S03-AC-21)."""

import time
import traceback
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.mongo.client import create_client
from contact_search.adapters.mongo.contact_directory import MongoContactDirectory
from contact_search.adapters.mongo.indexes import ensure_collections
from contact_search.domain import geohash
from contact_search.domain.models import ContactRef, StoreUnavailable

pytestmark = pytest.mark.integration

UNREACHABLE = "mongodb://127.0.0.1:1/?directConnection=true"
CELL = geohash.encode(30.31456, -97.81234, 6)
OTHER_CELL = geohash.encode(30.40, -97.70, 6)

Db = AsyncDatabase[dict[str, Any]]


def _contact(
    contact_id: str,
    tenant: str,
    first: str,
    last: str,
    *,
    email: str | None = None,
    phone: str | None = None,
    cell: str | None = None,
) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "contact_id": contact_id,
        "tenant_id": tenant,
        "agent_ids": ["agt_1"],
        "first_name": first,
        "last_name": last,
    }
    if email:
        doc["email"] = email
    if phone:
        doc["phone"] = phone
    if cell:
        doc["geohash6"] = cell
    return doc


CONTACTS = [
    _contact("a1", "brk_A", "Dana", "Pedersen", email="shared@example.test", phone="+15125550100"),
    _contact("a2", "brk_A", "Mark", "Lund", cell=CELL),
    _contact("a3", "brk_A", "Olga", "Brandt", cell=OTHER_CELL),
    _contact(
        "b1",
        "brk_B",
        "Dana",
        "Pedersen",
        email="shared@example.test",
        phone="+15125550100",
        cell=CELL,
    ),
    _contact("b2", "brk_B", "Sam", "Quarry", cell=CELL),
]


@pytest.fixture
async def directory(
    atlas_uri: str, atlas_db_name: Callable[[], str]
) -> AsyncIterator[MongoContactDirectory]:
    client = create_client(atlas_uri)
    try:
        db = client[atlas_db_name()]
        await ensure_collections(db, collections=("contacts",))
        await db["contacts"].insert_many([dict(c) for c in CONTACTS])
        yield MongoContactDirectory(db)
    finally:
        await client.close()


def _ref(contact_id: str) -> ContactRef:
    doc = next(c for c in CONTACTS if c["contact_id"] == contact_id)
    return ContactRef(
        contact_id=doc["contact_id"], first_name=doc["first_name"], last_name=doc["last_name"]
    )


async def test_s03_ac21_lookups_restricted_to_tenant(directory: MongoContactDirectory) -> None:
    assert await directory.find_by_contact_ids("brk_A", ["a2", "a1", "b1"]) == [
        _ref("a1"),
        _ref("a2"),
    ]
    assert await directory.find_by_emails("brk_A", ["shared@example.test"]) == [_ref("a1")]
    assert await directory.find_by_emails("brk_B", ["shared@example.test"]) == [_ref("b1")]
    assert await directory.find_by_phones("brk_A", ["+15125550100"]) == [_ref("a1")]
    assert await directory.find_by_phones("brk_B", ["+15125550100"]) == [_ref("b1")]
    assert await directory.find_by_geohash6("brk_A", CELL) == [_ref("a2")]
    assert await directory.find_by_geohash6("brk_B", CELL) == [_ref("b1"), _ref("b2")]
    assert await directory.find_by_contact_ids("brk_B", ["a1"]) == []
    assert await directory.find_by_contact_ids("brk_A", []) == []
    refs = await directory.find_by_geohash6("brk_B", CELL)
    for ref in refs:
        assert set(ref.model_dump()) == {"contact_id", "first_name", "last_name"}
    assert not hasattr(directory, "insert")
    assert not any(
        name.startswith(("write", "insert", "update", "delete")) for name in dir(directory)
    )


async def test_s03_ac21_operator_shaped_input_rejected(directory: MongoContactDirectory) -> None:
    hostile: Any = {"$ne": None}
    assert await directory.find_by_contact_ids("brk_A", [hostile]) == []
    assert await directory.find_by_emails("brk_A", hostile) == []
    assert await directory.find_by_phones("brk_A", [hostile, "+15125550100"]) == [_ref("a1")]
    assert await directory.find_by_geohash6("brk_A", hostile) == []
    for call in (
        directory.find_by_contact_ids(hostile, ["a1"]),
        directory.find_by_emails(hostile, ["shared@example.test"]),
        directory.find_by_phones(hostile, ["+15125550100"]),
        directory.find_by_geohash6(hostile, CELL),
    ):
        with pytest.raises(TypeError):
            await call


def _assert_clean(exc: BaseException) -> None:
    formatted = "".join(traceback.format_exception(exc))
    for text in (str(exc), formatted):
        assert "127.0.0.1" not in text
        assert ":1" not in text
    assert exc.__cause__ is None


async def test_s03_ac21_unreachable_raises_store_unavailable() -> None:
    client = create_client(UNREACHABLE, server_selection_timeout_ms=200)
    directory = MongoContactDirectory(client["hcs_test_unreachable"])
    calls: list[Callable[[], Any]] = [
        lambda: directory.find_by_contact_ids("brk_A", ["a1"]),
        lambda: directory.find_by_emails("brk_A", ["shared@example.test"]),
        lambda: directory.find_by_phones("brk_A", ["+15125550100"]),
        lambda: directory.find_by_geohash6("brk_A", CELL),
    ]
    try:
        for call in calls:
            start = time.monotonic()
            try:
                await call()
            except StoreUnavailable as exc:
                _assert_clean(exc)
            else:
                pytest.fail("expected StoreUnavailable")
            assert time.monotonic() - start < 5
    finally:
        await client.close()
