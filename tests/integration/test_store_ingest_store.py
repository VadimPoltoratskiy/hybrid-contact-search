"""SPEC-03 T3 against atlas-local: ``MongoIngestStore`` (S03-AC-11, 12, 17..20, 25)."""

import time
import traceback
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import bson
import pytest
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError
from pymongo.monitoring import (
    CommandFailedEvent,
    CommandListener,
    CommandStartedEvent,
    CommandSucceededEvent,
)

from contact_search.adapters.fake_models import hashing_embed
from contact_search.adapters.mongo import indexes
from contact_search.adapters.mongo.client import create_client
from contact_search.adapters.mongo.indexes import (
    apply_indexes,
    desired_definition,
    ensure_collections,
    load_definitions,
    wait_ready,
)
from contact_search.adapters.mongo.ingest_store import MongoIngestStore
from contact_search.domain.models import (
    ChunkDocument,
    ContactLink,
    DeadLetterRecord,
    DocState,
    DocumentChunks,
    DocWriteResult,
    RunRecord,
    SourceWindow,
    StoreUnavailable,
)

pytestmark = pytest.mark.integration

INDEX_DIR = Path(__file__).resolve().parents[2] / "indexes"
UNREACHABLE = "mongodb://127.0.0.1:1/?directConnection=true"
DIMS = 512
DAY = datetime(2026, 4, 1, tzinfo=UTC)
WRITE_COMMANDS = {
    "insert",
    "update",
    "delete",
    "findAndModify",
    "createIndexes",
    "create",
    "createSearchIndexes",
    "updateSearchIndex",
    "dropSearchIndex",
    "drop",
}

Db = AsyncDatabase[dict[str, Any]]


class Recorder(CommandListener):
    def __init__(self, db_name: str) -> None:
        self.db_name = db_name
        self.events: list[tuple[str, dict[str, Any]]] = []

    def started(self, event: CommandStartedEvent) -> None:
        if event.database_name == self.db_name:
            self.events.append((event.command_name, dict(event.command)))

    def succeeded(self, event: CommandSucceededEvent) -> None:
        pass

    def failed(self, event: CommandFailedEvent) -> None:
        pass

    def names(self) -> list[str]:
        return [n for n, _c in self.events]


class Env:
    def __init__(self, db: Db, recorder: Recorder) -> None:
        self.db = db
        self.recorder = recorder


async def _setup(db: Db, *, indexes_too: bool = True) -> None:
    await ensure_collections(db)
    if indexes_too:
        base = load_definitions(INDEX_DIR)
        await apply_indexes(db, base, dims=DIMS, db_name=db.name)
        for coll, name, _kind in indexes.MANAGED_SEARCH_INDEXES:
            desired = desired_definition(name, base[name], dims=DIMS)
            await wait_ready(db[coll], name, desired=desired, poll_s=0.25)


@pytest.fixture
async def env(atlas_uri: str, atlas_db_name: Callable[[], str]) -> AsyncIterator[Env]:
    name = atlas_db_name()
    recorder = Recorder(name)
    client = create_client(atlas_uri, event_listeners=[recorder])
    try:
        db = client[name]
        await _setup(db)
        recorder.events.clear()
        yield Env(db, recorder)
    finally:
        await client.close()


def _chunk(
    doc_id: str,
    ordinal: int,
    *,
    tenant: str = "brk_001",
    text: str | None = None,
    model: str = f"hashing-v1@{DIMS}",
    dims: int = DIMS,
) -> ChunkDocument:
    body = text or f"note {doc_id} part {ordinal}"
    return ChunkDocument(
        chunk_id=f"{doc_id}:{ordinal}",
        doc_id=doc_id,
        ordinal=ordinal,
        tenant_id=tenant,
        agent_ids=("agt_101",),
        links=(ContactLink(contact_id="c_1", confidence=0.95, method="email"),),
        contact_ids=("c_1",),
        source="showing_notes",
        event_date=DAY,
        text=body,
        zip="40712",
        geohash6="9v6kpm",
        features=("pool",),
        embedding=tuple(hashing_embed(body, dims)),
        embedding_model=model,
    )


def _doc(doc_id: str, n: int, **kwargs: Any) -> DocumentChunks:
    return DocumentChunks(
        doc_id=doc_id,
        tenant_id=kwargs.get("tenant", "brk_001"),
        chunks=tuple(_chunk(doc_id, i, **kwargs) for i in range(n)),
    )


async def _export(db: Db, coll: str, query: dict[str, Any] | None = None) -> list[bytes]:
    docs = await db[coll].find(query or {}).sort("_id", 1).to_list()
    return [bson.encode(d) for d in docs]


