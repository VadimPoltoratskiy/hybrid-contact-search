"""P04b-T4, P04c-T3: the full query path end to end against real Atlas.

AC-6, AC-7, AC-8, S04-AC-45, and the lexical fusion modes S04-AC-47..S04-AC-49 (ADR-003
amendment).

``build_query_services`` over a throwaway database seeded with the deterministic query scenario,
called in-process (``SearchService.search`` and ``ExplainService.explain``). The fake models are
passed explicitly, so no ``gazetteer.json`` is read.
"""

import copy
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
import pytest_asyncio
from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.fake_models import HashingEmbedder, HeuristicChatModel
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.adapters.mongo.client import wait_until_searchable
from contact_search.adapters.mongo.indexes import (
    MANAGED_SEARCH_INDEXES,
    apply_indexes,
    ensure_collections,
    load_definitions,
    wait_ready,
)
from contact_search.api.schemas import search_response_json
from contact_search.bootstrap.api import QueryServices, build_query_services
from contact_search.config import Settings
from contact_search.domain.filters import EXPLAIN_MAX_CHARS
from contact_search.domain.fusion import LexicalFusion
from contact_search.domain.models import SearchResponse
from tests.fakes.search import scenario as scn
from tests.fakes.search.geocoder import FakeGeocoder

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="session")]

INDEX_DIR = Path(__file__).resolve().parents[2] / "indexes"
DIMS = scn.DIMS
RRF_K = 60
Db = AsyncDatabase[dict[str, Any]]
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
QUERIES = (
    "house with a pool on Lakeview Drive",
    "house with a pool on Lakeview Drive last spring",
    "Maria asked about a house with a garden near Lakeview",
    "condo with a garage in 78734",
    "Pedersn",
    "Dana Pedersen house with a pool near Lakeview Drive",
    "who do we know near Lakeview Drive",
)
# The expected lexical fusion mode of every query, from the S04-AC-47..49 rule and the heuristic
# parse. An independent oracle: never computed with ``choose_lexical_fusion``.
FUSION: dict[str, LexicalFusion] = {
    "house with a pool on Lakeview Drive": "ignored",  # place-only list + type/features
    "house with a pool on Lakeview Drive last spring": "ignored",
    "Maria asked about a house with a garden near Lakeview": "ignored",  # no name fragment
    "condo with a garage in 78734": "positional",  # lexical skipped (S04-AC-10)
    "Pedersn": "positional",  # name-class baseline
    "Dana Pedersen house with a pool near Lakeview Drive": "positional",  # name fragment + near
    "who do we know near Lakeview Drive": "set",  # place only, no content
}


@dataclass
class Env:
    db: Db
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
    yield Env(db, _services(db), scenario)
    # atlas_module_db_name drops the database at module teardown


def _comparable(response: SearchResponse) -> dict[str, Any]:
    return response.model_dump(exclude={"search_id"})


# ---------------------------------------------------------------- AC-6


async def test_ac06_contacts_only_in_rrf_order(env: Env) -> None:
    contact_ids = {c["contact_id"] for c in env.scenario.contacts}
    chunk_ids = {c["chunk_id"] for c in env.scenario.chunks}
    assert set(FUSION) == set(QUERIES)
    fused_both = 0
    for query in QUERIES:
        mode = FUSION[query]
        response = await env.services.search.search(scn.LEAD_A, query)
        ids = [r.contact_id for r in response.results]
        assert len(ids) == len(set(ids)), query
        assert set(ids) <= contact_ids
        assert not set(ids) & chunk_ids
        for result in response.results:
            expected = 0.0
            if result.lexical_rank is not None and mode == "positional":
                expected += 1 / (RRF_K + result.lexical_rank)
            elif result.lexical_rank is not None and mode == "set":
                expected += 1 / (RRF_K + 1)
            if result.semantic_rank is not None:
                expected += 1 / (RRF_K + result.semantic_rank)
            assert result.score == expected, (query, mode, result.contact_id)
            if mode == "ignored":  # only semantic contacts are returned (S04-AC-47)
                assert result.semantic_rank is not None, (query, result.contact_id)
            fused_both += result.lexical_rank is not None and result.semantic_rank is not None
        keys = [(-r.score, r.contact_id) for r in response.results]
        assert keys == sorted(keys), query
        semantic_ranks = sorted(r.semantic_rank for r in response.results if r.semantic_rank)
        assert semantic_ranks == list(range(1, len(semantic_ranks) + 1)), query
        lexical_ranks = sorted(r.lexical_rank for r in response.results if r.lexical_rank)
        if mode == "ignored":  # a dropped geo-only contact leaves a gap by design
            assert len(lexical_ranks) == len(set(lexical_ranks)), query
            assert all(1 <= rank <= 50 for rank in lexical_ranks), query
        else:
            assert lexical_ranks == list(range(1, len(lexical_ranks) + 1)), query
        if mode == "set" or query.startswith("Dana Pedersen"):  # the mode is really exercised
            assert lexical_ranks, query
            assert semantic_ranks, query
    assert fused_both > 0  # at least one contact came from both retrievers


