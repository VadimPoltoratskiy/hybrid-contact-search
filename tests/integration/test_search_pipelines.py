"""P04b-T4: the Mongo search store and search log against real Atlas (atlas-local).

One throwaway database per module, seeded with the deterministic query scenario
(``tests.fakes.search.scenario``) inserted unchanged. Both managed search indexes are applied
and waited on, then mongot is polled with ``wait_until_searchable`` per tenant: never a sleep.
Every assertion names the scenario's expected ids. With fewer than 200 chunks,
``numCandidates`` 200 is exhaustive, so vector results are deterministic.
"""

import copy
import math
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.fake_models import HashingEmbedder, HeuristicChatModel, hashing_embed
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.adapters.mongo.client import create_client, wait_until_searchable
from contact_search.adapters.mongo.indexes import (
    MANAGED_SEARCH_INDEXES,
    apply_indexes,
    ensure_collections,
    load_definitions,
    wait_ready,
)
from contact_search.adapters.mongo.search_log import MongoSearchLog
from contact_search.adapters.mongo.search_store import MongoSearchStore
from contact_search.bootstrap.api import QueryServices, build_query_services
from contact_search.config import Settings
from contact_search.domain import geohash
from contact_search.domain.filters import GEO_RADIUS_M, LocationPlan, location_filter
from contact_search.domain.models import (
    AuthContext,
    DateRange,
    GeoCircle,
    LexicalQuery,
    LocationFilter,
    SecurityScope,
    VectorQuery,
)
from contact_search.domain.relaxation import apply_step, plan_steps
from contact_search.domain.router import normalize_query
from contact_search.domain.security import scope_from_auth
from contact_search.query.service import baseline_query
from tests.fakes.search import scenario as scn
from tests.fakes.search.geocoder import FakeGeocoder

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="session")]

INDEX_DIR = Path(__file__).resolve().parents[2] / "indexes"
DIMS = scn.DIMS
Db = AsyncDatabase[dict[str, Any]]

LEAD_A = scope_from_auth(scn.LEAD_A)
RESTRICTED_A = scope_from_auth(scn.RESTRICTED_A)
LEAD_B = scope_from_auth(scn.LEAD_B)


@dataclass
class Env:
    db: Db
    store: MongoSearchStore
    log: MongoSearchLog
    services: QueryServices
    scenario: scn.Scenario


async def _seed(db: Db, scenario: scn.Scenario) -> None:
    await ensure_collections(db)
    await apply_indexes(db, load_definitions(INDEX_DIR), dims=DIMS, db_name=db.name)
    for coll, name, _kind in MANAGED_SEARCH_INDEXES:
        await wait_ready(db[coll], name, poll_s=0.25)
    await db["contacts"].insert_many(copy.deepcopy(scenario.contacts))
    await db["contact_chunks"].insert_many(copy.deepcopy(scenario.chunks))
    for tenant in (scn.TENANT_A, scn.TENANT_B):
        await wait_until_searchable(
            db["contacts"],
            kind="search",
            index="contacts_search",
            tenant_id=tenant,
            expected=sum(1 for c in scenario.contacts if c["tenant_id"] == tenant),
        )
        await wait_until_searchable(
            db["contact_chunks"],
            kind="vectorSearch",
            index="contact_chunks_vec",
            tenant_id=tenant,
            dims=DIMS,
            expected=sum(1 for c in scenario.chunks if c["tenant_id"] == tenant),
        )


def _services(db: Db) -> QueryServices:
    entries = scn.gazetteer_entries()
    return build_query_services(
        Settings(_env_file=None, db=db.name),
        db=db,
        today=scn.TODAY,
        now=lambda: scn.NOW,
        geocoder=FakeGeocoder(entries),
        chat=HeuristicChatModel(Gazetteer.from_entries(entries)),
        embedder=HashingEmbedder(DIMS),
    )


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def env(atlas_client: Any, atlas_module_db_name: str) -> AsyncIterator[Env]:
    db: Db = atlas_client[atlas_module_db_name]
    scenario = scn.build()
    await _seed(db, scenario)
    yield Env(db, MongoSearchStore(db), MongoSearchLog(db), _services(db), scenario)
    # atlas_module_db_name drops the database at module teardown


