"""P04a-T5, P04d-T2: the semantic branch.

AC-4, AC-5, AC-9, S04-AC-6, S04-AC-15..23, S04-AC-35..37, S04-AC-50, S04-AC-53 (ADR-013).
"""

import logging
from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest

from contact_search.adapters.fake_models import Delay, HashingEmbedder, HeuristicChatModel
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain import geohash
from contact_search.domain.models import (
    ContactLink,
    GeoCircle,
    LocationFilter,
    SecurityScope,
    StoreError,
    VectorHit,
    VectorQuery,
)
from contact_search.domain.security import scope_from_auth
from contact_search.query.parse_cache import ParseCache
from contact_search.query.semantic import (
    LEXICAL_LIMIT,
    NUM_CANDIDATES,
    VECTOR_LIMIT,
    Degraded,
    SemanticBranch,
    SemanticOutcome,
)
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import build_harness
from tests.fakes.search.geocoder import FakeGeocoder
from tests.fakes.search.models import EmbedMode, FaultyEmbedder, RecordingChatModel
from tests.fakes.search.stores import InMemorySearchStore

SCOPE = scope_from_auth(scn.LEAD_A)
POOL_QUERY = "house with a pool near Lakeview Drive"
PLACE_FREE_QUERY = "house with a pool near the old quarry"  # names no gazetteer place
FULL_QUERY = "house with a pool near Lakeview Drive last spring"


@dataclass
class Parts:
    branch: SemanticBranch
    store: InMemorySearchStore
    chat: RecordingChatModel
    embedder: FaultyEmbedder
    geocoder: FakeGeocoder


def make_branch(
    *,
    parse_script: dict[str, Any] | None = None,
    embedder_mode: EmbedMode = "ok",
    embed_delay_s: float = 0.0,
    store_kwargs: dict[str, Any] | None = None,
    geocoder: FakeGeocoder | None = None,
    parse_timeout_ms: int = 200,
    search_timeout_ms: int = 1000,
    today: date = scn.TODAY,
    cache: ParseCache | None = None,
) -> Parts:
    store = InMemorySearchStore.from_scenario(**(store_kwargs or {}))
    chat = RecordingChatModel(
        HeuristicChatModel(
            Gazetteer.from_entries(scn.gazetteer_entries()), parse_script=parse_script
        )
    )
    embedder = FaultyEmbedder(HashingEmbedder(scn.DIMS), embedder_mode, delay_s=embed_delay_s)
    geo = geocoder or FakeGeocoder(scn.gazetteer_entries())
    branch = SemanticBranch(
        store,
        chat,
        embedder,
        geo,
        parse_timeout_ms=parse_timeout_ms,
        search_timeout_ms=search_timeout_ms,
        embed_dims=scn.DIMS,
        link_confidence_min=0.9,
        today=today,
        cache=cache,
    )
    return Parts(branch, store, chat, embedder, geo)


async def _run(
    parts: Parts, query: str, scope: SecurityScope = SCOPE
) -> SemanticOutcome | Degraded:
    return await parts.branch.run(scope, query, search_id="sid-1")


def _records(caplog: pytest.LogCaptureFixture, event: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "event", None) == event]


def _synthetic_hits(n: int) -> list[VectorHit]:
    return [
        VectorHit(
            chunk_id=f"crm_activity:{9000 + i}:0",
            doc_id=f"crm_activity:{9000 + i}",
            source="crm_activity",
            event_date=date(2026, 1, 1),
            text="synthetic",
            score=0.5,
        )
        for i in range(n)
    ]


# ---------------------------------------------------------------- AC-4, S04-AC-15, S04-AC-17


