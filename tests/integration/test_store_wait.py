"""SPEC-03 T2 against atlas-local: ``wait_ready`` and ``wait_searchable`` (S03-AC-7/8/10)."""

import copy
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.fake_models import hashing_embed
from contact_search.adapters.mongo import client as mongo_client
from contact_search.adapters.mongo import indexes
from contact_search.adapters.mongo.client import create_client
from contact_search.adapters.mongo.indexes import (
    IndexNotReady,
    NotSearchable,
    SearchableLine,
    apply_indexes,
    desired_definition,
    ensure_collections,
    load_definitions,
    wait_ready,
    wait_searchable,
)

pytestmark = pytest.mark.integration

INDEX_DIR = Path(__file__).resolve().parents[2] / "indexes"
DIMS = 512
DAY = datetime(2026, 4, 1, tzinfo=UTC)

Db = AsyncDatabase[dict[str, Any]]


@pytest.fixture
async def db(atlas_uri: str, atlas_db_name: Callable[[], str]) -> AsyncIterator[Db]:
    client = create_client(atlas_uri)
    try:
        yield client[atlas_db_name()]
    finally:
        await client.close()


async def _apply_and_wait(db: Db, base: dict[str, dict[str, Any]] | None = None) -> None:
    base = base or load_definitions(INDEX_DIR)
    await ensure_collections(db)
    await apply_indexes(db, base, dims=DIMS, db_name=db.name)
    for coll, name, _kind in indexes.MANAGED_SEARCH_INDEXES:
        desired = desired_definition(name, base[name], dims=DIMS)
        await wait_ready(db[coll], name, desired=desired, poll_s=0.25)


def _contact(contact_id: str, tenant: str) -> dict[str, Any]:
    return {
        "contact_id": contact_id,
        "tenant_id": tenant,
        "agent_ids": ["agt_1"],
        "first_name": "First",
        "last_name": f"Last{contact_id}",
    }


def _chunk(doc_id: str, tenant: str, text: str) -> dict[str, Any]:
    return {
        "chunk_id": f"{doc_id}:0",
        "doc_id": doc_id,
        "ordinal": 0,
        "tenant_id": tenant,
        "agent_ids": ["agt_1"],
        "event_date": DAY,
        "text": text,
        "embedding": hashing_embed(text, DIMS),
        "embedding_model": f"hashing-v1@{DIMS}",
    }


async def _counts(db: Db) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for coll, _name, _kind in indexes.MANAGED_SEARCH_INDEXES:
        for tenant in ("brk_A", "brk_B"):
            out[(coll, tenant)] = await db[coll].count_documents({"tenant_id": tenant})
    return out


# ---------------------------------------------------------------- S03-AC-7


async def test_s03_ac7_wait_ready_after_create(db: Db) -> None:
    await ensure_collections(db)
    await apply_indexes(db, load_definitions(INDEX_DIR), dims=DIMS, db_name=db.name)
    for coll, name, _kind in indexes.MANAGED_SEARCH_INDEXES:
        elapsed = await wait_ready(db[coll], name, poll_s=0.25)
        assert elapsed >= 0
        listed = await (await db[coll].list_search_indexes(name)).to_list()
        assert listed[0]["queryable"] is True
        assert listed[0]["status"] == "READY"


async def test_s03_ac7_wait_ready_after_update_waits_for_new_definition(db: Db) -> None:
    base = load_definitions(INDEX_DIR)
    await _apply_and_wait(db, base)
    changed = copy.deepcopy(base)
    changed["contacts_search"]["mappings"]["fields"]["neighbourhood"] = {"type": "token"}
    changed["contact_chunks_vec"]["fields"].append({"type": "filter", "path": "beds"})
    result = await apply_indexes(db, changed, dims=DIMS, db_name=db.name)
    assert [r[2] for r in result] == ["updated", "updated"]
    for coll, name, _kind in indexes.MANAGED_SEARCH_INDEXES:
        desired = desired_definition(name, changed[name], dims=DIMS)
        assert await wait_ready(db[coll], name, desired=desired, poll_s=0.25) >= 0
        listed = (await (await db[coll].list_search_indexes(name)).to_list())[0]
        assert listed["status"] == "READY"
        assert listed["queryable"] is True
        latest = listed["latestDefinition"]
        if name == "contacts_search":
            assert "neighbourhood" in latest["mappings"]["fields"]
        else:
            assert "beds" in [f["path"] for f in latest["fields"]]


# ---------------------------------------------------------------- S03-AC-8


