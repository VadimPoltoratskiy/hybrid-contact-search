"""SPEC-03 T1 against atlas-local: definitions, managed collections, idempotent apply,
the dimension refusal and the startup probe (S03-AC-1..6, S03-AC-9)."""

import asyncio
import copy
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.monitoring import (
    CommandFailedEvent,
    CommandListener,
    CommandStartedEvent,
    CommandSucceededEvent,
)
from pymongo.operations import SearchIndexModel

from contact_search.adapters.fake_models import hashing_embed
from contact_search.adapters.mongo import indexes
from contact_search.adapters.mongo.client import (
    create_client,
    ensure_collection,
    wait_until_searchable,
)
from contact_search.adapters.mongo.indexes import (
    MANAGED_COLLECTIONS,
    SECONDARY_INDEXES,
    DimensionMismatch,
    SearchServiceUnavailable,
    apply_indexes,
    desired_definition,
    ensure_collections,
    load_definitions,
    vector_dims,
    wait_for_search_service,
    wait_ready,
)
from contact_search.adapters.mongo.pipelines import place_chunk_filter
from contact_search.domain import geohash
from contact_search.domain.models import LocationFilter, SecurityScope
from contact_search.domain.security import scope_from_auth
from tests.fakes.search import scenario as scn

pytestmark = pytest.mark.integration

INDEX_DIR = Path(__file__).resolve().parents[2] / "indexes"
UNREACHABLE = "mongodb://127.0.0.1:1/?directConnection=true"
WRITE_COMMANDS = {
    "create",
    "createIndexes",
    "createSearchIndexes",
    "updateSearchIndex",
    "dropSearchIndex",
    "insert",
    "update",
    "delete",
    "findAndModify",
    "drop",
}
SEARCH_INDEX_COMMANDS = {"createSearchIndexes", "updateSearchIndex", "dropSearchIndex"}
_DROP_WINDOW_S = 10.0
_DROP_POLL_S = 0.02


class Recorder(CommandListener):
    """A pymongo ``CommandListener`` that keeps every started command of one database."""

    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict[str, Any]]] = []
        self.db_name: str | None = None

    def started(self, event: CommandStartedEvent) -> None:
        if self.db_name is None or event.database_name == self.db_name:
            self.events.append((event.command_name, event.database_name, dict(event.command)))

    def succeeded(self, event: CommandSucceededEvent) -> None:
        pass

    def failed(self, event: CommandFailedEvent) -> None:
        pass

    def clear(self) -> None:
        self.events.clear()

    def names(self) -> list[str]:
        return [name for name, _db, _cmd in self.events]

    def on(self, collection: str) -> list[str]:
        return [name for name, _db, cmd in self.events if cmd.get(name) == collection]


class Env:
    def __init__(self, db: AsyncDatabase[dict[str, Any]], recorder: Recorder, name: str) -> None:
        self.db = db
        self.recorder = recorder
        self.name = name


@pytest.fixture
async def env(atlas_uri: str, atlas_db_name: Callable[[], str]) -> AsyncIterator[Env]:
    recorder = Recorder()
    name = atlas_db_name()
    recorder.db_name = name
    client = create_client(atlas_uri, event_listeners=[recorder])
    try:
        yield Env(client[name], recorder, name)
    finally:
        await client.close()


def _base() -> dict[str, dict[str, Any]]:
    return load_definitions(INDEX_DIR)


async def _listed(db: AsyncDatabase[dict[str, Any]], coll: str, name: str) -> dict[str, Any]:
    docs = await (await db[coll].list_search_indexes(name)).to_list()
    assert len(docs) == 1, docs
    return dict(docs[0])


async def _apply(
    env: Env, base: dict[str, dict[str, Any]] | None = None, *, dims: int = 512
) -> list[tuple[str, str, str]]:
    await ensure_collections(env.db)
    return list(await apply_indexes(env.db, base or _base(), dims=dims, db_name=env.name))


async def _wait_both(env: Env, base: dict[str, dict[str, Any]], *, dims: int = 512) -> None:
    for coll, name, _kind in indexes.MANAGED_SEARCH_INDEXES:
        desired = desired_definition(name, base[name], dims=dims)
        assert await wait_ready(env.db[coll], name, desired=desired, poll_s=0.25) >= 0