# ---------------------------------------------------------------- scenario helpers


def _visible(scope: SecurityScope, tenant: str, agents: list[str]) -> bool:
    return tenant == scope.tenant_id and bool(set(agents) & set(scope.visible_agent_ids))


def _chunks_where(env: Env, scope: SecurityScope, **equal: object) -> set[str]:
    return {
        c["chunk_id"]
        for c in env.scenario.chunks
        if _visible(scope, c["tenant_id"], c["agent_ids"])
        and all(c.get(k) == v for k, v in equal.items())
    }


def _haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    )
    return 2 * 6_371_008.8 * math.asin(math.sqrt(h))


def _vector(text: str) -> tuple[float, ...]:
    return tuple(hashing_embed(text, DIMS))


def _street_plan() -> LocationPlan:
    match = Gazetteer.from_entries(scn.gazetteer_entries()).lookup("Lakeview Drive")
    assert match is not None
    plan = location_filter(match)
    assert plan is not None
    return plan


SAM_TEXT = "Sam Rivera toured the house on Lakeview Drive with a pool"


# ---------------------------------------------------------------- S04-AC-5


@pytest.mark.parametrize(
    ("scope", "expected"),
    [(LEAD_B, scn.SAM_B), (RESTRICTED_A, scn.SAM_A)],
    ids=["lead_b", "restricted_a"],
)
async def test_s04_ac5_lexical_scope_in_compound_filter_at_limit_1(
    env: Env, scope: SecurityScope, expected: str
) -> None:
    # Both tenants hold an identical "Sam Rivera" on the same street; at limit 1 a post-filter
    # would drop the other tenant's twin after the limit and return nothing.
    lat, lng = scn.STREET_POINT
    for query in (
        LexicalQuery(name_text="Sam Rivera", limit=1),
        LexicalQuery(near=GeoCircle(lat=lat, lng=lng, radius_m=GEO_RADIUS_M), limit=1),
    ):
        hits = await env.store.lexical_search(scope, query)
        assert len(hits) == 1, query
        tenant, agents = scn.contact_owner(hits[0].contact_id)
        assert _visible(scope, tenant, list(agents))
    named = await env.store.lexical_search(scope, LexicalQuery(name_text="Sam Rivera", limit=1))
    assert [h.contact_id for h in named] == [expected]


@pytest.mark.parametrize(
    ("scope", "expected"),
    [(LEAD_B, scn.SAM_B_CHUNK), (RESTRICTED_A, scn.SAM_A_CHUNK)],
    ids=["lead_b", "restricted_a"],
)
async def test_s04_ac5_vector_scope_in_prefilter_at_limit_1(
    env: Env, scope: SecurityScope, expected: str
) -> None:
    # SAM_A_CHUNK and SAM_B_CHUNK have identical text and embeddings in different tenants.
    query = VectorQuery(vector=_vector(SAM_TEXT), num_candidates=200, limit=1)
    hits = await env.store.vector_search(scope, query)
    assert [h.chunk_id for h in hits] == [expected]


async def test_s04_ac5_empty_scope_sends_nothing(env: Env) -> None:
    empty = scope_from_auth(scn.EMPTY_A)
    assert await env.store.lexical_search(empty, LexicalQuery(name_text="Dana", limit=50)) == []
    assert await env.store.vector_search(empty, VectorQuery(vector=_vector(SAM_TEXT))) == []


# ---------------------------------------------------------------- S04-AC-9


async def test_s04_ac9_baseline_finds_planted_email(env: Env) -> None:
    spec = baseline_query(normalize_query("  DANA.PEDERSEN@Example.TEST "))
    assert spec.email == "dana.pedersen@example.test"
    hits = await env.store.lexical_search(LEAD_A, spec)
    assert [h.contact_id for h in hits] == [scn.DANA]
    assert await env.store.lexical_search(LEAD_B, spec) == []
    twin = baseline_query(normalize_query("sam.rivera@example.test"))
    assert [h.contact_id for h in await env.store.lexical_search(LEAD_B, twin)] == [scn.SAM_B]


