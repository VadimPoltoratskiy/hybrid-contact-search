"""P04a-T6: determinism and eval-facing modes (S04-AC-45, S04-AC-46)."""

from contact_search.domain.security import scope_as_dict, scope_from_auth
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import build_harness, comparable

POOL_QUERY = "house with a pool near Lakeview Drive"
FULL_QUERY = "house with a pool near Lakeview Drive last spring"


async def test_s04_ac45_same_input_same_response() -> None:
    for query in (FULL_QUERY, "Pedersn", "condo with a garage in 78734"):
        a = await build_harness().search.search(scn.LEAD_A, query)
        b = await build_harness().search.search(scn.LEAD_A, query)
        assert a.search_id != b.search_id
        assert comparable(a) == comparable(b)
    h = build_harness()
    first = await h.search.search(scn.LEAD_A, FULL_QUERY)
    second = await h.search.search(scn.LEAD_A, FULL_QUERY)  # parse cache hit
    assert comparable(first) == comparable(second)


async def test_s04_ac46_modes() -> None:
    h = build_harness()
    scope = scope_as_dict(scope_from_auth(scn.LEAD_A))

    lexical = await h.search.run(scn.LEAD_A, POOL_QUERY, "lexical")
    assert h.model_calls() == 0
    assert h.store.calls_to("vector_search") == []
    assert lexical.trace == {
        "scope": scope,
        "filter": None,
        "location_source": None,
        "relaxations": [],
    }
    assert all(r.semantic_rank is None for r in lexical.response.results)

    semantic = await h.search.run(scn.LEAD_A, "Pedersen", "semantic")
    assert len(h.chat.parse_calls) == 1
    assert h.store.calls_to("vector_search")
    assert all(r.lexical_rank is None for r in semantic.response.results)
    assert semantic.trace["scope"] == scope

    failing = build_harness(parse_script={POOL_QUERY: RuntimeError("down")})
    degraded = await failing.search.run(scn.LEAD_A, POOL_QUERY, "semantic")
    assert degraded.response.degraded is True
    assert degraded.response.results == ()
    assert degraded.response.possible_new_leads == ()
    assert failing.store.calls_to("lexical_search") == []

    hybrid = await h.search.run(scn.LEAD_A, FULL_QUERY, "hybrid")
    via_search = await build_harness().search.search(scn.LEAD_A, FULL_QUERY)
    assert comparable(hybrid.response) == comparable(via_search)
    assert hybrid.trace["scope"] == scope
    assert hybrid.trace["location_source"] == "model"
    assert hybrid.trace["relaxations"] == ["drop_timeframe", "widen_geohash5", "drop_features"]
    assert hybrid.trace["filter"] == {
        "name_fragment": None,
        "location": {"geohash5": list(sorted(set(_geohash5_cells())))},
        "property": {"type": "house", "beds": None, "features": ["pool"]},
        "intent": None,
        "timeframe": {"from": "2026-03-01", "to": "2026-05-31"},
        "semantic_text": "house with a pool near Lakeview Drive",
    }

    unrelaxed = build_harness(store_kwargs={"vector_script": lambda s, q: []})
    zip_run = await unrelaxed.search.run(scn.LEAD_A, "condo in 78734", "hybrid")
    assert zip_run.trace["filter"]["location"] == {"zip": ["78734"]}

    restricted = await h.search.run(scn.RESTRICTED_A, POOL_QUERY, "hybrid")
    assert restricted.trace["scope"] == scope_as_dict(scope_from_auth(scn.RESTRICTED_A))
    assert h.log.records == {}
    assert unrelaxed.log.records == {}
    assert failing.log.records == {}


def _geohash5_cells() -> tuple[str, ...]:
    from contact_search.domain import geohash

    return geohash.cell_and_neighbours(scn.STREET_G6[:5])
