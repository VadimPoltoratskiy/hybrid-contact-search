"""S00-AC-5: Atlas capability test against the pinned atlas-local (A.6 gate for ADR-008).

Uses a throwaway database, its own inline index definitions (never ``indexes/*.json``) and
``wait_until_searchable`` instead of sleeping for mongot lag. Every ``[verify P00]`` observation
is recorded with ``record_property`` and printed as a ``VERIFY <name>: <json>`` line, so
``pytest -rA`` shows it in the summary.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from pymongo import AsyncMongoClient
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import AutoReconnect, OperationFailure
from pymongo.operations import SearchIndexModel

from contact_search.adapters.fake_models import hashing_embed
from contact_search.adapters.mongo.client import (
    count_searchable,
    create_client,
    ensure_collection,
    ping,
    wait_until_searchable,
)
from contact_search.domain.geohash import cell_and_neighbours, encode

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

REPO_ROOT = Path(__file__).resolve().parents[2]
DIMS = 64
VEC_INDEX = "caps_vec"
SEARCH_INDEX = "caps_search"
TENANT_A, TENANT_B = "brk_A", "brk_B"
NEAR = (30.31456, -97.81234)
NEAR_2 = (30.3121, -97.8055)  # about 0.7 km from NEAR
FAR = (30.31456, -97.81234 + 0.052)  # about 5 km east of NEAR
FAR_CELL = (30.40, -97.70)

# Mongot-still-starting failures retried by the module fixture (fed to P03, PLAN-SPEC-03 R11).
STARTUP_RETRIES: list[dict[str, Any]] = []
TIMINGS: dict[str, float] = {}


def _verify(record_property: Callable[[str, object], None], name: str, value: object) -> None:
    record_property(name, value)
    print(f"VERIFY {name}: {json.dumps(value, default=str, sort_keys=True)}")


def _dt(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(tzinfo=UTC)


# (chunk_id, tenant, agents, features, point, event_date, text)
CHUNK_SPECS: list[tuple[str, str, list[str], list[str], tuple[float, float], str, str]] = [
    ("c01", TENANT_A, ["agt_1"], ["pool"], NEAR, "2026-04-10", "pool needs work near the lake"),
    ("c02", TENANT_A, ["agt_1"], ["pool", "garage"], NEAR, "2026-03-15", "pool and a garage"),
    ("c03", TENANT_A, ["agt_2"], ["pool"], NEAR, "2026-04-01", "pool seen by agent two"),
    ("c04", TENANT_A, ["agt_1"], ["garage"], NEAR, "2026-04-20", "double garage only"),
    ("c05", TENANT_A, ["agt_1"], ["pool"], FAR_CELL, "2026-04-05", "pool far from the lake"),
    ("c06", TENANT_A, ["agt_1"], ["pool"], NEAR, "2025-04-10", "pool a year earlier"),
    ("c07", TENANT_B, ["agt_3"], ["pool"], NEAR, "2026-04-10", "other tenant pool"),
    ("c08", TENANT_B, ["agt_3"], ["garden"], NEAR, "2026-04-12", "other tenant garden"),
    ("c09", TENANT_A, ["agt_2"], ["deck"], FAR_CELL, "2026-05-01", "deck far away"),
    ("c10", TENANT_A, ["agt_1"], [], NEAR, "2026-04-11", "no listed features"),
    ("c11", TENANT_B, ["agt_3"], ["pool"], FAR_CELL, "2026-03-03", "other tenant far pool"),
    ("c12", TENANT_A, ["agt_1", "agt_2"], ["pool"], NEAR_2, "2026-05-30", "shared pool note"),
]


def _chunk_doc(
    spec: tuple[str, str, list[str], list[str], tuple[float, float], str, str],
) -> dict[str, Any]:
    chunk_id, tenant, agents, features, (lat, lng), day, text = spec
    return {
        "chunk_id": chunk_id,
        "tenant_id": tenant,
        "agent_ids": agents,
        "features": features,
        "geohash6": encode(lat, lng, 6),
        "event_date": _dt(day),
        "text": text,
        "embedding": hashing_embed(text, DIMS),
    }


def _contact(
    contact_id: str,
    tenant: str,
    agents: list[str],
    first: str,
    last: str,
    email: str | None,
    phone: str | None,
    point: tuple[float, float] | None,
) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "contact_id": contact_id,
        "tenant_id": tenant,
        "agent_ids": agents,
        "first_name": first,
        "last_name": last,
    }
    if email:
        doc["email"] = email
    if phone:
        doc["phone"] = phone
    if point:
        doc["address"] = {"location": {"type": "Point", "coordinates": [point[1], point[0]]}}
    return doc


CONTACTS = [
    _contact(
        "k1",
        TENANT_A,
        ["agt_1"],
        "Dana",
        "Pedersen",
        "dana.pedersen@example.com",
        "+15125550142",
        NEAR,
    ),
    _contact("k2", TENANT_A, ["agt_2"], "Mark", "Pedersen", None, "+15125550143", NEAR),
    _contact(
        "k3", TENANT_B, ["agt_3"], "Dana", "Pedersen", "dana.pedersen@example.com", None, NEAR
    ),
    _contact("k4", TENANT_A, ["agt_1"], "Olga", "Brandt", "olga@example.com", None, FAR),
    _contact("k5", TENANT_A, ["agt_1"], "Sam", "Quarry", None, None, NEAR_2),
    _contact("k6", TENANT_A, ["agt_1"], "Lena", "Fischer", None, None, None),
]

VEC_DEFINITION: dict[str, Any] = {
    "fields": [
        {"type": "vector", "path": "embedding", "numDimensions": DIMS, "similarity": "cosine"},
        {"type": "filter", "path": "tenant_id"},
        {"type": "filter", "path": "agent_ids"},
        {"type": "filter", "path": "features"},
        {"type": "filter", "path": "geohash6"},
        {"type": "filter", "path": "event_date"},
    ]
}
SEARCH_DEFINITION: dict[str, Any] = {
    "mappings": {
        "dynamic": False,
        "fields": {
            "first_name": {"type": "string"},
            "last_name": {"type": "string"},
            "email": {"type": "token", "normalizer": "lowercase"},
            "phone": {"type": "token"},
            "tenant_id": {"type": "token"},
            "agent_ids": {"type": "token"},
            "address": {"type": "document", "fields": {"location": {"type": "geo"}}},
        },
    }
}


@dataclass
class Atlas:
    client: AsyncMongoClient[dict[str, Any]]
    db: AsyncDatabase[dict[str, Any]]
    chunks: AsyncCollection[dict[str, Any]]
    contacts: AsyncCollection[dict[str, Any]]
    statuses: dict[str, list[str]] = field(default_factory=dict)


async def _retry_startup(call: Callable[[], Awaitable[Any]], *, timeout_s: float = 30) -> Any:
    deadline = time.monotonic() + timeout_s
    delay = 0.5
    while True:
        try:
            return await call()
        except (AutoReconnect, OperationFailure) as exc:
            if isinstance(exc, OperationFailure):
                details = exc.details or {}
                STARTUP_RETRIES.append(
                    {
                        "code": exc.code,
                        "codeName": details.get("codeName"),
                        "message": str(details.get("errmsg", exc))[:120],
                    }
                )
            if time.monotonic() + delay > deadline:
                raise
            await asyncio.sleep(delay)
            delay = min(delay * 2, 4.0)


async def _index_doc(coll: AsyncCollection[dict[str, Any]], name: str) -> dict[str, Any] | None:
    docs = await (await coll.list_search_indexes(name)).to_list()
    return docs[0] if docs else None


async def _wait_ready(
    coll: AsyncCollection[dict[str, Any]],
    name: str,
    *,
    until: Callable[[dict[str, Any]], bool] = lambda d: True,
    timeout_s: float = 120,
) -> list[str]:
    """Poll the index until READY and queryable (and ``until``); return the statuses seen."""
    seen: list[str] = []
    deadline = time.monotonic() + timeout_s
    while True:
        doc = await _index_doc(coll, name)
        if doc is not None:
            status = f"{doc.get('status')}/queryable={doc.get('queryable')}"
            if not seen or seen[-1] != status:
                seen.append(status)
            if doc.get("status") == "FAILED":
                raise AssertionError(f"index {name} FAILED: {doc.get('message')}")
            if doc.get("status") == "READY" and doc.get("queryable") is True and until(doc):
                return seen
        if time.monotonic() > deadline:
            raise AssertionError(f"index {name} not READY after {timeout_s}s: {seen}")
        await asyncio.sleep(0.5)


def _field_paths(doc: dict[str, Any]) -> list[str]:
    return [f["path"] for f in doc["latestDefinition"]["fields"]]


async def _drop_recreate_vector(
    coll: AsyncCollection[dict[str, Any]], name: str, definition: dict[str, Any]
) -> dict[str, Any]:
    """ADR-008 rule for a vectorSearch definition change: drop, wait until gone, recreate.

    Raises on any server error or timeout; returns the timings and statuses observed.
    """
    start = time.monotonic()
    await coll.drop_search_index(name)
    deadline = time.monotonic() + 120
    while await _index_doc(coll, name) is not None:
        if time.monotonic() > deadline:
            raise AssertionError(f"index {name} still listed 120 s after drop")
        await asyncio.sleep(0.5)
    gone_s = round(time.monotonic() - start, 2)
    await coll.create_search_index(
        SearchIndexModel(definition=definition, name=name, type="vectorSearch")
    )
    wanted = [f["path"] for f in definition["fields"]]
    statuses = await _wait_ready(coll, name, until=lambda d: _field_paths(d) == wanted)
    return {
        "gone_after_drop_s": gone_s,
        "statuses_after_create": statuses,
        "ready_s": round(time.monotonic() - start, 2),
    }


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def atlas(atlas_uri: str, atlas_module_db_name: str) -> AsyncIterator[Atlas]:
    client = create_client(atlas_uri)
    db = client[atlas_module_db_name]
    await ensure_collection(db, "contact_chunks")
    await ensure_collection(db, "contacts")
    await ensure_collection(db, "contacts")  # idempotent
    chunks, contacts = db["contact_chunks"], db["contacts"]
    await chunks.insert_many([_chunk_doc(s) for s in CHUNK_SPECS])
    await contacts.insert_many([dict(c) for c in CONTACTS])

    start = time.monotonic()
    await _retry_startup(
        lambda: chunks.create_search_index(
            SearchIndexModel(definition=VEC_DEFINITION, name=VEC_INDEX, type="vectorSearch")
        )
    )
    await contacts.create_search_index(
        SearchIndexModel(definition=SEARCH_DEFINITION, name=SEARCH_INDEX, type="search")
    )
    state = Atlas(client=client, db=db, chunks=chunks, contacts=contacts)
    state.statuses[VEC_INDEX] = await _wait_ready(chunks, VEC_INDEX)
    TIMINGS["vector_index_ready_s"] = round(time.monotonic() - start, 2)
    state.statuses[SEARCH_INDEX] = await _wait_ready(contacts, SEARCH_INDEX)
    TIMINGS["search_index_ready_s"] = round(time.monotonic() - start, 2)

    for tenant in (TENANT_A, TENANT_B):
        n_chunks = sum(1 for s in CHUNK_SPECS if s[1] == tenant)
        n_contacts = sum(1 for c in CONTACTS if c["tenant_id"] == tenant)
        await wait_until_searchable(
            chunks,
            kind="vectorSearch",
            index=VEC_INDEX,
            tenant_id=tenant,
            expected=n_chunks,
            dims=DIMS,
        )
        await wait_until_searchable(
            contacts, kind="search", index=SEARCH_INDEX, tenant_id=tenant, expected=n_contacts
        )
    TIMINGS["searchable_s"] = round(time.monotonic() - start, 2)
    try:
        yield state
    finally:
        await client.close()


def _scope_filter(tenant: str, agents: list[str]) -> list[dict[str, Any]]:
    return [
        {"equals": {"path": "tenant_id", "value": tenant}},
        {"in": {"path": "agent_ids", "value": agents}},
    ]


async def _search_ids(
    coll: AsyncCollection[dict[str, Any]], compound: dict[str, Any], *, limit: int = 50
) -> list[str]:
    pipeline = [
        {"$search": {"index": SEARCH_INDEX, "compound": compound}},
        {"$limit": limit},
        {"$project": {"_id": 0, "contact_id": 1}},
    ]
    return [d["contact_id"] for d in await (await coll.aggregate(pipeline)).to_list()]


# ---------------------------------------------------------------- A.6.1


async def test_s00_ac5_direct_connection_ping(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    await ping(atlas.client)
    info = await atlas.client.admin.command("buildInfo")
    assert str(info["version"]).startswith("8.0")
    _verify(record_property, "server_version", info["version"])
    _verify(record_property, "index_timings", TIMINGS)


# ---------------------------------------------------------------- A.6.2 / index lifecycle


async def test_s00_ac5_vector_index_with_filter_fields_queryable(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    doc = await _index_doc(atlas.chunks, VEC_INDEX)
    assert doc is not None
    assert doc["queryable"] is True
    assert doc["status"] == "READY"
    assert doc.get("type") == "vectorSearch"
    paths = {f["path"] for f in doc["latestDefinition"]["fields"] if f["type"] == "filter"}
    assert paths == {"tenant_id", "agent_ids", "features", "geohash6", "event_date"}
    _verify(record_property, "vector_index_create_statuses", atlas.statuses[VEC_INDEX])


async def test_s00_ac5_search_index_queryable(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    doc = await _index_doc(atlas.contacts, SEARCH_INDEX)
    assert doc is not None
    assert doc["queryable"] is True
    assert doc["status"] == "READY"
    assert doc["latestDefinition"]["mappings"]["dynamic"] is False
    _verify(record_property, "search_index_create_statuses", atlas.statuses[SEARCH_INDEX])
    _verify(record_property, "search_index_doc_keys", sorted(doc))


async def test_s00_ac5_create_on_missing_collection(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    missing = atlas.db["never_created"]
    observation: dict[str, Any]
    try:
        name = await missing.create_search_index(
            SearchIndexModel(definition={"mappings": {"dynamic": True}}, name="probe")
        )
        names = await atlas.db.list_collection_names()
        observation = {
            "fails": False,
            "returned": name,
            "collection_created": "never_created" in names,
        }
    except OperationFailure as exc:
        observation = {
            "fails": True,
            "code": exc.code,
            "codeName": (exc.details or {}).get("codeName"),
            "message": str(exc)[:120],
        }
    _verify(record_property, "create_index_on_missing_collection", observation)


async def test_s00_ac5_update_definition_reaches_ready(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    coll = atlas.db["update_probe"]
    await ensure_collection(atlas.db, "update_probe")
    await coll.insert_one(
        {"tenant_id": "brk_U", "intent": "seller", "embedding": hashing_embed("probe", DIMS)}
    )

    # type="search": update in place, then observe the transitions to READY.
    search_base = {"mappings": {"dynamic": False, "fields": {"tenant_id": {"type": "token"}}}}
    await coll.create_search_index(SearchIndexModel(definition=search_base, name="upd_search"))
    await _wait_ready(coll, "upd_search")
    search_new = {
        "mappings": {
            "dynamic": False,
            "fields": {"tenant_id": {"type": "token"}, "intent": {"type": "token"}},
        }
    }
    await coll.update_search_index("upd_search", search_new)
    search_statuses = await _wait_ready(
        coll,
        "upd_search",
        until=lambda d: "intent" in d["latestDefinition"]["mappings"]["fields"],
    )
    _verify(record_property, "search_update_status_transitions", search_statuses)


VEC_BASE: dict[str, Any] = {
    "fields": [VEC_DEFINITION["fields"][0], {"type": "filter", "path": "tenant_id"}]
}
VEC_WITH_INTENT: dict[str, Any] = {
    "fields": [*VEC_BASE["fields"], {"type": "filter", "path": "intent"}]
}


async def _vec_probe_collection(
    db: AsyncDatabase[dict[str, Any]], coll_name: str, index: str
) -> AsyncCollection[dict[str, Any]]:
    """A collection with two ``brk_U`` docs and a READY ``VEC_BASE`` index named ``index``."""
    await ensure_collection(db, coll_name)
    coll = db[coll_name]
    await coll.insert_many(
        [
            {
                "doc": "u1",
                "tenant_id": "brk_U",
                "intent": "seller",
                "embedding": hashing_embed("seller probe", DIMS),
            },
            {
                "doc": "u2",
                "tenant_id": "brk_U",
                "intent": "buyer",
                "embedding": hashing_embed("buyer probe", DIMS),
            },
        ]
    )
    await coll.create_search_index(
        SearchIndexModel(definition=VEC_BASE, name=index, type="vectorSearch")
    )
    await _wait_ready(coll, index)
    return coll


async def _intent_hits(coll: AsyncCollection[dict[str, Any]], index: str, intent: str) -> list[str]:
    pipeline = [
        {
            "$vectorSearch": {
                "index": index,
                "path": "embedding",
                "queryVector": hashing_embed("seller probe", DIMS),
                "numCandidates": 10,
                "limit": 10,
                "filter": {"$and": [{"tenant_id": {"$eq": "brk_U"}}, {"intent": {"$eq": intent}}]},
            }
        },
        {"$project": {"_id": 0, "doc": 1}},
    ]
    return [d["doc"] for d in await (await coll.aggregate(pipeline)).to_list()]


async def test_s00_ac5_vector_drop_recreate_reaches_ready(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    """ADR-008 decision update: a vector definition change is applied by drop + recreate."""
    coll = await _vec_probe_collection(atlas.db, "vec_recreate_probe", "recreate_vec")

    # Before the change, `intent` is not a filter field, so filtering on it is rejected.
    with pytest.raises(OperationFailure) as before:
        await _intent_hits(coll, "recreate_vec", "seller")
    _verify(
        record_property,
        "vector_filter_on_unindexed_field_error",
        {"code": before.value.code, "message": str(before.value)[:160]},
    )

    observation = await _drop_recreate_vector(coll, "recreate_vec", VEC_WITH_INTENT)
    doc = await _index_doc(coll, "recreate_vec")
    assert doc is not None
    assert doc["status"] == "READY"
    assert doc["queryable"] is True
    assert doc.get("type") == "vectorSearch"
    assert _field_paths(doc) == ["embedding", "tenant_id", "intent"]
    vector_field = next(f for f in doc["latestDefinition"]["fields"] if f["type"] == "vector")
    assert vector_field["numDimensions"] == DIMS

    # The recreated index rebuilds from the collection; the new filter field is queryable.
    await wait_until_searchable(
        coll, kind="vectorSearch", index="recreate_vec", tenant_id="brk_U", expected=2, dims=DIMS
    )
    assert await _intent_hits(coll, "recreate_vec", "seller") == ["u1"]
    assert await _intent_hits(coll, "recreate_vec", "buyer") == ["u2"]
    assert await _intent_hits(coll, "recreate_vec", "renter") == []

    _verify(record_property, "vector_drop_recreate", observation)
    _verify(record_property, "latest_definition_shape", doc["latestDefinition"])
    _verify(
        record_property,
        "index_doc_shape",
        {k: (v if k != "latestDefinition" else "...") for k, v in doc.items()},
    )
    _verify(record_property, "num_dimensions_location", "latestDefinition.fields[type=vector]")


async def test_s00_ac5_vector_update_in_place_rejected(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    """Records the atlas-local gap behind the ADR-008 decision update.

    If a future pinned image accepts an in-place vectorSearch update, this test fails so
    ADR-008 and P03 ``apply_indexes`` can be revisited.
    """
    coll = await _vec_probe_collection(atlas.db, "vec_update_probe", "upd_vec")
    with pytest.raises(OperationFailure) as rejected:
        await coll.update_search_index("upd_vec", VEC_WITH_INTENT)
    details = rejected.value.details or {}
    _verify(
        record_property,
        "vector_update_search_index_error",
        {
            "code": rejected.value.code,
            "codeName": details.get("codeName"),
            "errmsg": details.get("errmsg"),
        },
    )
    # The rejected update leaves the old index READY, queryable and unchanged.
    doc = await _index_doc(coll, "upd_vec")
    assert doc is not None
    assert doc["status"] == "READY"
    assert doc["queryable"] is True
    assert _field_paths(doc) == ["embedding", "tenant_id"]


# ---------------------------------------------------------------- A.6.3 vector filters


def _expected_vector_ids(
    tenant: str, agents: set[str], features: set[str], cells: set[str], lo: str, hi: str
) -> set[str]:
    out = set()
    for chunk_id, t, a, f, (lat, lng), day, _ in CHUNK_SPECS:
        if t != tenant or not agents & set(a) or not features & set(f):
            continue
        if encode(lat, lng, 6) not in cells or not lo <= day <= hi:
            continue
        out.add(chunk_id)
    return out


def _vector_filter(cells: list[str]) -> dict[str, Any]:
    return {
        "$and": [
            {"tenant_id": {"$eq": TENANT_A}},
            {"agent_ids": {"$in": ["agt_1"]}},
            {"features": {"$in": ["pool"]}},
            {"geohash6": {"$in": cells}},
            {"event_date": {"$gte": _dt("2026-03-01"), "$lte": _dt("2026-05-31")}},
        ]
    }


async def test_s00_ac5_vector_filter_in_array_date_range_and(atlas: Atlas) -> None:
    cells = list(cell_and_neighbours(encode(*NEAR, 6)))
    expected = _expected_vector_ids(
        TENANT_A, {"agt_1"}, {"pool"}, set(cells), "2026-03-01", "2026-05-31"
    )
    assert expected == {"c01", "c02", "c12"}
    pipeline = [
        {
            "$vectorSearch": {
                "index": VEC_INDEX,
                "path": "embedding",
                "queryVector": hashing_embed("pool near the lake", DIMS),
                "numCandidates": 100,
                "limit": 20,
                "filter": _vector_filter(cells),
            }
        },
        {"$project": {"_id": 0, "chunk_id": 1}},
    ]
    got = {d["chunk_id"] for d in await (await atlas.chunks.aggregate(pipeline)).to_list()}
    assert got == expected


async def test_s00_ac5_vector_exact_enn(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    cells = list(cell_and_neighbours(encode(*NEAR, 6)))
    pipeline = [
        {
            "$vectorSearch": {
                "index": VEC_INDEX,
                "path": "embedding",
                "queryVector": hashing_embed("pool near the lake", DIMS),
                "exact": True,
                "limit": 20,
                "filter": _vector_filter(cells),
            }
        },
        {"$project": {"_id": 0, "chunk_id": 1}},
    ]
    observation: dict[str, Any]
    try:
        docs = await (await atlas.chunks.aggregate(pipeline)).to_list()
        observation = {"supported": True, "ids": sorted(d["chunk_id"] for d in docs)}
        assert set(observation["ids"]) == {"c01", "c02", "c12"}
    except OperationFailure as exc:
        observation = {"supported": False, "code": exc.code, "message": str(exc)[:120]}
    _verify(record_property, "vector_exact_true", observation)


# ---------------------------------------------------------------- A.6.4 lexical


async def test_s00_ac5_search_scope_in_compound_filter(atlas: Atlas) -> None:
    should = [{"text": {"path": ["first_name", "last_name"], "query": "Pedersen"}}]
    scoped = {
        "should": should,
        "minimumShouldMatch": 1,
        "filter": _scope_filter(TENANT_A, ["agt_1"]),
    }
    assert await _search_ids(atlas.contacts, scoped) == ["k1"]
    assert await _search_ids(atlas.contacts, scoped, limit=1) == ["k1"]
    wide = {
        "should": should,
        "minimumShouldMatch": 1,
        "filter": _scope_filter(TENANT_A, ["agt_1", "agt_2"]),
    }
    assert set(await _search_ids(atlas.contacts, wide)) == {"k1", "k2"}
    other = {
        "should": should,
        "minimumShouldMatch": 1,
        "filter": _scope_filter(TENANT_B, ["agt_3"]),
    }
    assert await _search_ids(atlas.contacts, other) == ["k3"]


async def test_s00_ac5_geo_within_circle(atlas: Atlas) -> None:
    compound = {
        "should": [
            {
                "geoWithin": {
                    "path": "address.location",
                    "circle": {
                        "center": {"type": "Point", "coordinates": [NEAR[1], NEAR[0]]},
                        "radius": 2000,
                    },
                }
            }
        ],
        "minimumShouldMatch": 1,
        "filter": _scope_filter(TENANT_A, ["agt_1"]),
    }
    got = set(await _search_ids(atlas.contacts, compound))
    assert got == {"k1", "k5"}
    assert "k4" not in got


async def test_s00_ac5_fuzzy_text_two_edits(atlas: Atlas) -> None:
    compound = {
        "should": [
            {
                "text": {
                    "path": ["first_name", "last_name"],
                    "query": "Pedersn",
                    "fuzzy": {"maxEdits": 2},
                }
            }
        ],
        "minimumShouldMatch": 1,
        "filter": _scope_filter(TENANT_A, ["agt_1", "agt_2"]),
    }
    assert set(await _search_ids(atlas.contacts, compound)) == {"k1", "k2"}
    no_fuzzy = {**compound, "should": [{"text": {"path": "last_name", "query": "Pedersn"}}]}
    assert await _search_ids(atlas.contacts, no_fuzzy) == []


async def test_s00_ac5_min_should_match_excludes_filter_only(atlas: Atlas) -> None:
    scope = _scope_filter(TENANT_A, ["agt_1"])
    filter_only = set(await _search_ids(atlas.contacts, {"filter": scope}))
    assert {"k1", "k4", "k5", "k6"} <= filter_only
    with_should = {
        "should": [{"text": {"path": ["first_name", "last_name"], "query": "Pedersen"}}],
        "minimumShouldMatch": 1,
        "filter": scope,
    }
    assert await _search_ids(atlas.contacts, with_should) == ["k1"]


async def test_s00_ac5_email_token_lowercase_normalizer(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    scope = _scope_filter(TENANT_A, ["agt_1", "agt_2"])
    exact = {
        "should": [{"equals": {"path": "email", "value": "dana.pedersen@example.com"}}],
        "minimumShouldMatch": 1,
        "filter": scope,
    }
    assert await _search_ids(atlas.contacts, exact) == ["k1"]
    mixed = {
        **exact,
        "should": [{"equals": {"path": "email", "value": "Dana.Pedersen@Example.COM"}}],
    }
    phone = {
        **exact,
        "should": [{"equals": {"path": "phone", "value": "+15125550143"}}],
    }
    assert await _search_ids(atlas.contacts, phone) == ["k2"]
    _verify(
        record_property,
        "equals_mixed_case_on_lowercase_token",
        await _search_ids(atlas.contacts, mixed),
    )


async def test_s00_ac5_scores_numeric(atlas: Atlas) -> None:
    pipeline = [
        {
            "$search": {
                "index": SEARCH_INDEX,
                "compound": {
                    "should": [{"text": {"path": "last_name", "query": "Pedersen"}}],
                    "minimumShouldMatch": 1,
                    "filter": _scope_filter(TENANT_A, ["agt_1"]),
                },
            }
        },
        {"$project": {"_id": 0, "contact_id": 1, "score": {"$meta": "searchScore"}}},
    ]
    lexical = await (await atlas.contacts.aggregate(pipeline)).to_list()
    assert lexical
    assert all(isinstance(d["score"], float) for d in lexical)
    vector = [
        {
            "$vectorSearch": {
                "index": VEC_INDEX,
                "path": "embedding",
                "queryVector": hashing_embed("pool", DIMS),
                "numCandidates": 50,
                "limit": 5,
                "filter": {"tenant_id": {"$eq": TENANT_A}},
            }
        },
        {"$project": {"_id": 0, "chunk_id": 1, "score": {"$meta": "vectorSearchScore"}}},
    ]
    semantic = await (await atlas.chunks.aggregate(vector)).to_list()
    assert semantic
    assert all(isinstance(d["score"], float) for d in semantic)


# ---------------------------------------------------------------- A.6.5 mongot lag


async def test_s00_ac5_wait_until_searchable_insert_replace_delete(atlas: Atlas) -> None:
    w1, w2 = "brk_W1", "brk_W2"

    async def converge(tenant: str, n_chunks: int, n_contacts: int) -> None:
        await wait_until_searchable(
            atlas.chunks,
            kind="vectorSearch",
            index=VEC_INDEX,
            tenant_id=tenant,
            expected=n_chunks,
            dims=DIMS,
        )
        await wait_until_searchable(
            atlas.contacts,
            kind="search",
            index=SEARCH_INDEX,
            tenant_id=tenant,
            expected=n_contacts,
        )

    await atlas.chunks.insert_many(
        [
            {
                **_chunk_doc(("w1", w1, ["agt_9"], ["pool"], NEAR, "2026-04-01", "w one")),
            },
            {**_chunk_doc(("w2", w1, ["agt_9"], ["dock"], NEAR, "2026-04-02", "w two"))},
        ]
    )
    await atlas.contacts.insert_many(
        [
            _contact("kw1", w1, ["agt_9"], "Ada", "Winter", None, None, NEAR),
            _contact("kw2", w1, ["agt_9"], "Bo", "Winter", None, None, NEAR),
        ]
    )
    await converge(w1, 2, 2)

    moved = _chunk_doc(("w2", w2, ["agt_9"], ["dock"], NEAR, "2026-04-02", "w two moved"))
    await atlas.chunks.replace_one({"chunk_id": "w2"}, moved)
    await atlas.contacts.replace_one(
        {"contact_id": "kw2"}, _contact("kw2", w2, ["agt_9"], "Bo", "Winter", None, None, NEAR)
    )
    await converge(w1, 1, 1)
    await converge(w2, 1, 1)

    await atlas.chunks.delete_one({"chunk_id": "w2"})
    await atlas.contacts.delete_one({"contact_id": "kw2"})
    await converge(w2, 0, 0)

    for tenant in (w1, w2, TENANT_A, TENANT_B):
        assert await count_searchable(
            atlas.chunks, kind="vectorSearch", index=VEC_INDEX, tenant_id=tenant, dims=DIMS
        ) == await atlas.chunks.count_documents({"tenant_id": tenant})
        assert await count_searchable(
            atlas.contacts, kind="search", index=SEARCH_INDEX, tenant_id=tenant
        ) == await atlas.contacts.count_documents({"tenant_id": tenant})


async def test_s00_ac5_count_total_exact(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    pipeline = [
        {
            "$searchMeta": {
                "index": SEARCH_INDEX,
                "count": {"type": "total"},
                "equals": {"path": "tenant_id", "value": TENANT_A},
            }
        }
    ]
    meta = (await (await atlas.contacts.aggregate(pipeline)).to_list())[0]
    actual = await atlas.contacts.count_documents({"tenant_id": TENANT_A})
    _verify(record_property, "count_total_meta", {"meta": meta, "count_documents": actual})
    assert meta["count"]["total"] == actual
    assert "lowerBound" not in meta["count"]


async def test_s00_ac5_empty_in_list_behaviour(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    observation: dict[str, Any] = {}
    try:
        hits = await _search_ids(atlas.contacts, {"filter": _scope_filter(TENANT_A, [])})
        observation["search_in_empty"] = {"error": False, "hits": len(hits)}
    except OperationFailure as exc:
        observation["search_in_empty"] = {
            "error": True,
            "code": exc.code,
            "message": str(exc)[:120],
        }
    vector = [
        {
            "$vectorSearch": {
                "index": VEC_INDEX,
                "path": "embedding",
                "queryVector": hashing_embed("pool", DIMS),
                "numCandidates": 50,
                "limit": 10,
                "filter": {"$and": [{"tenant_id": {"$eq": TENANT_A}}, {"agent_ids": {"$in": []}}]},
            }
        }
    ]
    try:
        docs = await (await atlas.chunks.aggregate(vector)).to_list()
        observation["vector_in_empty"] = {"error": False, "hits": len(docs)}
    except OperationFailure as exc:
        observation["vector_in_empty"] = {
            "error": True,
            "code": exc.code,
            "message": str(exc)[:120],
        }
    _verify(record_property, "empty_in_list", observation)


async def test_s00_ac5_string_event_date_never_matches_range(atlas: Atlas) -> None:
    tenant = "brk_S"
    doc = _chunk_doc(("s1", tenant, ["agt_s"], ["pool"], NEAR, "2026-04-10", "string date"))
    doc["event_date"] = "2026-04-10"
    await atlas.chunks.insert_one(doc)
    await wait_until_searchable(
        atlas.chunks,
        kind="vectorSearch",
        index=VEC_INDEX,
        tenant_id=tenant,
        expected=1,
        dims=DIMS,
    )

    async def ids(extra: list[dict[str, Any]]) -> list[str]:
        pipeline = [
            {
                "$vectorSearch": {
                    "index": VEC_INDEX,
                    "path": "embedding",
                    "queryVector": hashing_embed("string date", DIMS),
                    "numCandidates": 50,
                    "limit": 10,
                    "filter": {"$and": [{"tenant_id": {"$eq": tenant}}, *extra]},
                }
            },
            {"$project": {"_id": 0, "chunk_id": 1}},
        ]
        return [d["chunk_id"] for d in await (await atlas.chunks.aggregate(pipeline)).to_list()]

    assert await ids([]) == ["s1"]
    date_range = {"event_date": {"$gte": _dt("2026-01-01"), "$lte": _dt("2026-12-31")}}
    assert await ids([date_range]) == []


async def test_s00_ac5_num_dimensions_readable(atlas: Atlas) -> None:
    doc = await _index_doc(atlas.chunks, VEC_INDEX)
    assert doc is not None
    dims = [f["numDimensions"] for f in doc["latestDefinition"]["fields"] if f["type"] == "vector"]
    assert dims == [DIMS]


# ---------------------------------------------------------------- P03 inputs


async def test_s00_ac5_startup_retry_codes(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    value: object = STARTUP_RETRIES or "no OperationFailure observed"
    _verify(record_property, "startup_retry_operation_failures", value)


async def test_s00_ac5_duplicate_index_error_code(
    atlas: Atlas, record_property: Callable[[str, object], None]
) -> None:
    await ensure_collection(atlas.db, "dup_probe")
    coll = atlas.db["dup_probe"]
    definition = {"mappings": {"dynamic": True}}
    await coll.create_search_index(SearchIndexModel(definition=definition, name="dup_idx"))
    outcomes: dict[str, Any] = {}
    for label, attempt in (
        ("same_definition", definition),
        ("different_definition", {"mappings": {"dynamic": False}}),
    ):
        try:
            await coll.create_search_index(SearchIndexModel(definition=attempt, name="dup_idx"))
            outcomes[label] = {"raised": False}
        except OperationFailure as exc:
            outcomes[label] = {
                "raised": True,
                "code": exc.code,
                "codeName": (exc.details or {}).get("codeName"),
                "message": str(exc)[:120],
            }
    _verify(record_property, "duplicate_index_create", outcomes)
    assert any(o["raised"] for o in outcomes.values())


# ---------------------------------------------------------------- S00-AC-9 fail, never skip


def test_s00_ac9_atlas_fixture_fails_when_unreachable(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytester.makeconftest((REPO_ROOT / "tests/conftest.py").read_text())
    pytester.makepyprojecttoml((REPO_ROOT / "pyproject.toml").read_text())
    path = pytester.makepyfile(
        test_unreachable="""
import pytest

@pytest.mark.integration
def test_needs_atlas(atlas_uri):
    assert atlas_uri
"""
    )
    monkeypatch.setenv("HCS_MONGODB_URI", "mongodb://127.0.0.1:1/?directConnection=true")
    result = pytester.runpytest_subprocess(str(path))
    result.assert_outcomes(errors=1, failed=0, skipped=0, passed=0)
    assert "docker compose up -d --wait" in result.stdout.str()