async def _snapshot(db: Db) -> dict[str, Any]:
    counts = {c: await db[c].count_documents({}) for c in indexes.MANAGED_COLLECTIONS}
    return {"counts": counts, "ingest_state": await _export(db, "ingest_state")}


def _assert_clean(exc: BaseException) -> None:
    formatted = "".join(traceback.format_exception(exc))
    for text in (str(exc), formatted):
        assert "127.0.0.1" not in text
        assert ":1/" not in text
        assert ":1" not in text
    assert exc.__cause__ is None


# ---------------------------------------------------------------- S03-AC-11


async def test_s03_ac11_dims_read_first_and_read_only(env: Env) -> None:
    store = MongoIngestStore(env.db, embed_dims=DIMS)
    assert await store.vector_index_dimensions() == 512
    assert await store.find_foreign_embedding_model(f"hashing-v1@{DIMS}") is None
    first_name, first_cmd = env.recorder.events[0]
    assert first_name == "aggregate"
    assert first_cmd["aggregate"] == "contact_chunks"
    assert "$listSearchIndexes" in first_cmd["pipeline"][0]
    for name, cmd in env.recorder.events:
        assert name not in WRITE_COMMANDS, name
        assert cmd[name] == "contact_chunks", (name, cmd[name])


async def test_s03_ac11_missing_index_returns_none(
    atlas_uri: str, atlas_db_name: Callable[[], str]
) -> None:
    client = create_client(atlas_uri)
    try:
        no_index = client[atlas_db_name()]
        await ensure_collections(no_index)  # contact_chunks exists, the vector index does not
        assert await MongoIngestStore(no_index, embed_dims=DIMS).vector_index_dimensions() is None
        empty = client[atlas_db_name()]  # no contact_chunks collection at all
        assert await MongoIngestStore(empty, embed_dims=DIMS).vector_index_dimensions() is None
        assert await empty.list_collection_names() == []
    finally:
        await client.close()