async def test_s04_ac9_baseline_finds_planted_phone(env: Env) -> None:
    for raw in ("(512) 555-0143", "+1 512 555 0143"):
        spec = baseline_query(normalize_query(raw))
        assert spec.phone == "+15125550143"
        hits = await env.store.lexical_search(LEAD_A, spec)
        assert [h.contact_id for h in hits] == [scn.DANA]
    twin = baseline_query(normalize_query("(512) 555-0155"))
    assert [h.contact_id for h in await env.store.lexical_search(LEAD_B, twin)] == [scn.SAM_B]
    assert [h.contact_id for h in await env.store.lexical_search(LEAD_A, twin)] == [scn.SAM_A]


# ---------------------------------------------------------------- AC-5, S04-AC-19


async def test_ac05_fine_filter_returns_cell_and_neighbour_chunks(env: Env) -> None:
    plan = _street_plan()
    assert plan.vector is not None
    cells = set(plan.vector.values)
    assert len(cells) == 9
    query = VectorQuery(vector=_vector("pool"), location=plan.vector, limit=50)
    got = {h.chunk_id for h in await env.store.vector_search(LEAD_A, query)}
    expected = {
        c["chunk_id"]
        for c in env.scenario.chunks
        if c["tenant_id"] == scn.TENANT_A and c["geohash6"] in cells
    }
    assert got == expected
    neighbour_only = {
        c["chunk_id"]
        for c in env.scenario.chunks
        if c["chunk_id"] in expected and c["geohash6"] != scn.STREET_G6
    }
    assert neighbour_only, "the scenario must place chunks in a neighbour cell"
    assert scn.DANA_POOL_CHUNK in got


async def test_ac05_chunk_two_cells_away_absent(env: Env) -> None:
    plan = _street_plan()
    query = VectorQuery(vector=_vector("Lee viewed a condo"), location=plan.vector, limit=50)
    fine = {h.chunk_id for h in await env.store.vector_search(LEAD_A, query)}
    assert scn.TWO_CELLS_AWAY_CHUNK not in fine
    assert plan.vector is not None
    assert scn.TWO_CELLS_AWAY_G6 not in plan.vector.values
    assert scn.TWO_CELLS_AWAY_G6 not in geohash.cell_and_neighbours(scn.STREET_G6)
    widened = LocationFilter(field="geohash5", values=plan.geohash5_cells)
    wide_query = VectorQuery(vector=_vector("Lee viewed a condo"), location=widened, limit=50)
    wide = {h.chunk_id for h in await env.store.vector_search(LEAD_A, wide_query)}
    assert scn.TWO_CELLS_AWAY_CHUNK in wide
    assert fine < wide


async def test_s04_ac19_lexical_geo_within_2000m_on_fine_match(env: Env) -> None:
    lat, lng = scn.STREET_POINT
    query = LexicalQuery(near=GeoCircle(lat=lat, lng=lng, radius_m=GEO_RADIUS_M), limit=50)
    got = {h.contact_id for h in await env.store.lexical_search(LEAD_A, query)}
    expected = set()
    for c in env.scenario.contacts:
        location = c.get("address", {}).get("location")
        if location is None or c["tenant_id"] != scn.TENANT_A:
            continue
        lng_c, lat_c = location["coordinates"]
        if _haversine_m((lat, lng), (lat_c, lng_c)) <= GEO_RADIUS_M:
            expected.add(c["contact_id"])
    assert got == expected
    assert got == {scn.DANA, scn.LEE, scn.MARIA, scn.PRIYA, scn.SAM_A}
    far_lat, far_lng = scn.FAR_POINT
    assert _haversine_m(scn.FAR_POINT, scn.STREET_POINT) > GEO_RADIUS_M
    far = LexicalQuery(near=GeoCircle(lat=far_lat, lng=far_lng, radius_m=GEO_RADIUS_M), limit=50)
    assert await env.store.lexical_search(LEAD_A, far) == []


# ---------------------------------------------------------------- S04-AC-20


