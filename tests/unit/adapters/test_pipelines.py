"""P04b-T1: pure pipeline builders (ADR-012, A.6.4). Hermetic: no driver, no sockets."""

from datetime import UTC, date, datetime
from typing import Any

import pytest

from contact_search.adapters.mongo.pipelines import (
    CHUNK_PROJECTION,
    CONTACT_PROJECTION,
    PLACE_CHUNK_PROJECTION,
    chunk_fetch_filter,
    hydrate_filter,
    lexical_pipeline,
    place_chunk_filter,
    security_compound_filter,
    vector_pipeline,
)
from contact_search.domain import geohash
from contact_search.domain.filters import GEO_RADIUS_M, location_filter
from contact_search.domain.models import (
    ChunkView,
    DateRange,
    GeoCircle,
    GeoMatch,
    LexicalQuery,
    LocationFilter,
    PlaceChunk,
    SecurityScope,
    VectorQuery,
)
from contact_search.domain.normalize import normalize_email, normalize_phone
from contact_search.domain.relaxation import WIDEN_GEOHASH5, apply_step
from contact_search.domain.security import scope_from_auth
from contact_search.query.semantic import LEXICAL_LIMIT, NUM_CANDIDATES, VECTOR_LIMIT
from tests.fakes.search import scenario as scn

SCOPE: SecurityScope = scope_from_auth(scn.LEAD_A)
VECTOR = tuple([1.0] + [0.0] * 511)
FORBIDDEN = {"embedding", "agent_ids", "tenant_id", "contact_ids", "email", "phone"}


