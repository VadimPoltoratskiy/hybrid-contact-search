"""SPEC-03 T5 against atlas-local: ``seed_contacts`` (S03-AC-13..16)."""

import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import bson
import pytest
from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.mongo.client import create_client
from contact_search.adapters.mongo.seed import SeedNoValidRows, SeedSourceMissing, seed_contacts
from contact_search.domain import geohash
from contact_search.domain.normalize import normalize_name

pytestmark = pytest.mark.integration

Db = AsyncDatabase[dict[str, Any]]
NEAR = (30.31456, -97.81234)


@pytest.fixture
async def db(atlas_uri: str, atlas_db_name: Callable[[], str]) -> AsyncIterator[Db]:
    client = create_client(atlas_uri)
    try:
        yield client[atlas_db_name()]
    finally:
        await client.close()


def _row(
    contact_id: str,
    tenant: str,
    first: str = "Dana",
    last: str = "Pedersen",
    *,
    point: tuple[float, float] | None = NEAR,
    **extra: Any,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "contact_id": contact_id,
        "tenant_id": tenant,
        "agent_ids": ["agt_101"],
        "first_name": first,
        "last_name": last,
        "zip": "40712",
        "city": "Harrow Bay",
    }
    if point is not None:
        row["address"] = {
            "street": "14 Lakeview Drive",
            "neighbourhood": "Lakeview",
            "location": {"type": "Point", "coordinates": [point[1], point[0]]},
        }
    row.update(extra)
    return row