async def test_ac04_drops_logged_with_search_id(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="contact_search.query")
    raw = {
        "location_text": "Lakeview",
        "property": {"features": ["pool", "moat"], "color": "crimson"},
        "tenant_id": "brk_999",
        "semantic_text": "pool",
    }
    parts = make_branch(parse_script={POOL_QUERY: raw})
    outcome = await _run(parts, POOL_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    drops = _records(caplog, "parse_field_dropped")
    assert {(r.field, r.reason) for r in drops} == {
        ("tenant_id", "unknown_field"),
        ("property.color", "unknown_field"),
        ("property.features[1]", "not_allowed"),
    }
    assert all(r.search_id == "sid-1" for r in drops)
    for record in caplog.records:
        flat = record.getMessage() + repr(record.__dict__)
        for value in ("brk_999", "moat", "crimson"):
            assert value not in flat


async def test_s04_ac15_malformed_continues_not_degraded(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="contact_search.query")
    for scripted in ("oops", [1, 2], '{"broken'):
        caplog.clear()
        parts = make_branch(parse_script={POOL_QUERY: scripted})
        outcome = await _run(parts, POOL_QUERY)
        assert isinstance(outcome, SemanticOutcome)
        assert len(_records(caplog, "parse_malformed")) == 1
        assert _records(caplog, "parse_field_dropped") == []
        assert _records(caplog, "search_degraded") == []
        assert parts.embedder.calls == [("embed_query", POOL_QUERY)]
        spec = parts.store.calls_to("vector_search")[0].arg
        # The query names Lakeview Drive, so the gazetteer fallback supplies it (S04-AC-54).
        assert spec.location is not None
        assert spec.location.field == "geohash6"
        assert set(spec.location.values) == set(geohash.cell_and_neighbours(scn.STREET_G6))
        assert len(spec.location.values) == 9
        assert spec.features == ()
        assert spec.timeframe is None


async def test_s04_ac17_embed_receives_normalised_query() -> None:
    parts = make_branch(parse_script={POOL_QUERY: {"semantic_text": "x" * 301}})
    await _run(parts, POOL_QUERY)
    assert parts.embedder.calls == [("embed_query", POOL_QUERY)]
    kept = make_branch(parse_script={POOL_QUERY: {"semantic_text": "a pool house"}})
    await _run(kept, POOL_QUERY)
    assert kept.embedder.calls == [("embed_query", "a pool house")]


# ---------------------------------------------------------------- location: AC-5, S04-AC-19..21


async def test_s04_ac21_atlantis_and_geocoder_error(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="contact_search.query")
    raw = {"name_fragment": "Dana", "location_text": "Atlantis"}
    parts = make_branch(parse_script={PLACE_FREE_QUERY: raw})
    outcome = await _run(parts, PLACE_FREE_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.location_plan is None
    assert outcome.vector_spec.location is None
    assert outcome.lexical_spec is not None
    assert outcome.lexical_spec.near is None
    assert outcome.lexical_spec.coarse is None
    dropped = [(r.field, r.reason) for r in _records(caplog, "parse_field_dropped")]
    assert dropped == [("location_text", "not_geocodable")]

    caplog.clear()
    failing = FakeGeocoder(scn.gazetteer_entries(), raise_for={"Lakeview"})
    parts = make_branch(
        parse_script={PLACE_FREE_QUERY: {"location_text": "Lakeview"}}, geocoder=failing
    )
    outcome = await _run(parts, PLACE_FREE_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.vector_spec.location is None
    assert outcome.lexical_spec is None
    assert failing.calls == ["Lakeview"]
    dropped = [(r.field, r.reason) for r in _records(caplog, "parse_field_dropped")]
    assert dropped == [("location_text", "not_geocodable")]

    # As amended: the gazetteer fallback (S04-AC-54) supplies a place the query text names.
    caplog.clear()
    parts = make_branch(parse_script={POOL_QUERY: raw})
    outcome = await _run(parts, POOL_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.location_source == "gazetteer_fallback"
    assert outcome.vector_spec.location is not None
    first = parts.store.calls_to("vector_search")[0].arg
    assert first.location.field == "geohash6"
    assert set(first.location.values) == set(geohash.cell_and_neighbours(scn.STREET_G6))
    assert outcome.lexical_spec is not None
    assert outcome.lexical_spec.near == GeoCircle(
        lat=scn.STREET_POINT[0], lng=scn.STREET_POINT[1], radius_m=2000
    )
    assert outcome.lexical_spec.name_text == "Dana"
    dropped = [(r.field, r.reason) for r in _records(caplog, "parse_field_dropped")]
    assert dropped == [("location_text", "not_geocodable")]


async def test_ac05_vector_spec_holds_nine_cells() -> None:
    parts = make_branch()
    outcome = await _run(parts, POOL_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    first = parts.store.calls_to("vector_search")[0].arg
    assert first.location.field == "geohash6"
    assert set(first.location.values) == set(geohash.cell_and_neighbours(scn.STREET_G6))
    assert len(first.location.values) == 9


async def test_ac05_coarse_zip_and_not_geocodable() -> None:
    parts = make_branch()
    await _run(parts, "condo with a garage in 78734")
    first = parts.store.calls_to("vector_search")[0].arg
    assert first.location == LocationFilter(field="zip", values=("78734",))
    atlantis = make_branch(parse_script={PLACE_FREE_QUERY: {"location_text": "Atlantis"}})
    await _run(atlantis, PLACE_FREE_QUERY)
    assert all(c.arg.location is None for c in atlantis.store.calls_to("vector_search"))


async def test_s04_ac19_lexical_spec_point_radius() -> None:
    parts = make_branch()
    outcome = await _run(parts, POOL_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.lexical_spec is not None
    assert outcome.lexical_spec.near == GeoCircle(
        lat=scn.STREET_POINT[0], lng=scn.STREET_POINT[1], radius_m=2000
    )
    assert outcome.lexical_spec.name_text is None
    assert outcome.lexical_spec.limit == LEXICAL_LIMIT == 50


async def test_s04_ac20_zip_on_both_retrievers() -> None:
    raw = {"name_fragment": "Dana Pedersen", "location_text": "78734"}
    parts = make_branch(parse_script={"Dana Pedersen in 78734": raw})
    outcome = await _run(parts, "Dana Pedersen in 78734")
    assert isinstance(outcome, SemanticOutcome)
    zip_filter = LocationFilter(field="zip", values=("78734",))
    assert outcome.lexical_spec is not None
    assert outcome.lexical_spec.coarse == zip_filter
    assert outcome.lexical_spec.near is None
    assert outcome.lexical_spec.name_text == "Dana Pedersen"
    assert all(c.arg.location == zip_filter for c in parts.store.calls_to("vector_search"))


# ---------------------------------------------------------------- relaxation: S04-AC-22, S04-AC-23


async def test_s04_ac22_three_steps_four_calls() -> None:
    def script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
        return [] if query.features else _synthetic_hits(3)

    parts = make_branch(store_kwargs={"vector_script": script})
    outcome = await _run(parts, FULL_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.relaxations == ("drop_timeframe", "widen_geohash5", "drop_features")
    calls = parts.store.calls_to("vector_search")
    assert len(calls) == outcome.vector_calls == 4
    assert len({c.arg.vector for c in calls}) == 1
    assert [c.arg.location.field for c in calls] == ["geohash6", "geohash6", "geohash5", "geohash5"]
    assert calls[0].arg.timeframe is not None
    assert calls[1].arg.timeframe is None
    assert calls[2].arg.features == ("pool",)
    assert calls[3].arg.features == ()
    assert outcome.embed_calls == 1
    assert len(parts.embedder.calls) == 1


async def test_s04_ac22_one_step_two_calls() -> None:
    def script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
        return [] if query.timeframe is not None else _synthetic_hits(12)

    parts = make_branch(store_kwargs={"vector_script": script})
    outcome = await _run(parts, "notes from last spring")
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.relaxations == ("drop_timeframe",)
    assert len(parts.store.calls_to("vector_search")) == 2


async def test_s04_ac22_threshold_met_no_relaxation() -> None:
    parts = make_branch(store_kwargs={"vector_script": lambda s, q: _synthetic_hits(10)})
    outcome = await _run(parts, FULL_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.relaxations == ()
    assert len(parts.store.calls_to("vector_search")) == 1


async def test_s04_ac23_scope_and_zip_unchanged() -> None:
    raw = {
        "location_text": "78734",
        "property": {"features": ["garage"]},
        "timeframe": {"from": "2026-03-01", "to": "2026-05-31"},
    }
    parts = make_branch(
        parse_script={"condo with a garage in 78734": raw},
        store_kwargs={"vector_script": lambda s, q: []},
    )
    outcome = await _run(parts, "condo with a garage in 78734")
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.relaxations == ("drop_timeframe", "drop_features")
    calls = parts.store.calls_to("vector_search")
    assert len(calls) == 3
    assert all(c.scope == SCOPE for c in calls)
    assert all(c.arg.location == LocationFilter(field="zip", values=("78734",)) for c in calls)
    assert all((c.arg.num_candidates, c.arg.limit) == (NUM_CANDIDATES, VECTOR_LIMIT) for c in calls)


# ---------------------------------------------------------------- degradation: AC-9, S04-AC-35..37


async def test_s04_ac35_embed_delay_over_search_timeout(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="contact_search.query")
    parts = make_branch(embedder_mode="delay", embed_delay_s=5.0, search_timeout_ms=50)
    outcome = await _run(parts, POOL_QUERY)
    assert isinstance(outcome, Degraded)
    assert (outcome.cause, outcome.stage) == ("timeout", "embed")
    assert parts.store.calls_to("vector_search") == []
    records = _records(caplog, "search_degraded")
    assert [(r.cause, r.stage) for r in records] == [("timeout", "embed")]


async def test_s04_ac35_parse_timeout_zero_degrades_without_call() -> None:
    parts = make_branch(parse_timeout_ms=0)
    outcome = await _run(parts, POOL_QUERY)
    assert isinstance(outcome, Degraded)
    assert outcome.cause == "timeout"
    assert parts.chat.parse_calls == []
    assert parts.embedder.calls == []
    assert parts.store.calls == []


async def test_ac09_parse_delay_exception_and_embed_exception_degrade() -> None:
    delayed = make_branch(parse_script={POOL_QUERY: Delay(5.0)}, parse_timeout_ms=20)
    outcome = await _run(delayed, POOL_QUERY)
    assert isinstance(outcome, Degraded)
    assert (outcome.cause, outcome.stage) == ("timeout", "parse")

    failing = make_branch(parse_script={POOL_QUERY: RuntimeError("provider down")})
    outcome = await _run(failing, POOL_QUERY)
    assert isinstance(outcome, Degraded)
    assert (outcome.cause, outcome.stage) == ("error", "parse")

    embed_fail = make_branch(embedder_mode="raise")
    outcome = await _run(embed_fail, POOL_QUERY)
    assert isinstance(outcome, Degraded)
    assert (outcome.cause, outcome.stage) == ("error", "embed")
    for parts in (delayed, failing, embed_fail):
        assert parts.store.calls_to("vector_search") == []


@pytest.mark.parametrize("case", ["vector_error", "wrong_length", "nan"])
async def test_s04_ac36_vector_error_wrong_length_nan_degrade(case: str) -> None:
    if case == "vector_error":
        parts = make_branch(store_kwargs={"raise_on": {"vector_search": StoreError("vector")}})
    else:
        parts = make_branch(embedder_mode="wrong_length" if case == "wrong_length" else "nan")
    outcome = await _run(parts, POOL_QUERY)
    assert isinstance(outcome, Degraded)
    assert outcome.cause == "error"
    assert parts.store.calls_to("hydrate_contacts") == []


async def test_s04_ac37_hydration_store_error_propagates() -> None:
    parts = make_branch(store_kwargs={"raise_on": {"hydrate_contacts": StoreError("hydrate")}})
    with pytest.raises(StoreError):
        await _run(parts, POOL_QUERY)


# ---------------------------------------------------------------- S04-AC-6, S04-AC-44


async def test_s04_ac6_unhydrated_contact_not_semantic() -> None:
    restricted = scope_from_auth(scn.RESTRICTED_A)
    parts = make_branch()
    outcome = await _run(
        parts, "Email from Priya about selling her townhouse with a pool", restricted
    )
    assert isinstance(outcome, SemanticOutcome)
    assert scn.CROSS_VISIBILITY_CHUNK in {h.chunk_id for h in outcome.hits}
    assert scn.PRIYA in outcome.grouping.contacts
    assert scn.PRIYA not in {ref.contact_id for ref in outcome.hydrated}
    assert parts.store.calls_to("hydrate_contacts")[0].scope == restricted
    lead_ids = {h.chunk_id for h in outcome.grouping.lead_candidates}
    assert scn.CROSS_VISIBILITY_CHUNK not in lead_ids


async def test_s04_ac44_parse_called_with_normalised_query_and_today() -> None:
    h = build_harness()
    await h.search.search(scn.LEAD_A, "  house  with a pool\tnear Lakeview\u200b Drive ")
    assert h.chat.parse_calls == [(POOL_QUERY, scn.TODAY)]
    other_day = build_harness(today=date(2026, 7, 15))
    await other_day.search.search(scn.LEAD_A, POOL_QUERY)
    assert other_day.chat.parse_calls == [(POOL_QUERY, date(2026, 7, 15))]


# ---------------------------------------------------------- tiered union: S04-AC-50, S04-AC-53


def _vh(chunk_id: str, score: float, contact_id: str | None = None) -> VectorHit:
    links = (
        ()
        if contact_id is None
        else (ContactLink(contact_id=contact_id, confidence=1.0, method="email"),)
    )
    return VectorHit(
        chunk_id=chunk_id,
        doc_id=chunk_id.rsplit(":", 1)[0],
        source="showing_notes",
        event_date=date(2026, 4, 1),
        text="synthetic",
        links=links,
        score=score,
    )


def _batch(prefix: str, n: int, score: float = 0.5) -> list[VectorHit]:
    return [_vh(f"showing_notes:{prefix}{i:02d}:0", score) for i in range(n)]


def _full_query_call(query: VectorQuery) -> int:
    """The call index of a ``FULL_QUERY`` vector call, read from the query shape only."""
    assert query.location is not None
    if query.timeframe is not None:
        return 0
    if query.location.field == "geohash6":
        return 1
    return 2 if query.features else 3


async def test_s04_ac50_hits_tagged_by_call_order() -> None:
    def script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
        call = _full_query_call(query)
        return [_vh(f"showing_notes:t{call}:0", 0.1 + 0.2 * call)]

    parts = make_branch(store_kwargs={"vector_script": script})
    outcome = await _run(parts, FULL_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.relaxations == ("drop_timeframe", "widen_geohash5", "drop_features")
    assert [h.tier for h in outcome.hits] == [0, 1, 2, 3]
    assert [h.chunk_id for h in outcome.hits] == [f"showing_notes:t{i}:0" for i in range(4)]
    assert [h.score for h in outcome.hits] == [0.1 + 0.2 * i for i in range(4)]


async def test_s04_ac50_union_not_last_call() -> None:
    strict = "listing_descriptions:S:0"

    def script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
        assert query.location is not None
        if query.location.field == "geohash6":
            return [_vh(strict, 0.76, scn.PRIYA)]
        if query.features:
            return [_vh("showing_notes:one:0", 0.90, scn.DANA)]
        return [_vh("showing_notes:two:0", 0.95, scn.LEE)]

    parts = make_branch(store_kwargs={"vector_script": script})
    outcome = await _run(parts, POOL_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.relaxations == ("widen_geohash5", "drop_features")
    by_id = {h.chunk_id: h for h in outcome.hits}
    assert by_id[strict].tier == 0
    assert by_id[strict].score == 0.76
    assert outcome.hits[0].chunk_id == strict
    assert outcome.grouping.contacts[scn.PRIYA].best_tier == 0
    assert set(outcome.grouping.contacts) == {scn.PRIYA, scn.DANA, scn.LEE}


async def test_s04_ac50_union_capped_at_vector_limit() -> None:
    def script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
        if query.timeframe is not None:
            return _batch("t0x", 9, 0.1)
        return [_vh(f"showing_notes:t1x{i:02d}:0", 0.9 - i * 0.001) for i in range(50)]

    parts = make_branch(store_kwargs={"vector_script": script})
    outcome = await _run(parts, "notes from last spring")
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.relaxations == ("drop_timeframe",)
    assert len(outcome.hits) == VECTOR_LIMIT == 50
    assert [h.tier for h in outcome.hits[:9]] == [0] * 9
    assert {h.chunk_id for h in outcome.hits[:9]} == {h.chunk_id for h in _batch("t0x", 9)}
    assert [h.chunk_id for h in outcome.hits[9:]] == [
        f"showing_notes:t1x{i:02d}:0" for i in range(41)
    ]


async def test_s04_ac50_no_relaxation_single_tier() -> None:
    hits = _synthetic_hits(10)
    parts = make_branch(store_kwargs={"vector_script": lambda s, q: list(reversed(hits))})
    outcome = await _run(parts, FULL_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.relaxations == ()
    assert all(h.tier == 0 for h in outcome.hits)
    untiered = sorted(hits, key=lambda h: (-h.score, h.chunk_id))
    assert [h.hit for h in outcome.hits] == untiered


async def test_s04_ac53_threshold_counts_latest_call_not_union() -> None:
    def script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
        call = _full_query_call(query)
        return _batch(f"c{call}x", 6 if call == 0 else 5)

    parts = make_branch(store_kwargs={"vector_script": script})
    outcome = await _run(parts, FULL_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.relaxations == ("drop_timeframe", "widen_geohash5", "drop_features")
    calls = parts.store.calls_to("vector_search")
    assert len(calls) == outcome.vector_calls == 4
    assert outcome.embed_calls == 1
    assert len(parts.embedder.calls) == 1
    assert len({c.arg.vector for c in calls}) == 1
    assert len(outcome.hits) == 6 + 3 * 5


async def test_s04_ac53_stops_when_latest_call_meets_threshold() -> None:
    def script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
        return _batch("a", 3) if query.timeframe is not None else _batch("b", 10)

    parts = make_branch(store_kwargs={"vector_script": script})
    outcome = await _run(parts, FULL_QUERY)
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.relaxations == ("drop_timeframe",)
    assert len(parts.store.calls_to("vector_search")) == outcome.vector_calls == 2
    assert [h.tier for h in outcome.hits] == [0] * 3 + [1] * 10


async def test_s04_ac53_scope_and_zip_unchanged_with_tiers() -> None:
    raw = {
        "location_text": "78734",
        "property": {"features": ["garage"]},
        "timeframe": {"from": "2026-03-01", "to": "2026-05-31"},
    }

    def script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
        call = 0 if query.timeframe is not None else 1 if query.features else 2
        return [_vh(f"showing_notes:z{call}:0", 0.9 - 0.1 * call)]

    parts = make_branch(
        parse_script={"condo with a garage in 78734": raw},
        store_kwargs={"vector_script": script},
    )
    outcome = await _run(parts, "condo with a garage in 78734")
    assert isinstance(outcome, SemanticOutcome)
    assert outcome.relaxations == ("drop_timeframe", "drop_features")
    calls = parts.store.calls_to("vector_search")
    assert len(calls) == 3
    assert all(c.scope == SCOPE for c in calls)
    assert all(c.arg.location == LocationFilter(field="zip", values=("78734",)) for c in calls)
    assert all((c.arg.num_candidates, c.arg.limit) == (NUM_CANDIDATES, VECTOR_LIMIT) for c in calls)
    assert [h.tier for h in outcome.hits] == [0, 1, 2]


async def test_s04_ac53_later_call_error_still_degrades() -> None:
    def script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
        if query.features == ():
            raise StoreError("vector")
        return _batch("e", 2)

    parts = make_branch(store_kwargs={"vector_script": script})
    outcome = await _run(parts, POOL_QUERY)
    assert isinstance(outcome, Degraded)
    assert (outcome.cause, outcome.stage) == ("error", "vector")
    assert len(parts.store.calls_to("vector_search")) == 3
    assert parts.store.calls_to("hydrate_contacts") == []