async def test_s04_ac20_zip_only_filter(env: Env) -> None:
    zip_78735 = LocationFilter(field="zip", values=("78735",))
    hits = await env.store.vector_search(
        LEAD_A, VectorQuery(vector=_vector("condo garage"), location=zip_78735)
    )
    assert {h.chunk_id for h in hits} == _chunks_where(env, LEAD_A, zip="78735")
    assert {h.chunk_id for h in hits} == {scn.FAR_CHUNK}

    owen = await env.store.lexical_search(
        LEAD_A, LexicalQuery(name_text="Owen", coarse=zip_78735, limit=50)
    )
    assert [h.contact_id for h in owen] == [scn.OWEN]
    other_zip = LocationFilter(field="zip", values=("78734",))
    assert (
        await env.store.lexical_search(
            LEAD_A, LexicalQuery(name_text="Owen", coarse=other_zip, limit=50)
        )
        == []
    )


async def test_s04_ac20_city_only_filter(env: Env) -> None:
    austin = LocationFilter(field="city", values=("Austin",))
    hits = await env.store.vector_search(
        LEAD_B, VectorQuery(vector=_vector("condo garage"), location=austin)
    )
    assert {h.chunk_id for h in hits} == _chunks_where(env, LEAD_B, city="Austin")
    assert {h.chunk_id for h in hits} == {scn.SAM_B_CHUNK, scn.NORA_CHUNK}
    nowhere = LocationFilter(field="city", values=("Nowhere",))
    assert (
        await env.store.vector_search(
            LEAD_B, VectorQuery(vector=_vector("condo garage"), location=nowhere)
        )
        == []
    )
    lee = await env.store.lexical_search(
        LEAD_A, LexicalQuery(name_text="Lee Park", coarse=austin, limit=50)
    )
    assert [h.contact_id for h in lee][:1] == [scn.LEE]
    assert (
        await env.store.lexical_search(
            LEAD_A, LexicalQuery(name_text="Lee Park", coarse=nowhere, limit=50)
        )
        == []
    )


async def test_ac05_coarse_match_adds_no_geohash_filter(env: Env) -> None:
    run = await env.services.search.run(scn.LEAD_A, "condo with a garage in 78734", "hybrid")
    trace_filter = run.trace["filter"]
    assert isinstance(trace_filter, dict)
    assert trace_filter["location"] == {"zip": ["78734"]}
    zip_chunks = _chunks_where(env, LEAD_A, zip="78734")
    for result in run.response.results:
        for passage in result.evidence:
            assert passage.chunk_id in zip_chunks
    for lead in run.response.possible_new_leads:
        assert lead.chunk_id in zip_chunks
    assert scn.FAR_CHUNK not in {p.chunk_id for r in run.response.results for p in r.evidence}
    assert any(r.evidence for r in run.response.results)


# ---------------------------------------------------------------- S04-AC-22


async def test_s04_ac22_relaxation_steps_in_order_on_atlas(env: Env) -> None:
    query = "house with a pool on Lakeview Drive last spring"
    run = await env.services.search.run(scn.LEAD_A, query, "hybrid")
    assert list(run.response.relaxations) == ["drop_timeframe", "widen_geohash5", "drop_features"]
    trace_filter = run.trace["filter"]
    assert isinstance(trace_filter, dict)
    assert trace_filter["timeframe"] == {"from": "2026-03-01", "to": "2026-05-31"}
    assert set(trace_filter["location"]) == {"geohash5"}

    # The same steps replayed on the store: each earlier spec returns fewer than 10 hits.
    plan = _street_plan()
    spec = VectorQuery(
        vector=_vector("house with a pool on Lakeview Drive"),
        location=plan.vector,
        features=("pool",),
        timeframe=DateRange(start=date(2026, 3, 1), end=date(2026, 5, 31)),
    )
    counts = [len(await env.store.vector_search(LEAD_A, spec))]
    for step in plan_steps(spec, plan):
        spec = apply_step(spec, step, plan)
        counts.append(len(await env.store.vector_search(LEAD_A, spec)))
    assert all(n < 10 for n in counts[:-1]), counts
    assert counts == sorted(counts)
    assert counts[-1] >= 10


# ---------------------------------------------------------------- S04-AC-25, S04-AC-26