def _write(path: Path, rows: list[dict[str, Any] | str]) -> Path:
    lines = [r if isinstance(r, str) else json.dumps(r) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


async def _export(db: Db) -> list[bytes]:
    docs = await db["contacts"].find({}, {"_id": 0}).sort("contact_id", 1).to_list()
    return [bson.encode(d) for d in docs]


async def _by_id(db: Db) -> dict[str, dict[str, Any]]:
    docs = await db["contacts"].find({}, {"_id": 0}).to_list()
    return {d["contact_id"]: d for d in docs}


def _keys(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [k for k, v in value.items() for k in [k, *_keys(v)]]
    if isinstance(value, list):
        return [k for v in value for k in _keys(v)]
    return []


BASE_ROWS: list[dict[str, Any] | str] = [
    _row("c_a1", "brk_001", email="Dana.Pedersen@Example.TEST", phone="(512) 555-0142"),
    _row("c_a2", "brk_001", "Mark", "Lund", point=None, phone="+1 512 555 0143"),
    _row("c_a3", "brk_001", "Olga", "Brandt", point=(30.32, -97.82)),
    _row("c_b1", "brk_002", "Sam", "Quarry", email="sam@example.test"),
    _row("c_b2", "brk_002", "Lena", "Fischer", agent_ids=[]),  # rejected: missing agent_id
]


async def test_s03_ac13_seed_normalises_and_reports(db: Db, tmp_path: Path) -> None:
    report = await seed_contacts(db, _write(tmp_path / "contacts.jsonl", BASE_ROWS))
    stored = await _by_id(db)
    assert set(stored) == {"c_a1", "c_a2", "c_a3", "c_b1"}
    dana = stored["c_a1"]
    assert dana["email"] == "dana.pedersen@example.test"
    assert dana["phone"] == "+15125550142"
    assert dana["address"]["location"]["coordinates"] == [NEAR[1], NEAR[0]]
    assert dana["geohash6"] == geohash.encode(NEAR[0], NEAR[1], 6)
    assert stored["c_a3"]["geohash6"] == geohash.encode(30.32, -97.82, 6)
    no_address = stored["c_a2"]
    assert "address" not in no_address
    assert "geohash6" not in no_address
    assert no_address["phone"] == "+15125550143"
    assert (report.read, report.upserted, report.rejected, report.deleted) == (5, 4, 1, 0)
    a, b = report.per_tenant["brk_001"], report.per_tenant["brk_002"]
    assert (a.read, a.upserted, a.rejected, a.deleted) == (3, 3, 0, 0)
    assert (b.read, b.upserted, b.rejected, b.deleted) == (2, 1, 1, 0)
    assert list(report.per_tenant) == ["brk_001", "brk_002"]
    assert report.rejected_by_reason == [("missing agent_id", 1)]


async def test_s03_ac13_reseed_deletes_stale_of_present_tenants_only(
    db: Db, tmp_path: Path
) -> None:
    await seed_contacts(db, _write(tmp_path / "contacts.jsonl", BASE_ROWS))
    await db["contacts"].insert_one(
        {
            "contact_id": "c_c1",
            "tenant_id": "brk_003",
            "agent_ids": ["agt_9"],
            "first_name": "Cara",
            "last_name": "Other",
        }
    )
    without_a3 = [r for r in BASE_ROWS if not (isinstance(r, dict) and r["contact_id"] == "c_a3")]
    report = await seed_contacts(db, _write(tmp_path / "contacts2.jsonl", without_a3))
    assert report.deleted == 1
    assert report.per_tenant["brk_001"].deleted == 1
    assert report.per_tenant["brk_002"].deleted == 0
    stored = await _by_id(db)
    assert "c_a3" not in stored
    assert "c_c1" in stored  # tenant absent from the source: untouched
    assert {"c_a1", "c_a2", "c_b1"} <= set(stored)


async def test_s03_ac13_missing_or_all_invalid_source_changes_nothing(
    db: Db, tmp_path: Path
) -> None:
    await seed_contacts(db, _write(tmp_path / "contacts.jsonl", BASE_ROWS))
    before = await _export(db)
    with pytest.raises(SeedSourceMissing):
        await seed_contacts(db, tmp_path / "missing.jsonl")
    invalid = _write(
        tmp_path / "invalid.jsonl",
        ["{broken", _row("c_a1", "brk_001", agent_ids=[]), _row("c_x", "brk_001", first_name=5)],
    )
    with pytest.raises(SeedNoValidRows) as info:
        await seed_contacts(db, invalid)
    assert "Dana" not in str(info.value)
    assert await _export(db) == before
    assert await db["contacts"].count_documents({}) == 4


async def test_s03_ac14_reseed_identical(db: Db, tmp_path: Path) -> None:
    source = _write(tmp_path / "contacts.jsonl", BASE_ROWS)
    first = await seed_contacts(db, source)
    export1 = await _export(db)
    second = await seed_contacts(db, source)
    export2 = await _export(db)
    assert export1 == export2
    assert await db["contacts"].count_documents({}) == len(export1)
    assert second.deleted == 0
    assert second.upserted == first.upserted


async def test_s03_ac15_planted_duplicates_kept_separate(db: Db, tmp_path: Path) -> None:
    rows: list[dict[str, Any] | str] = [
        # duplicate_contact pair 1: same normalised name, same phone
        _row("c_d1", "brk_001", "Dana", "Pedersen", phone="(512) 555-0142"),
        _row("c_d2", "brk_001", "DANA", "Pedersen ", phone="512-555-0142"),
        # duplicate_contact pair 2: same normalised name, same email
        _row("c_d3", "brk_001", "Jörg", "Lund", email="jorg@example.test"),
        _row("c_d4", "brk_001", "Jorg", "Lund", email="JORG@example.test"),
        # cross_tenant_twin of c_d1
        _row("c_t1", "brk_002", "Dana", "Pedersen", phone="(512) 555-0142"),
    ]
    report = await seed_contacts(db, _write(tmp_path / "contacts.jsonl", rows))
    assert report.upserted == 5
    stored = await _by_id(db)
    assert set(stored) == {"c_d1", "c_d2", "c_d3", "c_d4", "c_t1"}
    assert stored["c_d1"]["phone"] == stored["c_d2"]["phone"] == stored["c_t1"]["phone"]
    assert stored["c_d3"]["email"] == stored["c_d4"]["email"]
    full = {k: normalize_name(f"{d['first_name']} {d['last_name']}") for k, d in stored.items()}
    assert full["c_d1"] == full["c_d2"]
    assert full["c_d3"] == full["c_d4"]


async def test_s03_ac16_invalid_rows_rejected_with_reasons(db: Db, tmp_path: Path) -> None:
    rows: list[dict[str, Any] | str] = [
        _row("c_ok1", "brk_001"),
        _row("c_bad1", "brk_001", agent_ids=[]),
        _row("c_bad2", "brk_001", email={"$ne": None}),
        _row("c_bad3", "brk_001", point=(91.0, -97.8)),
        {k: v for k, v in _row("c_bad4", "brk_001").items() if k != "last_name"},
        _row("c_bad5", "brk_001", first_name=5),
        _row("c_ok1", "brk_001", "Second", "Row"),
        _row("c_ok2", "brk_002", **{"$where": "sleep(1)", "nested": {"$gt": 1}}),
    ]
    report = await seed_contacts(db, _write(tmp_path / "contacts.jsonl", rows))
    assert report.upserted == 2
    assert report.rejected == 6
    assert dict(report.rejected_by_reason) == {
        "missing agent_id": 1,
        "wrong type": 2,
        "bad coordinates": 1,
        "missing name": 1,
        "duplicate contact_id": 1,
    }
    stored = await _by_id(db)
    assert set(stored) == {"c_ok1", "c_ok2"}
    assert stored["c_ok1"]["first_name"] == "Dana"  # the first row wins
    assert await db["dead_letter"].count_documents({}) == 0
    raw = await db["contacts"].find({}).to_list()
    assert all(not key.startswith("$") for doc in raw for key in _keys(doc))
    assert all("nested" not in doc for doc in raw)