async def test_s03_ac8_missing_index_times_out_with_status(db: Db) -> None:
    with pytest.raises(IndexNotReady) as info:
        await wait_ready(db["contacts"], "never_created", timeout_s=1, poll_s=0.25)
    assert info.value.index == "never_created"
    assert info.value.status == "MISSING"
    assert "never_created" in info.value.message()
    assert "MISSING" in info.value.message()
    assert await db.list_collection_names() == []  # never creates the collection
    await ensure_collections(db)
    with pytest.raises(IndexNotReady) as again:
        await wait_ready(db["contacts"], "never_created", timeout_s=1, poll_s=0.25)
    assert again.value.status == "MISSING"


# ---------------------------------------------------------------- S03-AC-10


async def test_s03_ac10_visibility_converges_after_insert_replace_delete(db: Db) -> None:
    await _apply_and_wait(db)
    await db["contacts"].insert_many(
        [_contact(f"a{i}", "brk_A") for i in range(4)]
        + [_contact(f"b{i}", "brk_B") for i in range(2)]
    )
    await db["contact_chunks"].insert_many(
        [_chunk(f"docA{i}", "brk_A", f"tenant a note number {i}") for i in range(3)]
        + [_chunk(f"docB{i}", "brk_B", f"tenant b note number {i}") for i in range(2)]
    )
    lines = await wait_searchable(db, dims=DIMS)
    counts = await _counts(db)
    assert len(lines) == 4
    for line in lines:
        assert line.observed == line.expected == counts[(line.collection, line.tenant)]

    replaced = _chunk("docA0", "brk_A", "a replaced tenant a note")
    await db["contact_chunks"].replace_one({"chunk_id": "docA0:0"}, replaced)
    await db["contacts"].delete_one({"contact_id": "a3"})
    lines = await wait_searchable(db, dims=DIMS)
    counts = await _counts(db)
    assert counts[("contacts", "brk_A")] == 3
    assert [(ln.collection, ln.index, ln.tenant) for ln in lines] == [
        ("contacts", "contacts_search", "brk_A"),
        ("contacts", "contacts_search", "brk_B"),
        ("contact_chunks", "contact_chunks_vec", "brk_A"),
        ("contact_chunks", "contact_chunks_vec", "brk_B"),
    ]
    for line in lines:
        assert line.observed == line.expected == counts[(line.collection, line.tenant)]


async def test_s03_ac10_empty_tenant_prints_zero_of_zero(db: Db) -> None:
    await _apply_and_wait(db)
    await db["contacts"].insert_many([_contact("a0", "brk_A"), _contact("b0", "brk_B")])
    await db["contact_chunks"].insert_one(_chunk("docA0", "brk_A", "only tenant a has chunks"))
    lines = await wait_searchable(db, dims=DIMS)
    assert SearchableLine("contact_chunks", "contact_chunks_vec", "brk_B", 0, 0) in lines
    assert SearchableLine("contacts", "contacts_search", "brk_B", 1, 1) in lines
    assert SearchableLine("contact_chunks", "contact_chunks_vec", "brk_A", 1, 1) in lines


async def test_s03_ac10_timeout_names_index_tenant_counts(
    db: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _apply_and_wait(db)
    await db["contacts"].insert_many([_contact("a0", "brk_A"), _contact("a1", "brk_A")])
    real = mongo_client.wait_until_searchable

    async def doctored(coll: Any, **kwargs: Any) -> None:
        kwargs["expected"] += 1
        await real(coll, **kwargs)

    monkeypatch.setattr(indexes, "wait_until_searchable", doctored)
    with pytest.raises(NotSearchable) as info:
        await wait_searchable(db, dims=DIMS, timeout_s=1)
    exc = info.value
    assert exc.index == "contacts_search"
    assert exc.tenant == "brk_A"
    assert exc.expected == 3
    assert exc.observed == 2
    text = exc.message()
    for part in ("contacts_search", "brk_A", "3", "2"):
        assert part in text


async def test_s03_ac10_probe_branch_above_candidate_ceiling(
    db: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _apply_and_wait(db)
    await db["contacts"].insert_one(_contact("a0", "brk_A"))
    await db["contact_chunks"].insert_many(
        [_chunk(f"docA{i}", "brk_A", f"distinct chunk text {i} about item{i}") for i in range(6)]
    )
    real = mongo_client.wait_until_searchable
    delegated: list[tuple[str, str]] = []

    async def spy(coll: Any, **kwargs: Any) -> None:
        delegated.append((kwargs["index"], kwargs["tenant_id"]))
        await real(coll, **kwargs)

    monkeypatch.setattr(indexes, "wait_until_searchable", spy)
    lines = await wait_searchable(db, dims=DIMS, candidate_ceiling=3)
    assert ("contact_chunks_vec", "brk_A") not in delegated  # 6 > 3: the content probe ran
    assert ("contacts_search", "brk_A") in delegated
    assert SearchableLine("contact_chunks", "contact_chunks_vec", "brk_A", 6, 6) in lines