def _walk_keys(value: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for k, v in value.items():
            keys.add(str(k))
            keys |= _walk_keys(v)
    elif isinstance(value, list | tuple):
        for item in value:
            keys |= _walk_keys(item)
    return keys


def _mentions(value: object, needle: str) -> bool:
    if isinstance(value, dict):
        return any(k == needle or _mentions(v, needle) or v == needle for k, v in value.items())
    if isinstance(value, list | tuple):
        return any(_mentions(i, needle) or i == needle for i in value)
    return False


def _street_match() -> GeoMatch:
    lat, lng = scn.STREET_POINT
    g6 = geohash.encode(lat, lng, 6)
    return GeoMatch(
        place_id="st_0001",
        kind="street",
        name="Lakeview Drive",
        precision="fine",
        lat=lat,
        lng=lng,
        zip="78734",
        city="Austin",
        neighbourhood="Lakeview",
        geohash6=g6,
        geohash5=g6[:5],
    )


def _zip_match() -> GeoMatch:
    lat, lng = scn.ZIP_POINT
    g6 = geohash.encode(lat, lng, 6)
    return GeoMatch(
        place_id="zp_78734",
        kind="zip",
        name="78734",
        precision="coarse",
        lat=lat,
        lng=lng,
        zip="78734",
        city="Austin",
        neighbourhood=None,
        geohash6=g6,
        geohash5=g6[:5],
    )


def _search_stage(pipeline: list[dict[str, Any]]) -> dict[str, Any]:
    stage: dict[str, Any] = pipeline[0]["$search"]
    return stage


def _vector_stage(pipeline: list[dict[str, Any]]) -> dict[str, Any]:
    stage: dict[str, Any] = pipeline[0]["$vectorSearch"]
    return stage


# ---------------------------------------------------------------- S04-AC-5


def test_s04_ac5_scope_inside_compound_filter_and_vector_and() -> None:
    lex = lexical_pipeline(SCOPE, LexicalQuery(name_text="dana", limit=50))
    assert lex is not None
    compound = _search_stage(lex)["compound"]
    assert compound["filter"][:2] == security_compound_filter(SCOPE)
    assert {"equals": {"path": "tenant_id", "value": "brk_001"}} in compound["filter"]
    assert {"in": {"path": "agent_ids", "value": ["agt_101", "agt_102"]}} in compound["filter"]

    vec = vector_pipeline(SCOPE, VectorQuery(vector=VECTOR, features=("pool",)))
    clauses = _vector_stage(vec)["filter"]["$and"]
    assert {"tenant_id": {"$eq": "brk_001"}} in clauses
    assert {"agent_ids": {"$in": ["agt_101", "agt_102"]}} in clauses

    for pipeline in (lex, vec):
        assert next(iter(pipeline[0])) in ("$search", "$vectorSearch")
        for later in pipeline[1:]:
            assert not _mentions(later, "tenant_id"), later
            assert not _mentions(later, "agent_ids"), later
        assert all("$match" not in stage for stage in pipeline)
        assert "$match" not in _walk_keys(pipeline)


def test_s04_ac5_empty_scope_is_refused_by_builders() -> None:
    empty = scope_from_auth(scn.EMPTY_A)
    with pytest.raises(ValueError, match="no visible agents"):
        security_compound_filter(empty)
    with pytest.raises(ValueError, match="no visible agents"):
        vector_pipeline(empty, VectorQuery(vector=VECTOR))


# ---------------------------------------------------------------- S04-AC-9, S04-AC-10


def test_s04_ac9_baseline_should_clauses() -> None:
    raw = "JOHN.SMITH@EXAMPLE.TEST"
    email = normalize_email(raw)
    assert email == "john.smith@example.test"
    spec = LexicalQuery(name_text=raw, email=email, phone=normalize_phone(raw), limit=50)
    pipeline = lexical_pipeline(SCOPE, spec)
    assert pipeline is not None
    compound = _search_stage(pipeline)["compound"]
    assert compound["minimumShouldMatch"] == 1
    assert {
        "text": {
            "path": ["first_name", "last_name"],
            "query": raw,
            "fuzzy": {"maxEdits": 2},
        }
    } in compound["should"]
    assert {"equals": {"path": "email", "value": "john.smith@example.test"}} in compound["should"]
    assert not any("phone" in str(c) for c in compound["should"])
    assert compound["filter"] == security_compound_filter(SCOPE)

    phone_raw = "(512) 555-0143"
    phone = normalize_phone(phone_raw)
    assert phone == "+15125550143"
    phone_pipe = lexical_pipeline(
        SCOPE, LexicalQuery(name_text=phone_raw, phone=phone, email=None, limit=50)
    )
    assert phone_pipe is not None
    should = _search_stage(phone_pipe)["compound"]["should"]
    assert {"equals": {"path": "phone", "value": "+15125550143"}} in should


def test_s04_ac10_empty_should_returns_none() -> None:
    assert lexical_pipeline(SCOPE, LexicalQuery(limit=50)) is None


# ---------------------------------------------------------------- S04-AC-63 (ADR-014)


@pytest.mark.parametrize(
    "coarse",
    [
        LocationFilter(field="zip", values=("40714",)),
        LocationFilter(field="city", values=("Harrow Bay",)),
    ],
    ids=["zip", "city"],
)
def test_s04_ac63_coarse_only_place_pipeline(coarse: LocationFilter) -> None:
    field, value = coarse.field, coarse.values[0]
    pipeline = lexical_pipeline(SCOPE, LexicalQuery(coarse=coarse, limit=50))
    assert pipeline is not None
    stage = _search_stage(pipeline)
    compound = stage["compound"]
    assert compound["should"] == [{"equals": {"path": field, "value": value}}]
    assert compound["minimumShouldMatch"] == 1
    assert compound["filter"] == security_compound_filter(SCOPE)
    assert pipeline[1] == {"$limit": 50}
    assert "text" not in _walk_keys(pipeline)
    assert not any("$match" in s for s in pipeline)


def test_s04_ac63_near_only_place_pipeline() -> None:
    near = GeoCircle(lat=30.25909, lng=-97.75085, radius_m=2000)
    pipeline = lexical_pipeline(SCOPE, LexicalQuery(near=near, limit=50))
    assert pipeline is not None
    compound = _search_stage(pipeline)["compound"]
    assert compound["should"] == [
        {
            "geoWithin": {
                "path": "address.location",
                "circle": {
                    "center": {"type": "Point", "coordinates": [-97.75085, 30.25909]},
                    "radius": 2000,
                },
            }
        }
    ]
    assert compound["filter"] == security_compound_filter(SCOPE)
    assert pipeline[1] == {"$limit": 50}
    assert "text" not in _walk_keys(pipeline)


# ---------------------------------------------------------------- AC-5, S04-AC-19, S04-AC-20


def test_ac05_vector_filter_holds_nine_cells() -> None:
    plan = location_filter(_street_match())
    assert plan is not None
    assert plan.vector is not None
    spec = VectorQuery(vector=VECTOR, location=plan.vector)
    clauses = _vector_stage(vector_pipeline(SCOPE, spec))["filter"]["$and"]
    cells = [c["geohash6"]["$in"] for c in clauses if "geohash6" in c]
    assert len(cells) == 1
    expected = sorted(geohash.cell_and_neighbours(scn.STREET_G6))
    assert sorted(cells[0]) == expected
    assert len(set(cells[0])) == 9


def test_ac05_vector_filter_zip_case() -> None:
    plan = location_filter(_zip_match())
    assert plan is not None
    assert plan.vector is not None
    clauses = _vector_stage(
        vector_pipeline(SCOPE, VectorQuery(vector=VECTOR, location=plan.vector))
    )["filter"]["$and"]
    assert {"zip": {"$eq": "78734"}} in clauses
    assert not any("geohash6" in c or "geohash5" in c for c in clauses)


def test_ac05_vector_filter_no_location_case() -> None:
    clauses = _vector_stage(vector_pipeline(SCOPE, VectorQuery(vector=VECTOR)))["filter"]["$and"]
    assert clauses == [
        {"tenant_id": {"$eq": "brk_001"}},
        {"agent_ids": {"$in": ["agt_101", "agt_102"]}},
    ]


def test_s04_ac19_geowithin_lng_lat_radius_2000() -> None:
    lat, lng = scn.STREET_POINT
    spec = LexicalQuery(near=GeoCircle(lat=lat, lng=lng, radius_m=GEO_RADIUS_M), limit=50)
    pipeline = lexical_pipeline(SCOPE, spec)
    assert pipeline is not None
    should = _search_stage(pipeline)["compound"]["should"]
    assert should == [
        {
            "geoWithin": {
                "path": "address.location",
                "circle": {
                    "center": {"type": "Point", "coordinates": [lng, lat]},
                    "radius": 2000,
                },
            }
        }
    ]


def test_s04_ac20_zip_equals_on_both() -> None:
    coarse = LocationFilter(field="zip", values=("78734",))
    lex = lexical_pipeline(SCOPE, LexicalQuery(name_text="dana", coarse=coarse, limit=50))
    assert lex is not None
    assert {"equals": {"path": "zip", "value": "78734"}} in _search_stage(lex)["compound"]["filter"]
    vec = vector_pipeline(SCOPE, VectorQuery(vector=VECTOR, location=coarse))
    clauses = _vector_stage(vec)["filter"]["$and"]
    assert {"zip": {"$eq": "78734"}} in clauses
    assert not _mentions(vec, "geohash6")
    assert not _mentions(vec, "geohash5")

    city = LocationFilter(field="city", values=("Austin",))
    lex_city = lexical_pipeline(SCOPE, LexicalQuery(name_text="dana", coarse=city, limit=50))
    assert lex_city is not None
    assert {"equals": {"path": "city", "value": "Austin"}} in _search_stage(lex_city)["compound"][
        "filter"
    ]
    vec_city = vector_pipeline(SCOPE, VectorQuery(vector=VECTOR, location=city))
    assert {"city": {"$eq": "Austin"}} in _vector_stage(vec_city)["filter"]["$and"]


# ---------------------------------------------------------------- S04-AC-22, S04-AC-28


def test_s04_ac22_widened_uses_geohash5_path() -> None:
    plan = location_filter(_street_match())
    assert plan is not None
    spec = VectorQuery(vector=VECTOR, location=plan.vector)
    widened = apply_step(spec, WIDEN_GEOHASH5, plan)
    clauses = _vector_stage(vector_pipeline(SCOPE, widened))["filter"]["$and"]
    g5 = [c["geohash5"]["$in"] for c in clauses if "geohash5" in c]
    assert len(g5) == 1
    assert sorted(g5[0]) == sorted(geohash.cell_and_neighbours(scn.STREET_G6[:5]))
    assert not any("geohash6" in c for c in clauses)


def test_s04_ac28_num_candidates_200_limit_50() -> None:
    spec = VectorQuery(vector=VECTOR, num_candidates=NUM_CANDIDATES, limit=VECTOR_LIMIT)
    stage = _vector_stage(vector_pipeline(SCOPE, spec))
    assert stage["numCandidates"] == 200
    assert stage["limit"] == 50
    assert stage["index"] == "contact_chunks_vec"
    assert stage["path"] == "embedding"
    assert stage["queryVector"] == list(VECTOR)

    lex = lexical_pipeline(SCOPE, LexicalQuery(name_text="dana", limit=LEXICAL_LIMIT))
    assert lex is not None
    assert lex[1] == {"$limit": 50}


def test_s04_ac28_vector_candidates_clamped() -> None:
    spec = VectorQuery(vector=VECTOR, num_candidates=10000, limit=10000)
    stage = _vector_stage(vector_pipeline(SCOPE, spec))
    assert stage["limit"] <= stage["numCandidates"] <= 10000


# ---------------------------------------------------------------- S04-AC-29


def test_s04_ac29_projections_exclude_forbidden_fields() -> None:
    vec = vector_pipeline(SCOPE, VectorQuery(vector=VECTOR))
    vec_project = vec[1]["$project"]
    lex = lexical_pipeline(SCOPE, LexicalQuery(name_text="dana", limit=50))
    assert lex is not None
    lex_project = lex[2]["$project"]

    for projection in (vec_project, lex_project, CONTACT_PROJECTION, CHUNK_PROJECTION):
        included = {k for k, v in projection.items() if v not in (0, False)}
        assert not included & FORBIDDEN, projection
        assert projection["_id"] == 0

    chunk_fields = set(ChunkView.model_fields)
    assert chunk_fields <= {k for k, v in CHUNK_PROJECTION.items() if v == 1}
    assert chunk_fields <= set(vec_project)
    assert vec_project["score"] == {"$meta": "vectorSearchScore"}
    assert lex_project["score"] == {"$meta": "searchScore"}
    assert set(CONTACT_PROJECTION) == {"_id", "contact_id", "first_name", "last_name"}


def test_s04_ac29_hydrate_and_fetch_filters_are_scoped() -> None:
    assert hydrate_filter(SCOPE, ["c_a01", "c_a01", "c_a02"]) == {
        "contact_id": {"$in": ["c_a01", "c_a02"]},
        "tenant_id": "brk_001",
        "agent_ids": {"$in": ["agt_101", "agt_102"]},
    }
    assert chunk_fetch_filter(SCOPE, ["x:1:0"]) == {
        "chunk_id": {"$in": ["x:1:0"]},
        "tenant_id": "brk_001",
        "agent_ids": {"$in": ["agt_101", "agt_102"]},
    }


# ---------------------------------------------------------------- S04-AC-16


def test_s04_ac16_inclusive_date_range_as_utc_datetimes() -> None:
    spec = VectorQuery(
        vector=VECTOR,
        timeframe=DateRange(start=date(2025, 3, 1), end=date(2026, 6, 1)),
        features=("pool", "garage"),
    )
    clauses = _vector_stage(vector_pipeline(SCOPE, spec))["filter"]["$and"]
    dates = [c["event_date"] for c in clauses if "event_date" in c]
    assert dates == [
        {
            "$gte": datetime(2025, 3, 1, tzinfo=UTC),
            "$lt": datetime(2026, 6, 2, tzinfo=UTC),
        }
    ]
    for bound in dates[0].values():
        assert isinstance(bound, datetime)
        assert bound.utcoffset() is not None
    assert {"features": {"$in": ["pool", "garage"]}} in clauses


# ---------------------------------------------------------------- S04-AC-71, S04-AC-78


def _scope_part() -> dict[str, Any]:
    return {"tenant_id": "brk_001", "agent_ids": {"$in": ["agt_101", "agt_102"]}}


def test_s04_ac71_place_chunk_filter_shapes() -> None:
    plan = location_filter(_street_match())
    assert plan is not None
    cells6 = plan.vector
    assert cells6.field == "geohash6"
    assert len(cells6.values) == 9
    cells5 = LocationFilter(field="geohash5", values=plan.geohash5_cells)
    assert len(cells5.values) == 9
    zip_place = LocationFilter(field="zip", values=("40712",))
    city_place = LocationFilter(field="city", values=("Harrow Bay",))
    expected = [
        (cells6, {"geohash6": {"$in": list(cells6.values)}}),
        (cells5, {"geohash5": {"$in": list(cells5.values)}}),
        (zip_place, {"zip": {"$eq": "40712"}}),
        (city_place, {"city": {"$eq": "Harrow Bay"}}),
    ]
    for place, clause in expected:
        built = place_chunk_filter(SCOPE, place)
        assert built == {**_scope_part(), **clause}
        assert set(built) == {"tenant_id", "agent_ids", place.field}
        for key in _walk_keys(built):
            assert not key.startswith(("$search", "$vectorSearch")), key


def test_s04_ac71_projection_carries_every_place_chunk_field() -> None:
    assert set(PLACE_CHUNK_PROJECTION) - {"_id"} == set(PlaceChunk.model_fields)
    assert set(ChunkView.model_fields) <= set(PLACE_CHUNK_PROJECTION)
    assert "embedding" not in PLACE_CHUNK_PROJECTION
    assert PLACE_CHUNK_PROJECTION["_id"] == 0
    included = {k for k, v in PLACE_CHUNK_PROJECTION.items() if v not in (0, False)}
    assert not included & FORBIDDEN


def test_s04_ac78_place_chunk_filter_scope_inside() -> None:
    plan = location_filter(_street_match())
    assert plan is not None
    built = place_chunk_filter(SCOPE, plan.vector)
    assert built["tenant_id"] == SCOPE.tenant_id
    assert built["agent_ids"] == {"$in": list(SCOPE.visible_agent_ids)}
    assert "geohash6" in built  # one filter document: scope and place together
    hostile = 'Austin"}, {"$where": "1"}'
    injected = place_chunk_filter(SCOPE, LocationFilter(field="city", values=(hostile,)))
    assert injected == {**_scope_part(), "city": {"$eq": hostile}}
    assert _walk_keys(injected) == {"tenant_id", "agent_ids", "$in", "city", "$eq"}
    empty = scope_from_auth(scn.EMPTY_A)
    with pytest.raises(ValueError, match="no visible agents"):
        place_chunk_filter(empty, plan.vector)