LEADS_QUERY = "pools and a garage at the open house"


async def test_s04_ac25_weak_link_contact_gets_no_semantic_rank(env: Env) -> None:
    query = VectorQuery(vector=_vector(LEADS_QUERY), limit=50)
    hits = {h.chunk_id for h in await env.store.vector_search(LEAD_A, query)}
    assert scn.WEAK_CHUNK in hits  # the weak chunk is retrieved ...
    response = await env.services.search.search(scn.LEAD_A, LEADS_QUERY)
    for result in response.results:  # ... but never makes OWEN a semantic contact
        if result.contact_id == scn.OWEN:
            assert result.semantic_rank is None
            assert result.evidence == ()
        assert scn.WEAK_CHUNK not in {p.chunk_id for p in result.evidence}


async def test_s04_ac26_unlinked_and_weak_chunks_are_leads(env: Env) -> None:
    response = await env.services.search.search(scn.LEAD_A, LEADS_QUERY)
    leads = [p.chunk_id for p in response.possible_new_leads]
    assert set(leads) == {scn.UNLINKED_CHUNK, scn.WEAK_CHUNK}
    assert scn.CROSS_VISIBILITY_CHUNK not in leads
    contact_ids = {c["contact_id"] for c in env.scenario.contacts}
    assert not set(leads) & contact_ids

    restricted = await env.services.search.search(scn.RESTRICTED_A, LEADS_QUERY)
    assert [p.chunk_id for p in restricted.possible_new_leads] == [scn.WEAK_CHUNK]
    b = await env.services.search.search(scn.LEAD_B, LEADS_QUERY)
    assert b.possible_new_leads == ()


# ---------------------------------------------------------------- S04-AC-38, S04-AC-39


async def _raw_record(env: Env, search_id: str) -> dict[str, Any]:
    doc = await env.db["search_log"].find_one({"search_id": {"$eq": search_id}}, {"_id": 0})
    assert doc is not None
    return doc


async def test_s04_ac38_search_record_persisted(env: Env) -> None:
    auth: AuthContext = scn.LEAD_A
    response = await env.services.search.search(auth, "house with a pool on Lakeview Drive")
    doc = await _raw_record(env, response.search_id)
    assert doc["search_id"] == response.search_id
    assert doc["user_id"] == auth.user_id
    assert doc["tenant_id"] == auth.tenant_id
    assert doc["created_at"] == scn.NOW
    assert doc["query_class"] == "descriptive"
    assert doc["degraded"] is False
    assert doc["relaxations"] == list(response.relaxations)
    assert doc["query_text"] == "house with a pool on Lakeview Drive"
    assert doc["results"] == [
        {"contact_id": r.contact_id, "evidence_chunk_ids": [p.chunk_id for p in r.evidence]}
        for r in response.results
    ]
    assert doc["possible_new_lead_chunk_ids"] == [p.chunk_id for p in response.possible_new_leads]
    assert doc["events"] == []
    assert not {"embedding", "token", "text", "parsed", "agent_ids"} & set(doc)

    name = await env.services.search.search(auth, "Pedersn")
    name_doc = await _raw_record(env, name.search_id)
    assert name_doc["query_class"] == "name"
    assert "query_text" not in name_doc
    assert name_doc["results"] == [{"contact_id": scn.DANA, "evidence_chunk_ids": []}]

    record = await env.log.get_search(response.search_id)
    assert record is not None
    assert [r.contact_id for r in record.results] == [r.contact_id for r in response.results]


async def test_s04_ac39_event_persisted_with_time(env: Env) -> None:
    response = await env.services.search.search(scn.LEAD_A, "Pedersn")
    feedback = env.services.feedback
    await feedback.record_event(scn.LEAD_A, response.search_id, "click", scn.DANA)
    await feedback.record_event(scn.LEAD_A, response.search_id, "open", scn.DANA)
    doc = await _raw_record(env, response.search_id)
    assert doc["events"] == [
        {"type": "click", "contact_id": scn.DANA, "at": scn.NOW},
        {"type": "open", "contact_id": scn.DANA, "at": scn.NOW},
    ]
    assert doc["events"][0]["at"].tzinfo is not None
    record = await env.log.get_search(response.search_id)
    assert record is not None
    assert [(e.type, e.contact_id, e.at) for e in record.events] == [
        ("click", scn.DANA, scn.NOW),
        ("open", scn.DANA, scn.NOW),
    ]


