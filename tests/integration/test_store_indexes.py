"""SPEC-03 T1 against atlas-local: definitions, managed collections, idempotent apply,
the dimension refusal and the startup probe (S03-AC-1..6, S03-AC-9)."""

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
from contact_search.adapters.mongo.client import create_client, wait_until_searchable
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