async def test_ac06_semantic_ranks_follow_best_chunk_score(env: Env) -> None:
    response = await env.services.search.search(scn.LEAD_A, "house with a pool on Lakeview Drive")
    semantic = sorted(
        (r for r in response.results if r.semantic_rank is not None),
        key=lambda r: r.semantic_rank or 0,
    )
    assert [r.semantic_rank for r in semantic] == list(range(1, len(semantic) + 1))
    assert {r.contact_id for r in semantic} == {
        scn.DANA,
        scn.SAM_A,
        scn.MARIA,
        scn.LEE,
        scn.PRIYA,
    }


# ---------------------------------------------------------------- AC-7


async def test_ac07_one_to_three_evidence_with_source_and_date(env: Env) -> None:
    sources = {c["chunk_id"]: c["source"] for c in env.scenario.chunks}
    links = {
        c["chunk_id"]: {link["contact_id"]: link["confidence"] for link in c["links"]}
        for c in env.scenario.chunks
    }
    semantic_seen = 0
    for query in QUERIES:
        response = await env.services.search.search(scn.LEAD_A, query)
        for result in response.results:
            if result.semantic_rank is None:
                assert result.evidence == ()
                continue
            semantic_seen += 1
            assert 1 <= len(result.evidence) <= 3
            for passage in result.evidence:
                assert passage.source == sources[passage.chunk_id]
                assert links[passage.chunk_id].get(result.contact_id, 0.0) >= 0.9
        serialised = cast(list[dict[str, Any]], search_response_json(response)["results"])
        for item in serialised:
            for passage in item["evidence"]:
                assert passage["source"]
                assert ISO_DATE.match(passage["event_date"])
    assert semantic_seen > 0
    maria = await env.services.search.search(
        scn.LEAD_A, "Maria asked about a house with a garden near Lakeview"
    )
    [maria_result] = [r for r in maria.results if r.contact_id == scn.MARIA]
    assert len(maria_result.evidence) == 3  # 7 qualifying chunks, capped at 3
    assert {p.chunk_id for p in maria_result.evidence} <= set(scn.MARIA_CHUNKS)


# ---------------------------------------------------------------- AC-8


async def test_ac08_explain_roundtrip(env: Env) -> None:
    response = await env.services.search.search(scn.LEAD_A, "house with a pool on Lakeview Drive")
    [dana] = [r for r in response.results if r.contact_id == scn.DANA]
    requested = [p.chunk_id for p in dana.evidence]
    assert requested
    explanation = await env.services.explain.explain(
        scn.LEAD_A, response.search_id, scn.DANA, requested
    )
    assert explanation.text
    assert "\n" not in explanation.text
    assert len(explanation.text) <= EXPLAIN_MAX_CHARS
    assert explanation.citations
    assert set(explanation.citations) <= set(requested)


# ---------------------------------------------------------------- S04-AC-45


async def test_s04_ac45_identical_searches_equal_except_search_id(env: Env) -> None:
    for query in QUERIES:
        first = await env.services.search.search(scn.LEAD_A, query)
        second = await env.services.search.search(scn.LEAD_A, query)
        assert first.search_id != second.search_id
        assert _comparable(first) == _comparable(second), query