async def _secondary_names(db: AsyncDatabase[dict[str, Any]]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for coll in MANAGED_COLLECTIONS:
        info = await db[coll].index_information()
        out[coll] = set(info)
    return out


# ---------------------------------------------------------------- S03-AC-1


async def test_s03_ac1_contacts_search_mappings_exact(env: Env) -> None:
    await _apply(env)
    listed = await _listed(env.db, "contacts", "contacts_search")
    mappings = listed["latestDefinition"]["mappings"]
    assert mappings["dynamic"] is False
    fields = mappings["fields"]
    assert set(fields) == {
        "first_name",
        "last_name",
        "email",
        "phone",
        "tenant_id",
        "agent_ids",
        "zip",
        "city",
        "address",
    }
    assert fields["first_name"]["type"] == "string"
    assert fields["last_name"]["type"] == "string"
    assert fields["email"]["type"] == "token"
    assert fields["email"]["normalizer"] == "lowercase"
    for name in ("phone", "tenant_id", "agent_ids", "zip", "city"):
        assert fields[name]["type"] == "token", name
    assert fields["city"].get("normalizer", "none") == "none"
    assert fields["address"]["type"] == "document"
    assert fields["address"]["fields"]["location"]["type"] == "geo"


# ---------------------------------------------------------------- S03-AC-2


@pytest.mark.parametrize("dims", [512, 256])
async def test_s03_ac2_vector_dims_from_setting(env: Env, dims: int) -> None:
    await _apply(env, dims=dims)
    listed = await _listed(env.db, "contact_chunks", "contact_chunks_vec")
    fields = listed["latestDefinition"]["fields"]
    vectors = [f for f in fields if f["type"] == "vector"]
    assert len(vectors) == 1
    assert vectors[0]["path"] == "embedding"
    assert vectors[0]["similarity"] == "cosine"
    assert vectors[0]["numDimensions"] == dims
    filters = sorted(f["path"] for f in fields if f["type"] == "filter")
    assert filters == sorted(
        [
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
        ]
    )
    assert await indexes.read_vector_dims(env.db) == dims


# ---------------------------------------------------------------- S03-AC-3


async def test_s03_ac3_fresh_db_creates_collections_and_indexes(env: Env) -> None:
    await env.db.client.drop_database(env.name)
    assert await env.db.list_collection_names() == []
    result = await _apply(env)
    assert result == [
        ("contacts", "contacts_search", "created"),
        ("contact_chunks", "contact_chunks_vec", "created"),
    ]
    assert set(await env.db.list_collection_names()) == set(MANAGED_COLLECTIONS)
    names = await _secondary_names(env.db)
    for coll, models in SECONDARY_INDEXES.items():
        for model in models:
            assert model.document["name"] in names[coll], (coll, model.document["name"])
    info = await env.db["dead_letter"].index_information()
    partial = info["run_stage_doc_unique"]
    assert partial["unique"] is True
    assert partial["partialFilterExpression"] == {"doc_id": {"$type": "string"}}
    assert (await env.db["contacts"].index_information())["contact_id_unique"]["unique"] is True


# ---------------------------------------------------------------- S03-AC-4


async def test_s03_ac4_second_apply_unchanged_no_update(env: Env) -> None:
    base = _base()
    await _apply(env, base)
    env.recorder.clear()
    result = await _apply(env, base)
    assert [r[2] for r in result] == ["unchanged", "unchanged"]
    assert not SEARCH_INDEX_COMMANDS & set(env.recorder.names())
    await _wait_both(env, base)
    env.recorder.clear()
    result = await _apply(env, base)
    assert [r[2] for r in result] == ["unchanged", "unchanged"]
    assert not SEARCH_INDEX_COMMANDS & set(env.recorder.names())


# ---------------------------------------------------------------- S03-AC-5


async def _seed_small(env: Env) -> None:
    await env.db["contacts"].insert_many(
        [
            {
                "contact_id": f"k{i}",
                "tenant_id": "brk_001",
                "agent_ids": ["agt_101"],
                "first_name": f"First{i}",
                "last_name": "Pedersen",
            }
            for i in range(3)
        ]
    )
    day = datetime(2026, 4, 1, tzinfo=UTC)
    await env.db["contact_chunks"].insert_many(
        [
            {
                "chunk_id": f"doc_{i}:0",
                "doc_id": f"doc_{i}",
                "ordinal": 0,
                "tenant_id": "brk_001",
                "agent_ids": ["agt_101"],
                "beds": beds,
                "event_date": day,
                "text": text,
                "embedding": hashing_embed(text, 512),
                "embedding_model": "hashing-v1@512",
            }
            for i, (beds, text) in enumerate([(3, "three bed house"), (5, "five bed villa")])
        ]
    )


async def test_s03_ac5_vector_definition_change_drop_recreated(env: Env) -> None:
    base = _base()
    await _apply(env, base)
    await _seed_small(env)
    await env.db["contacts"].create_search_index(
        SearchIndexModel(
            definition={"mappings": {"dynamic": False, "fields": {"zip": {"type": "token"}}}},
            name="unmanaged_probe",
            type="search",
        )
    )
    await _wait_both(env, base)
    counts = {c: await env.db[c].count_documents({}) for c in MANAGED_COLLECTIONS}
    secondaries = await _secondary_names(env.db)
    probe_before = await _listed(env.db, "contacts", "unmanaged_probe")

    changed = copy.deepcopy(base)
    changed["contact_chunks_vec"]["fields"].append({"type": "filter", "path": "beds"})
    env.recorder.clear()
    result = await _apply(env, changed)
    assert result == [
        ("contacts", "contacts_search", "unchanged"),
        ("contact_chunks", "contact_chunks_vec", "updated"),
    ]
    desired = desired_definition("contact_chunks_vec", changed["contact_chunks_vec"], dims=512)
    assert await wait_ready(env.db["contact_chunks"], "contact_chunks_vec", desired=desired) >= 0
    listed = await _listed(env.db, "contact_chunks", "contact_chunks_vec")
    assert listed["status"] == "READY"
    assert listed["queryable"] is True
    assert "beds" in [f["path"] for f in listed["latestDefinition"]["fields"]]
    assert vector_dims(listed["latestDefinition"]) == 512

    on_chunks = [n for n in env.recorder.on("contact_chunks") if n in SEARCH_INDEX_COMMANDS]
    assert on_chunks == ["dropSearchIndex", "createSearchIndexes"]
    on_contacts = [n for n in env.recorder.on("contacts") if n in SEARCH_INDEX_COMMANDS]
    assert on_contacts == []

    await wait_until_searchable(
        env.db["contact_chunks"],
        kind="vectorSearch",
        index="contact_chunks_vec",
        tenant_id="brk_001",
        expected=2,
        dims=512,
    )
    pipeline = [
        {
            "$vectorSearch": {
                "index": "contact_chunks_vec",
                "path": "embedding",
                "queryVector": hashing_embed("bed", 512),
                "exact": True,
                "limit": 10,
                "filter": {"$and": [{"tenant_id": {"$eq": "brk_001"}}, {"beds": {"$eq": 5}}]},
            }
        },
        {"$project": {"_id": 0, "chunk_id": 1}},
    ]
    hits = await (await env.db["contact_chunks"].aggregate(pipeline)).to_list()
    assert [h["chunk_id"] for h in hits] == ["doc_1:0"]

    assert {c: await env.db[c].count_documents({}) for c in MANAGED_COLLECTIONS} == counts
    assert await _secondary_names(env.db) == secondaries
    probe_after = await _listed(env.db, "contacts", "unmanaged_probe")
    assert probe_after["id"] == probe_before["id"]
    assert probe_after["latestDefinition"] == probe_before["latestDefinition"]

    env.recorder.clear()
    again = await _apply(env, changed)
    assert [r[2] for r in again] == ["unchanged", "unchanged"]
    assert not SEARCH_INDEX_COMMANDS & set(env.recorder.names())


async def test_s03_ac5_search_definition_change_updated_in_place(env: Env) -> None:
    base = _base()
    await _apply(env, base)
    await _wait_both(env, base)
    changed = copy.deepcopy(base)
    changed["contacts_search"]["mappings"]["fields"]["neighbourhood"] = {"type": "token"}
    env.recorder.clear()
    result = await _apply(env, changed)
    assert result == [
        ("contacts", "contacts_search", "updated"),
        ("contact_chunks", "contact_chunks_vec", "unchanged"),
    ]
    assert [n for n in env.recorder.names() if n in SEARCH_INDEX_COMMANDS] == ["updateSearchIndex"]
    assert env.recorder.on("contacts").count("updateSearchIndex") == 1
    desired = desired_definition("contacts_search", changed["contacts_search"], dims=512)
    assert await wait_ready(env.db["contacts"], "contacts_search", desired=desired) >= 0
    listed = await _listed(env.db, "contacts", "contacts_search")
    assert listed["status"] == "READY"
    assert "neighbourhood" in listed["latestDefinition"]["mappings"]["fields"]


# ---------------------------------------------------------------- S03-AC-6


async def test_s03_ac6_dimension_change_refused_index_untouched(env: Env) -> None:
    base = _base()
    await _apply(env, base, dims=512)
    before = await _listed(env.db, "contact_chunks", "contact_chunks_vec")
    env.recorder.clear()
    with pytest.raises(DimensionMismatch) as info:
        await _apply(env, base, dims=256)
    text = info.value.message()
    assert "512" in text
    assert "256" in text
    assert env.name in text
    assert "separate database" in text or "DESIGN 7.5" in text
    assert "mongodb://" not in text
    assert info.value.index_dims == 512
    assert info.value.configured_dims == 256
    assert not SEARCH_INDEX_COMMANDS & set(env.recorder.names())
    after = await _listed(env.db, "contact_chunks", "contact_chunks_vec")
    assert vector_dims(after["latestDefinition"]) == 512
    assert after["id"] == before["id"]


# ---------------------------------------------------------------- S03-AC-28


async def test_s03_ac28_drop_database_then_immediate_apply_creates_both(env: Env) -> None:
    base = _base()
    await _apply(env, base)
    await _wait_both(env, base)
    old_ids = {
        name: (await _listed(env.db, coll, name))["id"]
        for coll, name, _k in indexes.MANAGED_SEARCH_INDEXES
    }

    await env.db.client.drop_database(env.name)
    await ensure_collections(env.db)
    # For up to ~0.2 s after dropDatabase, atlas-local 8.0.38 may still list the dropped index
    # as READY and queryable under its old id (seen 2026-11-30). That ghost window is handled by
    # S03-AC-29 (probe-confirmed READY) and covered by the S03-AC-29 tests below; this test steps
    # past it only to isolate the pure S03-AC-28 stale path. DOES_NOT_EXIST / DELETING / gone
    # are left for apply.
    seen: dict[str, list[str]] = {name: [] for name in old_ids}
    deadline = time.monotonic() + _DROP_WINDOW_S
    while True:
        old_ready = False
        for coll, name, _k in indexes.MANAGED_SEARCH_INDEXES:
            docs = await (await env.db[coll].list_search_indexes(name)).to_list()
            state = str(docs[0].get("status")) if docs else "gone"
            if not seen[name] or seen[name][-1] != state:
                seen[name].append(state)
            old_ready = old_ready or any(
                d.get("id") == old_ids[name] and d.get("status") == "READY" for d in docs
            )
        if not old_ready or time.monotonic() >= deadline:
            break
        await asyncio.sleep(_DROP_POLL_S)
    print(f"S03-AC-28 listing after drop: {seen}")  # timing-dependent, logged only
    env.recorder.clear()

    result = await apply_indexes(env.db, base, dims=512, db_name=env.name)

    assert result == [
        ("contacts", "contacts_search", "created"),
        ("contact_chunks", "contact_chunks_vec", "created"),
    ]
    assert "createSearchIndexes" in env.recorder.on("contacts")
    assert "createSearchIndexes" in env.recorder.on("contact_chunks")
    assert not {"updateSearchIndex", "dropSearchIndex"} & set(env.recorder.names())
    await _wait_both(env, base)
    for coll, name, _k in indexes.MANAGED_SEARCH_INDEXES:
        assert (await _listed(env.db, coll, name))["id"] != old_ids[name]


# ---------------------------------------------------------------- S03-AC-29..S03-AC-32

_REPEATS_GHOST = 6
_REPEATS_OBSERVE = 8
_REPEATS_WAIT = 3
_REPEATS_PENDING = 3
_OBSERVE_S = 1.5


async def _ids(env: Env) -> dict[str, str]:
    return {
        name: str((await _listed(env.db, coll, name))["id"])
        for coll, name, _k in indexes.MANAGED_SEARCH_INDEXES
    }


async def _probe_both(env: Env) -> dict[str, bool]:
    out: dict[str, bool] = {}
    for coll, name, kind in indexes.MANAGED_SEARCH_INDEXES:
        listed = await _listed(env.db, coll, name)
        out[name] = await indexes.probe_index_live(env.db[coll], name, kind, listed)
    return out


async def _live(env: Env, base: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Apply, wait until both are READY and probe-confirmed, return their ids."""
    await _apply(env, base)
    await _wait_both(env, base)
    assert all((await _probe_both(env)).values())
    return await _ids(env)


async def _drop_db(env: Env) -> None:
    await env.db.client.drop_database(env.name)
    await ensure_collections(env.db)


async def test_s03_ac29_drop_database_then_immediate_apply_repeated(env: Env) -> None:
    base = _base()
    explain_first: list[bool] = []
    for _ in range(_REPEATS_GHOST):
        old_ids = await _live(env, base)
        await _drop_db(env)
        env.recorder.clear()  # no wait: the ghost window is the E1 reproduction

        result = await apply_indexes(env.db, base, dims=512, db_name=env.name)

        assert result == [
            ("contacts", "contacts_search", "created"),
            ("contact_chunks", "contact_chunks_vec", "created"),
        ]
        names = env.recorder.names()
        assert "updateSearchIndex" not in names
        first_create = names.index("createSearchIndexes")
        explain_first.append("explain" in names[:first_create])
        await _wait_both(env, base)
        new_ids = await _ids(env)
        assert all(new_ids[name] != old_ids[name] for name in old_ids)
        assert all((await _probe_both(env)).values())
    print(f"S03-AC-29 explain before create per run: {explain_first}")  # timing log only


async def test_s03_ac29_observed_ghost_is_not_confirmed(env: Env) -> None:
    base = _base()
    ghosts = 0
    for _ in range(_REPEATS_OBSERVE):
        old_ids = await _live(env, base)
        await _drop_db(env)
        deadline = time.monotonic() + _OBSERVE_S
        while time.monotonic() < deadline:
            for coll, name, kind in indexes.MANAGED_SEARCH_INDEXES:
                docs = await (await env.db[coll].list_search_indexes(name)).to_list()
                for doc in docs:
                    if (
                        doc.get("id") == old_ids[name]
                        and doc.get("status") == "READY"
                        and doc.get("queryable") is True
                    ):
                        ghosts += 1
                        listed = dict(doc)
                        assert not await indexes.probe_index_live(env.db[coll], name, kind, listed)
            await asyncio.sleep(_DROP_POLL_S)
        result = await apply_indexes(env.db, base, dims=512, db_name=env.name)
        assert [r[2] for r in result] == ["created", "created"]
    print(f"S03-AC-29 ghost READY observations (all unconfirmed): {ghosts}")  # intermittent


async def test_s03_ac30_wait_after_recreate_confirms_probe(env: Env) -> None:
    base = _base()
    for _ in range(_REPEATS_WAIT):
        await _live(env, base)
        await _drop_db(env)
        result = await apply_indexes(env.db, base, dims=512, db_name=env.name)
        assert [r[2] for r in result] == ["created", "created"]
        for coll, name, _kind in indexes.MANAGED_SEARCH_INDEXES:
            desired = desired_definition(name, base[name], dims=512)
            assert await wait_ready(env.db[coll], name, desired=desired, poll_s=0.25) >= 0
        assert await _probe_both(env) == {"contacts_search": True, "contact_chunks_vec": True}
        search = [
            {"$search": {"index": "contacts_search", "exists": {"path": "tenant_id"}}},
            {"$limit": 1},
        ]
        assert await (await env.db["contacts"].aggregate(search)).to_list() == []
        vector = [
            {
                "$vectorSearch": {
                    "index": "contact_chunks_vec",
                    "path": "embedding",
                    "queryVector": hashing_embed("bed", 512),
                    "numCandidates": 10,
                    "limit": 1,
                }
            }
        ]
        assert await (await env.db["contact_chunks"].aggregate(vector)).to_list() == []


async def test_s03_ac31_probe_live_true_missing_false_read_only(
    env: Env, atlas_db_name: Callable[[], str]
) -> None:
    base = _base()
    await _apply(env, base)
    await _wait_both(env, base)
    listed = {
        name: await _listed(env.db, coll, name) for coll, name, _k in indexes.MANAGED_SEARCH_INDEXES
    }
    env.recorder.clear()
    for coll, name, kind in indexes.MANAGED_SEARCH_INDEXES:
        start = time.monotonic()
        assert await indexes.probe_index_live(env.db[coll], name, kind, listed[name]) is True
        assert time.monotonic() - start < 1.0
    names = env.recorder.names()
    assert names == ["explain", "explain"]
    assert not set(names) & (WRITE_COMMANDS | SEARCH_INDEX_COMMANDS)

    fresh = env.db.client[atlas_db_name()]
    await ensure_collections(fresh)
    for coll, name, kind in indexes.MANAGED_SEARCH_INDEXES:
        assert await indexes._list_index(fresh[coll], name) is None
        desired = desired_definition(name, base[name], dims=512)
        start = time.monotonic()
        assert await indexes.probe_index_live(fresh[coll], name, kind, desired) is False
        assert time.monotonic() - start < 1.0


async def test_s03_ac32_drop_during_pending_then_apply_repeated(env: Env) -> None:
    base = _base()
    for run in range(_REPEATS_PENDING):
        await _apply(env, base)  # both PENDING: no wait
        old_ids = await _ids(env)
        await _drop_db(env)
        env.recorder.clear()

        start = time.monotonic()
        result = await apply_indexes(env.db, base, dims=512, db_name=env.name)
        elapsed = time.monotonic() - start

        assert result == [
            ("contacts", "contacts_search", "created"),
            ("contact_chunks", "contact_chunks_vec", "created"),
        ]
        assert elapsed < indexes.APPLY_WAIT_S
        drops = {
            coll: env.recorder.on(coll).count("dropSearchIndex")
            for coll, _n, _k in indexes.MANAGED_SEARCH_INDEXES
        }
        assert all(count <= 1 for count in drops.values()), drops
        await _wait_both(env, base)
        new_ids = await _ids(env)
        assert all(new_ids[name] != old_ids[name] for name in old_ids)
        assert all((await _probe_both(env)).values())
        print(f"S03-AC-32 run {run}: guarded drops {drops}, apply took {elapsed:.2f}s")


async def test_s03_ac32_live_index_never_dropped(env: Env) -> None:
    base = _base()
    ids = await _live(env, base)
    for _ in range(3):
        env.recorder.clear()
        start = time.monotonic()
        result = await apply_indexes(env.db, base, dims=512, db_name=env.name)
        assert time.monotonic() - start < 5.0  # no settle window
        assert [r[2] for r in result] == ["unchanged", "unchanged"]
        names = set(env.recorder.names())
        assert not names & SEARCH_INDEX_COMMANDS
        assert "explain" in names
        assert await _ids(env) == ids


# ---------------------------------------------------------------- S03-AC-9


async def test_s03_ac9_unreachable_retries_then_fails() -> None:
    client = create_client(UNREACHABLE, server_selection_timeout_ms=2000)
    start = time.monotonic()
    try:
        with pytest.raises(SearchServiceUnavailable) as info:
            await wait_for_search_service(client["hcs_test_unreachable"])
    finally:
        await client.close()
    elapsed = time.monotonic() - start
    assert 29 <= elapsed < 45, elapsed
    assert "docker compose up -d --wait" in info.value.message()
    assert "127.0.0.1" not in str(info.value)


async def test_s03_ac9_probe_is_read_only(env: Env) -> None:
    await wait_for_search_service(env.db)
    assert await env.db.list_collection_names() == []
    names = set(env.recorder.names())
    assert not names & (WRITE_COMMANDS - {"drop", "dropSearchIndex", "findAndModify"})
    assert not names & {"create", "createIndexes", "createSearchIndexes", "updateSearchIndex"}
    assert not names & {"insert", "update", "delete"}
    assert "listCollections" in names
    # With existing collections the probe also lists search indexes, still without writes.
    await ensure_collections(env.db)
    env.recorder.clear()
    await wait_for_search_service(env.db)
    assert not set(env.recorder.names()) & WRITE_COMMANDS
    assert "aggregate" in env.recorder.names()


# ---------------------------------------------------------------- S03-AC-26, S03-AC-27

PLACE_INDEXES = {
    "tenant_geohash6": [("tenant_id", 1), ("geohash6", 1)],
    "tenant_geohash5": [("tenant_id", 1), ("geohash5", 1)],
    "tenant_zip": [("tenant_id", 1), ("zip", 1)],
    "tenant_city": [("tenant_id", 1), ("city", 1)],
}
PREVIOUS_CHUNK_INDEXES = {"_id_", "chunk_id_unique", "doc_id_ordinal"}


async def _all_index_info(db: AsyncDatabase[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {coll: dict(await db[coll].index_information()) for coll in MANAGED_COLLECTIONS}


async def _chunk_docs(db: AsyncDatabase[dict[str, Any]]) -> list[dict[str, Any]]:
    return await db["contact_chunks"].find({}, sort=[("chunk_id", 1)]).to_list()


async def test_s03_ac26_apply_adds_place_indexes_on_existing_db(env: Env) -> None:
    # A database created before S03-AC-26: collections exist with only the previous indexes.
    await ensure_collection(env.db, "contacts")
    await ensure_collection(env.db, "contact_chunks")
    await env.db["contacts"].create_indexes(list(SECONDARY_INDEXES["contacts"]))
    await env.db["contact_chunks"].create_index(
        [("chunk_id", 1)], name="chunk_id_unique", unique=True
    )
    await env.db["contact_chunks"].create_index(
        [("doc_id", 1), ("ordinal", 1)], name="doc_id_ordinal"
    )
    await env.db["contact_chunks"].insert_many(copy.deepcopy(scn.build().chunks[:3]))
    assert set(await env.db["contact_chunks"].index_information()) == PREVIOUS_CHUNK_INDEXES
    docs_before = await _chunk_docs(env.db)

    result = await _apply(env)
    assert result == [
        ("contacts", "contacts_search", "created"),
        ("contact_chunks", "contact_chunks_vec", "created"),
    ]
    info = await env.db["contact_chunks"].index_information()
    assert set(info) == PREVIOUS_CHUNK_INDEXES | set(PLACE_INDEXES)
    for name, key in PLACE_INDEXES.items():
        assert info[name]["key"] == key, name
    assert await env.db["contact_chunks"].count_documents({}) == 3
    assert await _chunk_docs(env.db) == docs_before
    search_def = (await _listed(env.db, "contacts", "contacts_search"))["latestDefinition"]

    before = await _all_index_info(env.db)
    env.recorder.clear()
    again = await _apply(env)
    assert [r[2] for r in again] == ["unchanged", "unchanged"]
    assert await _all_index_info(env.db) == before
    resent = {
        spec["name"]
        for name, _db, cmd in env.recorder.events
        if name == "createIndexes" and cmd.get(name) == "contact_chunks"
        for spec in cmd["indexes"]
    }
    assert not resent & set(PLACE_INDEXES)  # existing key patterns are not sent again
    assert await _chunk_docs(env.db) == docs_before
    after_def = (await _listed(env.db, "contacts", "contacts_search"))["latestDefinition"]
    assert after_def == search_def


async def test_s03_ac26_same_key_other_name_left_unchanged(env: Env) -> None:
    await ensure_collection(env.db, "contact_chunks")
    await env.db["contact_chunks"].create_index(
        [("tenant_id", 1), ("geohash6", 1)], name="my_place_idx"
    )
    await _apply(env)
    info = await env.db["contact_chunks"].index_information()
    assert "my_place_idx" in info
    assert "tenant_geohash6" not in info
    same_key = [n for n, spec in info.items() if spec["key"] == PLACE_INDEXES["tenant_geohash6"]]
    assert same_key == ["my_place_idx"]
    for name in ("tenant_geohash5", "tenant_zip", "tenant_city"):
        assert info[name]["key"] == PLACE_INDEXES[name], name


def _plan_stages(plan: object) -> list[tuple[str, str | None]]:
    """Every ``(stage, indexName)`` in an explain plan tree (walks every nested dict/list)."""
    out: list[tuple[str, str | None]] = []
    if isinstance(plan, dict):
        if isinstance(plan.get("stage"), str):
            out.append((plan["stage"], plan.get("indexName")))
        for value in plan.values():
            out.extend(_plan_stages(value))
    elif isinstance(plan, list):
        for item in plan:
            out.extend(_plan_stages(item))
    return out


def _extra_chunk(
    chunk_id: str, tenant: str, agent: str, point: tuple[float, float], **kw: Any
) -> dict[str, Any]:
    g6 = geohash.encode(point[0], point[1], 6)
    return {
        "chunk_id": chunk_id,
        "doc_id": chunk_id.rsplit(":", 1)[0],
        "ordinal": 0,
        "tenant_id": tenant,
        "agent_ids": [agent],
        "links": [],
        "contact_ids": [],
        "source": "showing_notes",
        "event_date": datetime(2026, 4, 1, tzinfo=UTC),
        "text": "elsewhere",
        "zip": kw.get("zip", "40712"),
        "city": kw.get("city", "Harrow Bay"),
        "geohash5": g6[:5],
        "geohash6": g6,
        "features": [],
        "embedding": hashing_embed("elsewhere", 512),
        "embedding_model": "hashing-v1@512",
    }


async def test_s03_ac27_place_query_uses_index_and_scope(env: Env) -> None:
    scenario_chunks = copy.deepcopy(scn.build().chunks)
    # Chunks of both tenants elsewhere, so every place condition is selective.
    elsewhere = [
        _extra_chunk(f"showing_notes:{9000 + i}:0", tenant, agent, (47.6 + i * 0.05, -122.3))
        for i, (tenant, agent) in enumerate(
            [(scn.TENANT_A, "agt_101"), (scn.TENANT_A, "agt_102"), (scn.TENANT_B, "agt_201")] * 4
        )
    ]
    await ensure_collections(env.db)
    await env.db["contact_chunks"].insert_many([*scenario_chunks, *elsewhere])
    all_docs = [*scn.build().chunks, *elsewhere]

    street_g6 = scn.STREET_G6
    cells6 = tuple(sorted(set(geohash.cell_and_neighbours(street_g6))))
    cells5 = tuple(sorted(set(geohash.cell_and_neighbours(street_g6[:5]))))
    places = {
        "tenant_geohash6": LocationFilter(field="geohash6", values=cells6),
        "tenant_geohash5": LocationFilter(field="geohash5", values=cells5),
        "tenant_zip": LocationFilter(field="zip", values=("78734",)),
        "tenant_city": LocationFilter(field="city", values=("Austin",)),
    }
    scopes: list[SecurityScope] = [
        scope_from_auth(scn.LEAD_A),
        scope_from_auth(scn.RESTRICTED_A),
        scope_from_auth(scn.LEAD_B),
    ]
    coll = env.db["contact_chunks"]
    for index_name, place in places.items():
        for scope in scopes:
            flt = place_chunk_filter(scope, place)
            explained = await coll.find(flt).explain()
            stages = _plan_stages(explained["queryPlanner"]["winningPlan"])
            assert ("IXSCAN", index_name) in stages, (index_name, stages)
            assert all(stage != "COLLSCAN" for stage, _ in stages), stages
            found = {d["chunk_id"] for d in await coll.find(flt).to_list()}
            expected = {
                d["chunk_id"]
                for d in all_docs
                if d["tenant_id"] == scope.tenant_id
                and set(d["agent_ids"]) & set(scope.visible_agent_ids)
                and d.get(place.field) in place.values
            }
            assert found == expected, (index_name, scope)
            assert expected, (index_name, scope)

    # A chunk written moments ago is returned at once: no search index, no visibility wait.
    fresh = _extra_chunk(
        "showing_notes:9999:0", scn.TENANT_A, "agt_101", scn.STREET_POINT, zip="78734",
        city="Austin",
    )  # fmt: skip
    await coll.insert_one(copy.deepcopy(fresh))
    lead_a = scope_from_auth(scn.LEAD_A)
    ids = {
        d["chunk_id"]
        for d in await coll.find(place_chunk_filter(lead_a, places["tenant_geohash6"])).to_list()
    }
    assert "showing_notes:9999:0" in ids