# ---------------------------------------------------------------- S04-AC-71, S04-AC-72 (ADR-015)


def _owned(scope: SecurityScope, chunk_id: str) -> bool:
    tenant, agents = scn.chunk_owner(chunk_id)
    return _visible(scope, tenant, list(agents))


async def test_s04_ac71_chunks_at_place_on_atlas(env: Env) -> None:
    plan = _street_plan()
    cells = plan.vector
    assert cells.field == "geohash6"
    assert len(cells.values) == 9
    stored = {c["chunk_id"]: c for c in env.scenario.chunks}
    expected = {
        LEAD_A: {
            c["chunk_id"]
            for c in env.scenario.chunks
            if c["tenant_id"] == scn.TENANT_A and c["geohash6"] in cells.values
        },
        RESTRICTED_A: {scn.WEAK_CHUNK, scn.CROSS_VISIBILITY_CHUNK, scn.SAM_A_CHUNK},
        LEAD_B: {scn.SAM_B_CHUNK, scn.NORA_CHUNK},
    }
    assert len(expected[LEAD_A]) == 14
    for scope, ids in expected.items():
        got = await env.store.chunks_at_place(scope, cells)
        assert {c.chunk_id for c in got} == ids
        for chunk in got:
            assert stored[chunk.chunk_id]["geohash6"] in cells.values
            assert _owned(scope, chunk.chunk_id)
            assert chunk.features == tuple(stored[chunk.chunk_id]["features"])
            assert chunk.property_type == stored[chunk.chunk_id]["property_type"]
            assert chunk.intent == stored[chunk.chunk_id]["intent"]
        assert scn.TWO_CELLS_AWAY_CHUNK not in {c.chunk_id for c in got}

    for place, field in (
        (LocationFilter(field="zip", values=("78734",)), "zip"),
        (LocationFilter(field="city", values=("Austin",)), "city"),
    ):
        for scope in (LEAD_A, RESTRICTED_A, LEAD_B):
            got = {c.chunk_id for c in await env.store.chunks_at_place(scope, place)}
            assert got == _chunks_where(env, scope, **{field: place.values[0]}), (field, scope)
    by_zip = await env.store.chunks_at_place(LEAD_A, LocationFilter(field="zip", values=("78734",)))
    assert len(by_zip) == 15
    assert scn.FAR_CHUNK not in {c.chunk_id for c in by_zip}


async def test_s04_ac72_geohash5_cells_on_atlas(env: Env) -> None:
    plan = _street_plan()
    fine = {c.chunk_id for c in await env.store.chunks_at_place(LEAD_A, plan.vector)}
    widened = LocationFilter(field="geohash5", values=plan.geohash5_cells)
    wide = {c.chunk_id for c in await env.store.chunks_at_place(LEAD_A, widened)}
    assert scn.TWO_CELLS_AWAY_CHUNK not in fine
    assert scn.TWO_CELLS_AWAY_CHUNK in wide
    assert wide == fine | {scn.TWO_CELLS_AWAY_CHUNK}


async def test_s04_ac71_chunk_query_needs_no_search_index(
    atlas_uri: str, atlas_db_name: Any
) -> None:
    client = create_client(atlas_uri)
    try:
        db: Db = client[atlas_db_name()]
        await ensure_collections(db)  # no search index of either kind
        await db["contact_chunks"].insert_many(copy.deepcopy(scn.build().chunks))
        assert await (await db["contact_chunks"].list_search_indexes()).to_list() == []
        plan = _street_plan()
        got = await MongoSearchStore(db).chunks_at_place(LEAD_A, plan.vector)
        assert len(got) == 14
        assert {c.chunk_id for c in got} == {
            c["chunk_id"]
            for c in scn.build().chunks
            if c["tenant_id"] == scn.TENANT_A and c["geohash6"] in plan.vector.values
        }
    finally:
        await client.close()