async def test_s03_ac11_unreachable_raises_store_unavailable() -> None:
    client = create_client(UNREACHABLE, server_selection_timeout_ms=200)
    store = MongoIngestStore(client["hcs_test_unreachable"], embed_dims=DIMS)
    calls: list[Callable[[], Any]] = [
        store.vector_index_dimensions,
        lambda: store.find_foreign_embedding_model(f"hashing-v1@{DIMS}"),
        store.get_watermarks,
        lambda: store.write_document_chunks([_doc("doc_x", 1)]),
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


# ---------------------------------------------------------------- S03-AC-12


async def test_s03_ac12_mismatch_visible_and_nothing_written(env: Env) -> None:
    store = MongoIngestStore(env.db, embed_dims=256)
    await MongoIngestStore(env.db, embed_dims=DIMS).write_document_chunks([_doc("doc_a", 2)])
    await env.db["ingest_state"].insert_one({"_id": "doc:doc_a", "kind": "doc", "doc_id": "doc_a"})
    before = await _snapshot(env.db)
    env.recorder.events.clear()
    assert await store.vector_index_dimensions() == 512
    assert await store.find_foreign_embedding_model("hashing-v1@256") == f"hashing-v1@{DIMS}"
    assert not set(env.recorder.names()) & WRITE_COMMANDS
    assert await _snapshot(env.db) == before


# ---------------------------------------------------------------- S03-AC-17


async def test_s03_ac17_one_document_per_chunk_id(env: Env) -> None:
    store = MongoIngestStore(env.db, embed_dims=DIMS)
    first = await store.write_document_chunks([_doc("doc_a", 1)])
    assert first == [
        DocWriteResult(doc_id="doc_a", ok=True, chunks_written=1, chunks_deleted=0, reason=None)
    ]
    original = await env.db["contact_chunks"].find_one({"chunk_id": "doc_a:0"})
    assert original is not None
    second = await store.write_document_chunks([_doc("doc_a", 1, text="new text")])
    assert second[0].ok
    stored = await env.db["contact_chunks"].find({"chunk_id": "doc_a:0"}).to_list()
    assert len(stored) == 1
    assert stored[0]["_id"] == original["_id"]
    assert stored[0]["text"] == "new text"
    assert isinstance(stored[0]["event_date"], datetime)
    assert isinstance(stored[0]["agent_ids"], list)
    duplicate = {k: v for k, v in stored[0].items() if k != "_id"}
    with pytest.raises(DuplicateKeyError):
        await env.db["contact_chunks"].insert_one(duplicate)


# ---------------------------------------------------------------- S03-AC-18


async def test_s03_ac18_shrink_deletes_high_ordinals_only(env: Env) -> None:
    store = MongoIngestStore(env.db, embed_dims=DIMS)
    await store.write_document_chunks([_doc("A", 3), _doc("B", 2)])
    b_before = await _export(env.db, "contact_chunks", {"doc_id": "B"})
    result = await store.write_document_chunks([_doc("A", 1)])
    assert result == [
        DocWriteResult(doc_id="A", ok=True, chunks_written=1, chunks_deleted=2, reason=None)
    ]
    a_ids = await env.db["contact_chunks"].distinct("chunk_id", {"doc_id": "A"})
    assert a_ids == ["A:0"]
    assert await _export(env.db, "contact_chunks", {"doc_id": "B"}) == b_before


# ---------------------------------------------------------------- S03-AC-19


async def test_s03_ac19_invalid_chunk_reported_others_written(env: Env) -> None:
    store = MongoIngestStore(env.db, embed_dims=DIMS)
    good = _chunk("doc_str_date", 0)
    string_date = ChunkDocument.model_construct(**{**dict(good), "event_date": "2026-04-01"})
    good2 = _chunk("doc_bare_agent", 0)
    bare_agent = ChunkDocument.model_construct(**{**dict(good2), "agent_ids": "agt_101"})
    docs = [
        DocumentChunks.model_construct(
            doc_id="doc_str_date", tenant_id="brk_001", chunks=(string_date,)
        ),
        DocumentChunks.model_construct(
            doc_id="doc_bare_agent", tenant_id="brk_001", chunks=(bare_agent,)
        ),
        _doc("doc_short_vec", 1, dims=256),
        _doc("doc_valid", 2),
    ]
    result = await store.write_document_chunks(docs)
    assert [r.doc_id for r in result] == [
        "doc_str_date",
        "doc_bare_agent",
        "doc_short_vec",
        "doc_valid",
    ]
    for r in result[:3]:
        assert (r.ok, r.reason, r.chunks_written, r.chunks_deleted) == (
            False,
            "invalid_chunk",
            0,
            0,
        )
    assert result[3] == DocWriteResult(
        doc_id="doc_valid", ok=True, chunks_written=2, chunks_deleted=0, reason=None
    )
    assert sorted(await env.db["contact_chunks"].distinct("doc_id")) == ["doc_valid"]


async def test_s03_ac19_bulk_write_error_maps_to_doc_id(env: Env) -> None:
    await env.db.command(
        "collMod",
        "contact_chunks",
        validator={"$jsonSchema": {"properties": {"doc_id": {"not": {"enum": ["doc_bad"]}}}}},
        validationLevel="strict",
        validationAction="error",
    )
    store = MongoIngestStore(env.db, embed_dims=DIMS)
    result = await store.write_document_chunks([_doc("doc_bad", 2), _doc("doc_good", 3)])
    assert result[0].doc_id == "doc_bad"
    assert (result[0].ok, result[0].reason) == (False, "write_error")
    assert result[0].chunks_written == 0
    assert result[1] == DocWriteResult(
        doc_id="doc_good", ok=True, chunks_written=3, chunks_deleted=0, reason=None
    )
    assert await env.db["contact_chunks"].count_documents({"doc_id": "doc_bad"}) == 0
    assert await env.db["contact_chunks"].count_documents({"doc_id": "doc_good"}) == 3


# ---------------------------------------------------------------- S03-AC-20


async def test_s03_ac20_state_round_trip_by_key(env: Env) -> None:
    store = MongoIngestStore(env.db, embed_dims=DIMS)
    assert await store.get_watermarks() == {}
    assert await store.latest_run_id() is None

    states = [
        DocState(doc_id="d1", tenant_id="brk_001", content_hash="h1", last_run_id="run-000001"),
        DocState(doc_id="d2", tenant_id="brk_002", content_hash="h2", last_run_id="run-000001"),
    ]
    await store.commit_doc_states(states)
    got = await store.get_doc_states(["d1", "d2", "unknown"])
    assert got == {"d1": states[0], "d2": states[1]}
    updated = DocState(doc_id="d1", tenant_id="brk_001", content_hash="h9", last_run_id="run-2")
    await store.commit_doc_states([updated])
    assert (await store.get_doc_states(["d1"]))["d1"] == updated

    w1 = datetime(2026, 5, 31, 23, 0, tzinfo=UTC)
    w2 = datetime(2026, 6, 1, 10, 30, 15, tzinfo=UTC)
    await store.set_watermark("showing_notes", w1, "run-000001")
    await store.set_watermark("email_log", w2, "run-000001")
    marks = await store.get_watermarks()
    assert marks == {"showing_notes": w1, "email_log": w2}
    assert "call_summaries" not in marks
    raw = await env.db["ingest_state"].find_one({"_id": "watermark:showing_notes"})
    assert raw is not None
    assert raw["kind"] == "watermark"
    assert raw["last_run_id"] == "run-000001"

    upper = datetime(2026, 6, 1, 23, 59, 59, tzinfo=UTC)
    run1 = RunRecord(
        run_id="run-000001",
        retry_of=None,
        run_upper_bound=upper,
        windows={"showing_notes": SourceWindow(from_=None, to=upper)},
    )
    run2 = RunRecord(
        run_id="run-000002",
        retry_of="run-000001",
        run_upper_bound=upper,
        windows={
            "showing_notes": SourceWindow(from_=None, to=upper),
            "email_log": SourceWindow(from_=w2, to=upper),
        },
    )
    await store.record_run(run1)
    await store.record_run(run2)
    assert await store.get_run("run-000001") == run1
    assert await store.get_run("run-000002") == run2
    assert await store.get_run("run-999999") is None
    assert await store.latest_run_id() == "run-000002"
    stored_run = await env.db["ingest_state"].find_one({"_id": "run:run-000002"})
    assert stored_run is not None
    assert stored_run["windows"]["showing_notes"] == {"from": None, "to": upper}

    at = datetime(2026, 6, 1, 0, 0, 3, tzinfo=UTC)
    same = DeadLetterRecord(
        run_id="run-000002", stage="normalise", doc_id="d1", reason="invalid_csv_value", at=at
    )
    null_a = DeadLetterRecord(
        run_id="run-000002", stage="normalise", doc_id=None, reason="missing_id", at=at
    )
    await store.append_dead_letters([same, null_a])
    await store.append_dead_letters([same, null_a])
    assert await store.count_dead_letters("run-000002") == 3  # 1 keyed + 2 null-doc_id
    assert await store.count_dead_letters("run-000001") == 0
    keyed = await env.db["dead_letter"].find({"doc_id": "d1"}, {"_id": 0}).to_list()
    assert keyed == [
        {
            "run_id": "run-000002",
            "stage": "normalise",
            "doc_id": "d1",
            "reason": "invalid_csv_value",
            "at": at,
        }
    ]
    nulls = await env.db["dead_letter"].count_documents({"doc_id": None})
    assert nulls == 2


async def test_s03_ac20_iter_chunks_sorted_without_id(env: Env) -> None:
    store = MongoIngestStore(env.db, embed_dims=DIMS)
    await store.write_document_chunks([_doc("b_doc", 2), _doc("a_doc", 1)])
    chunks = [c async for c in store.iter_chunks()]
    assert [c.chunk_id for c in chunks] == ["a_doc:0", "b_doc:0", "b_doc:1"]
    assert chunks[0] == _chunk("a_doc", 0)


# ---------------------------------------------------------------- S03-AC-25


async def test_s03_ac25_foreign_model_found_nothing_written(env: Env) -> None:
    writer = MongoIngestStore(env.db, embed_dims=DIMS)
    await writer.write_document_chunks([_doc("doc_o", 2, model="text-embedding-3-small@512")])
    await env.db["ingest_state"].insert_one({"_id": "doc:doc_o", "kind": "doc", "doc_id": "doc_o"})
    before = await _snapshot(env.db)
    env.recorder.events.clear()
    store = MongoIngestStore(env.db, embed_dims=DIMS)
    assert await store.find_foreign_embedding_model("hashing-v1@512") == (
        "text-embedding-3-small@512"
    )
    assert not set(env.recorder.names()) & WRITE_COMMANDS
    assert await _snapshot(env.db) == before

    await env.db["contact_chunks"].delete_many({})
    raw = _chunk("doc_m", 0).model_dump()
    raw.pop("embedding_model")
    raw = {k: list(v) if isinstance(v, tuple) else v for k, v in raw.items()}
    raw["links"] = [dict(link) for link in raw["links"]]
    await env.db["contact_chunks"].insert_one(raw)
    assert await store.find_foreign_embedding_model("hashing-v1@512") == "<missing>"

    await env.db["contact_chunks"].update_one(
        {"chunk_id": "doc_m:0"}, {"$set": {"embedding_model": "evil\x1b[31m" + "x" * 300}}
    )
    shown = await store.find_foreign_embedding_model("hashing-v1@512")
    assert shown is not None
    assert "\x1b" not in shown
    assert len(shown) == 120


async def test_s03_ac25_empty_or_matching_passes(env: Env) -> None:
    store = MongoIngestStore(env.db, embed_dims=DIMS)
    assert await store.find_foreign_embedding_model("hashing-v1@512") is None  # empty
    await store.write_document_chunks([_doc("doc_h", 3)])
    before = await _snapshot(env.db)
    env.recorder.events.clear()
    assert await store.find_foreign_embedding_model("hashing-v1@512") is None
    assert not set(env.recorder.names()) & WRITE_COMMANDS
    assert await _snapshot(env.db) == before
