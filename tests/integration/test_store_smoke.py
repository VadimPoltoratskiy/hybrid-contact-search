"""SPEC-03 T7: smoke queries on the committed definitions (S03-AC-22..24).

The pipelines are local, explicit dicts (P04b owns ``pipelines.py``). Scope always sits inside
the index: ``compound.filter`` for ``$search`` and the ``$vectorSearch.filter`` ``$and``.
Results are sorted in Python by ``(-score, contact_id)`` because equal scores tie arbitrarily.
"""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.operations import SearchIndexModel

from contact_search.adapters.fake_models import HashingEmbedder, hashing_embed
from contact_search.adapters.mongo import indexes
from contact_search.adapters.mongo.client import create_client, wait_until_searchable
from contact_search.adapters.mongo.indexes import (
    apply_indexes,
    desired_definition,
    ensure_collections,
    load_definitions,
    wait_ready,
    wait_searchable,
)
from contact_search.adapters.mongo.ingest_store import MongoIngestStore
from contact_search.adapters.mongo.seed import seed_contacts
from contact_search.domain import geohash
from contact_search.domain.models import (
    ChunkDocument,
    DeadLetterRecord,
    DocState,
    DocumentChunks,
    RunRecord,
    SourceWindow,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

INDEX_DIR = Path(__file__).resolve().parents[2] / "indexes"
DIMS = 512
EMBED_MODEL = f"hashing-v1@{DIMS}"
T1, T2 = "brk_001", "brk_002"
NEAR = (30.31456, -97.81234)
NEAR_2 = (30.3121, -97.8055)  # about 0.7 km from NEAR
FAR = (30.31456, -97.81234 + 0.052)  # about 5 km east of NEAR
FAR_CELL = (30.40, -97.70)

Db = AsyncDatabase[dict[str, Any]]


def _contact_row(
    contact_id: str,
    tenant: str,
    agents: list[str],
    first: str,
    last: str,
    *,
    point: tuple[float, float] | None,
    zip_code: str,
    city: str,
    email: str | None = None,
    phone: str | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "contact_id": contact_id,
        "tenant_id": tenant,
        "agent_ids": agents,
        "first_name": first,
        "last_name": last,
        "zip": zip_code,
        "city": city,
    }
    if email:
        row["email"] = email
    if phone:
        row["phone"] = phone
    if point:
        row["address"] = {
            "street": "1 Fixture Way",
            "location": {"type": "Point", "coordinates": [point[1], point[0]]},
        }
    return row


CONTACT_ROWS = [
    _contact_row(
        "k_dana",
        T1,
        ["agt_101"],
        "Dana",
        "Pedersen",
        point=NEAR,
        zip_code="40712",
        city="Harrow Bay",
        email="Dana.Pedersen@Example.TEST",
        phone="(512) 555-0142",
    ),
    _contact_row(
        "k_mark",  # same tenant, other agent
        T1,
        ["agt_102"],
        "Mark",
        "Pedersen",
        point=NEAR,
        zip_code="40712",
        city="Harrow Bay",
        email="dana.pedersen@example.test",
        phone="+15125550142",
    ),
    _contact_row(
        "k_twin",  # cross-tenant twin of k_dana
        T2,
        ["agt_201"],
        "Dana",
        "Pedersen",
        point=NEAR,
        zip_code="40712",
        city="Harrow Bay",
        email="dana.pedersen@example.test",
        phone="+15125550142",
    ),
    _contact_row(
        "k_far",
        T1,
        ["agt_101"],
        "Olga",
        "Brandt",
        point=FAR,
        zip_code="40799",
        city="Far Point",
    ),
    _contact_row(
        "k_sam",
        T1,
        ["agt_101", "agt_102"],
        "Sam",
        "Quarry",
        point=NEAR_2,
        zip_code="40713",
        city="Old Mill",
    ),
    _contact_row(
        "k_lena",
        T1,
        ["agt_101"],
        "Lena",
        "Fischer",
        point=None,
        zip_code="40713",
        city="Old Mill",
    ),
]


@dataclass(frozen=True)
class SmokeQuery:
    name: str
    operator: dict[str, Any]
    expected: str


SMOKE_QUERIES = [
    SmokeQuery(
        "fuzzy_name",
        {
            "text": {
                "path": ["first_name", "last_name"],
                "query": "Pederzan",  # two substitutions in one term
                "fuzzy": {"maxEdits": 2},
            }
        },
        "k_dana",
    ),
    SmokeQuery(
        "email", {"equals": {"path": "email", "value": "dana.pedersen@example.test"}}, "k_dana"
    ),
    SmokeQuery("phone", {"equals": {"path": "phone", "value": "+15125550142"}}, "k_dana"),
    SmokeQuery("zip", {"equals": {"path": "zip", "value": "40712"}}, "k_dana"),
    SmokeQuery("city", {"equals": {"path": "city", "value": "Harrow Bay"}}, "k_dana"),
    SmokeQuery(
        "geo_within",
        {
            "geoWithin": {
                "path": "address.location",
                "circle": {
                    "center": {"type": "Point", "coordinates": [NEAR[1], NEAR[0]]},
                    "radius": 2000,
                },
            }
        },
        "k_dana",
    ),
]

# (doc_id, tenant, agents, features, point, event_date, text)
CHUNK_SPECS: list[tuple[str, str, list[str], list[str], tuple[float, float], str, str]] = [
    ("sn:01", T1, ["agt_101"], ["pool"], NEAR, "2026-04-10", "pool needs work near the lake"),
    ("sn:02", T1, ["agt_101"], ["pool", "garage"], NEAR_2, "2026-03-15", "pool and garage"),
    ("sn:03", T1, ["agt_102"], ["pool"], NEAR, "2026-04-01", "pool seen by agent two"),
    ("sn:04", T1, ["agt_101"], ["garage"], NEAR, "2026-04-20", "double garage only"),
    ("sn:05", T1, ["agt_101"], ["pool"], FAR_CELL, "2026-04-05", "pool far from the lake"),
    ("sn:06", T1, ["agt_101"], ["pool"], NEAR, "2025-04-10", "pool a year earlier"),
    ("sn:07", T2, ["agt_201"], ["pool"], NEAR, "2026-04-10", "other tenant pool"),
    ("sn:08", T2, ["agt_201"], ["garden"], NEAR, "2026-04-12", "other tenant garden"),
    ("sn:09", T1, ["agt_102"], ["deck"], FAR_CELL, "2026-05-01", "deck far away"),
    ("sn:10", T1, ["agt_101"], [], NEAR, "2026-04-11", "no listed features"),
    ("sn:11", T2, ["agt_201"], ["pool"], FAR_CELL, "2026-03-03", "other tenant far pool"),
    ("sn:12", T1, ["agt_101", "agt_102"], ["pool"], NEAR_2, "2026-04-30", "shared pool note"),
    ("sn:13", T1, ["agt_101"], ["pool"], FAR, "2026-04-15", "pool five km east"),
    ("sn:14", T1, ["agt_101"], ["pool", "deck"], NEAR, "2026-02-28", "pool before window"),
    ("sn:15", T2, ["agt_201"], ["deck"], FAR, "2026-04-02", "other tenant deck"),
    ("sn:16", T1, ["agt_101"], ["pool"], NEAR, "2026-03-01", "pool on window start"),
]
D1 = datetime(2026, 3, 1, tzinfo=UTC)
D2 = datetime(2026, 4, 30, tzinfo=UTC)


def _day(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def _chunk_docs() -> list[DocumentChunks]:
    out: list[DocumentChunks] = []
    for doc_id, tenant, agents, features, (lat, lng), day, text in CHUNK_SPECS:
        g6 = geohash.encode(lat, lng, 6)
        chunk = ChunkDocument(
            chunk_id=f"{doc_id}:0",
            doc_id=doc_id,
            ordinal=0,
            tenant_id=tenant,
            agent_ids=tuple(agents),
            source="showing_notes",
            event_date=_day(day),
            text=text,
            geohash6=g6,
            geohash5=g6[:5],
            features=tuple(features),
            embedding=tuple(hashing_embed(text, DIMS)),
            embedding_model=EMBED_MODEL,
        )
        out.append(DocumentChunks(doc_id=doc_id, tenant_id=tenant, chunks=(chunk,)))
    return out


def _write_contacts(path: Path) -> Path:
    path.write_text("\n".join(json.dumps(r) for r in CONTACT_ROWS) + "\n", encoding="utf-8")
    return path


async def _apply_and_wait(db: Db, base: dict[str, dict[str, Any]]) -> None:
    await ensure_collections(db)
    await apply_indexes(db, base, dims=DIMS, db_name=db.name)
    for coll, name, _kind in indexes.MANAGED_SEARCH_INDEXES:
        desired = desired_definition(name, base[name], dims=DIMS)
        await wait_ready(db[coll], name, desired=desired, poll_s=0.25)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def smoke_db(
    atlas_uri: str, atlas_module_db_name: str, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[Db]:
    client = create_client(atlas_uri)
    db = client[atlas_module_db_name]
    try:
        await _apply_and_wait(db, load_definitions(INDEX_DIR))
        await seed_contacts(db, _write_contacts(tmp_path_factory.mktemp("smoke") / "c.jsonl"))
        results = await MongoIngestStore(db, embed_dims=DIMS).write_document_chunks(_chunk_docs())
        assert all(r.ok for r in results)
        await wait_searchable(db, dims=DIMS)
        yield db
    finally:
        await client.close()


def _scope(tenant: str, agents: list[str]) -> list[dict[str, Any]]:
    return [
        {"equals": {"path": "tenant_id", "value": tenant}},
        {"in": {"path": "agent_ids", "value": agents}},
    ]


async def _lexical(
    db: Db, operator: dict[str, Any], scope: list[dict[str, Any]] | None
) -> list[dict[str, Any]]:
    compound: dict[str, Any] = {"must": [operator]}
    if scope:
        compound["filter"] = scope
    pipeline = [
        {"$search": {"index": "contacts_search", "compound": compound}},
        {"$limit": 50},
        {
            "$project": {
                "_id": 0,
                "contact_id": 1,
                "tenant_id": 1,
                "agent_ids": 1,
                "score": {"$meta": "searchScore"},
            }
        },
    ]
    docs = await (await db["contacts"].aggregate(pipeline)).to_list()
    return sorted(docs, key=lambda d: (-d["score"], d["contact_id"]))


def _ids(docs: list[dict[str, Any]]) -> list[str]:
    return [d["contact_id"] for d in docs]


# ---------------------------------------------------------------- S03-AC-22


@pytest.mark.parametrize("query", SMOKE_QUERIES, ids=[q.name for q in SMOKE_QUERIES])
async def test_s03_ac22_six_smoke_queries_hit(smoke_db: Db, query: SmokeQuery) -> None:
    hits = await _lexical(smoke_db, query.operator, _scope(T1, ["agt_101"]))
    assert query.expected in _ids(hits)
    if query.name == "geo_within":
        assert "k_far" not in _ids(hits)  # about 5 km away
        assert "k_sam" in _ids(hits)  # about 0.7 km away
        unscoped = await _lexical(smoke_db, query.operator, None)
        assert "k_far" not in _ids(unscoped)
    for hit in hits:
        assert isinstance(hit["score"], float)


# ---------------------------------------------------------------- S03-AC-23


def _expected_vector_ids(cells9: list[str]) -> set[str]:
    out: set[str] = set()
    for doc_id, tenant, agents, features, (lat, lng), day, _text in CHUNK_SPECS:
        if tenant != T1 or "agt_101" not in agents or "pool" not in features:
            continue
        if geohash.encode(lat, lng, 6) not in cells9:
            continue
        if not D1 <= _day(day) <= D2:
            continue
        out.add(f"{doc_id}:0")
    return out


async def test_s03_ac23_vector_combined_filter_exact_ids(smoke_db: Db) -> None:
    g6 = geohash.encode(NEAR[0], NEAR[1], 6)
    cells9 = [g6, *geohash.neighbours(g6)]
    expected = _expected_vector_ids(cells9)
    assert len(expected) >= 3  # sn:01, sn:02 (or a neighbour cell), sn:12, sn:16
    query_vector = await HashingEmbedder(DIMS).embed_query("pool")
    pipeline = [
        {
            "$vectorSearch": {
                "index": "contact_chunks_vec",
                "path": "embedding",
                "queryVector": query_vector,
                "exact": True,  # supported on the pinned tag (ADR-008)
                "limit": 50,
                "filter": {
                    "$and": [
                        {"tenant_id": {"$eq": T1}},
                        {"agent_ids": {"$in": ["agt_101"]}},
                        {"geohash6": {"$in": cells9}},
                        {"features": {"$in": ["pool"]}},
                        {"event_date": {"$gte": D1, "$lte": D2}},
                    ]
                },
            }
        },
        {"$project": {"_id": 0, "chunk_id": 1, "score": {"$meta": "vectorSearchScore"}}},
    ]
    hits = await (await smoke_db["contact_chunks"].aggregate(pipeline)).to_list()
    assert {h["chunk_id"] for h in hits} == expected


async def test_s03_ac23_lexical_scope_inside_compound_filter(smoke_db: Db) -> None:
    excluded_somewhere = set()
    for query in SMOKE_QUERIES:
        scoped = await _lexical(smoke_db, query.operator, _scope(T1, ["agt_101"]))
        unscoped = await _lexical(smoke_db, query.operator, None)
        for hit in scoped:
            assert hit["tenant_id"] == T1, query.name
            assert "agt_101" in hit["agent_ids"], query.name
        assert "k_twin" not in _ids(scoped), query.name
        assert "k_mark" not in _ids(scoped), query.name
        excluded_somewhere |= set(_ids(unscoped)) - set(_ids(scoped))
    # The exclusion is real: without scope, the twin and the other agent's contact match.
    assert {"k_twin", "k_mark"} <= excluded_somewhere


# ---------------------------------------------------------------- S03-AC-24


async def _measure(db: Db) -> tuple[dict[str, Any], list[list[str]]]:
    listed = await (await db["contacts"].list_search_indexes("contacts_search")).to_list()
    definition = listed[0]["latestDefinition"]
    lists = [_ids(await _lexical(db, q.operator, _scope(T1, ["agt_101"]))) for q in SMOKE_QUERIES]
    return definition, lists


async def test_s03_ac24_expand_leaves_lexical_unchanged(
    atlas_uri: str, atlas_db_name: Any, tmp_path: Path
) -> None:
    client = create_client(atlas_uri)
    db = client[atlas_db_name()]
    try:
        base = load_definitions(INDEX_DIR)
        await ensure_collections(db)
        search_def = desired_definition("contacts_search", base["contacts_search"], dims=DIMS)
        await db["contacts"].create_search_index(
            SearchIndexModel(definition=search_def, name="contacts_search", type="search")
        )
        await wait_ready(db["contacts"], "contacts_search", desired=search_def, poll_s=0.25)
        await seed_contacts(db, _write_contacts(tmp_path / "contacts.jsonl"))
        for tenant in (T1, T2):
            await wait_until_searchable(
                db["contacts"],
                kind="search",
                index="contacts_search",
                tenant_id=tenant,
                expected=await db["contacts"].count_documents({"tenant_id": tenant}),
            )
        before = await _measure(db)
        assert all(before[1])  # every smoke query hits before the expand step

        # Expand: create the vector index, then change it (drop and recreate) and wait.
        first = await apply_indexes(db, base, dims=DIMS, db_name=db.name)
        assert first == [
            ("contacts", "contacts_search", "unchanged"),
            ("contact_chunks", "contact_chunks_vec", "created"),
        ]
        await wait_ready(db["contact_chunks"], "contact_chunks_vec", poll_s=0.25)
        changed = json.loads(json.dumps(base))
        changed["contact_chunks_vec"]["fields"].append({"type": "filter", "path": "beds"})
        second = await apply_indexes(db, changed, dims=DIMS, db_name=db.name)
        assert second[1] == ("contact_chunks", "contact_chunks_vec", "updated")
        assert second[0] == ("contacts", "contacts_search", "unchanged")
        vec_desired = desired_definition(
            "contact_chunks_vec", changed["contact_chunks_vec"], dims=DIMS
        )
        await wait_ready(db["contact_chunks"], "contact_chunks_vec", desired=vec_desired)

        store = MongoIngestStore(db, embed_dims=DIMS)
        assert all(r.ok for r in await store.write_document_chunks(_chunk_docs()))
        run_at = datetime(2026, 6, 1, 23, 59, 59, tzinfo=UTC)
        await store.commit_doc_states(
            [DocState(doc_id="sn:01", tenant_id=T1, content_hash="h", last_run_id="run-000001")]
        )
        await store.set_watermark("showing_notes", run_at, "run-000001")
        await store.record_run(
            RunRecord(
                run_id="run-000001",
                retry_of=None,
                run_upper_bound=run_at,
                windows={"showing_notes": SourceWindow(from_=None, to=run_at)},
            )
        )
        await store.append_dead_letters(
            [
                DeadLetterRecord(
                    run_id="run-000001",
                    stage="normalise",
                    doc_id="sn:99",
                    reason="invalid_csv_value",
                    at=run_at,
                )
            ]
        )
        await wait_searchable(db, dims=DIMS)

        after = await _measure(db)
        assert after[0] == before[0]
        assert after[1] == before[1]
    finally:
        await client.close()
