"""P04a-T6, P04c-T2, P04d-T3: the hybrid path, its lexical fusion mode and tiered relaxation.

AC-2, AC-7, S04-AC-10, S04-AC-12, S04-AC-25..S04-AC-28, S04-AC-47..S04-AC-49 (ADR-003 amendment),
S04-AC-50..S04-AC-53 (ADR-013).
"""

import re
from datetime import date
from typing import Any, Literal

import pytest

from contact_search.adapters.fake_models import Scripted
from contact_search.api.schemas import search_response_json
from contact_search.domain import fusion
from contact_search.domain.models import (
    ContactLink,
    LexicalHit,
    LexicalQuery,
    LocationFilter,
    ParsedQuery,
    PlaceChunk,
    SearchResponse,
    SecurityScope,
    StoreError,
    VectorHit,
    VectorQuery,
)
from contact_search.query import service as service_module
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import build_harness

POOL_QUERY = "house with a pool near Lakeview Drive"
PLACE_FREE_QUERY = "house with a pool near the old quarry"
FULL_QUERY = "house with a pool near Lakeview Drive last spring"


async def test_ac02_descriptive_one_parse_and_parallel_retrievers() -> None:
    h = build_harness(store_kwargs={"delay_s": {"lexical_search": 0.05, "vector_search": 0.05}})
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    assert response.query_class == "descriptive"
    assert len(h.chat.parse_calls) == 1
    timeline = h.store.timeline
    first_end = min(i for i, (event, _) in enumerate(timeline) if event == "end")
    assert timeline.index(("start", "lexical_search")) < first_end
    assert timeline.index(("start", "vector_search")) < first_end


async def test_ac07_semantic_contacts_have_1_to_3_evidence() -> None:
    h = build_harness()
    body = search_response_json(await h.search.search(scn.LEAD_A, POOL_QUERY))
    semantic = [r for r in body["results"] if "semantic_rank" in r]
    assert semantic
    for result in semantic:
        assert 1 <= len(result["evidence"]) <= 3
        for passage in result["evidence"]:
            assert passage["source"]
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", passage["event_date"])


async def test_s04_ac10_no_fragment_no_fine_point_skips_lexical() -> None:
    h = build_harness()
    response = await h.search.search(scn.LEAD_A, "condo with a garage in 78734")
    assert h.store.calls_to("lexical_search") == []
    assert h.store.calls_to("vector_search")
    assert response.results
    assert all(r.lexical_rank is None for r in response.results)


async def test_s04_ac12_budget_with_three_relaxations() -> None:
    h = build_harness()
    response = await h.search.search(scn.LEAD_A, FULL_QUERY)
    assert response.relaxations == ("drop_timeframe", "widen_geohash5", "drop_features")
    assert len(h.chat.parse_calls) <= 1
    assert len(h.embedder.calls) == 1
    assert h.chat.explain_calls == []
    assert len(h.store.calls_to("vector_search")) == 4
    assert len(h.store.calls_to("lexical_search")) == 1  # relaxation never touches lexical


async def test_s04_ac25_weak_contact_only_if_lexical() -> None:
    h = build_harness()
    by_name = await h.search.search(scn.LEAD_A, "Owen Brooks open house pool")
    owen = next(r for r in by_name.results if r.contact_id == scn.OWEN)
    assert owen.lexical_rank is not None
    assert owen.semantic_rank is None
    assert owen.evidence == ()
    assert scn.WEAK_CHUNK in {p.chunk_id for p in by_name.possible_new_leads}

    no_lexical = await h.search.search(scn.LEAD_A, POOL_QUERY)
    assert scn.OWEN not in {r.contact_id for r in no_lexical.results}
    assert scn.WEAK_CHUNK in {p.chunk_id for p in no_lexical.possible_new_leads}


async def test_s04_ac26_leads_in_response() -> None:
    h = build_harness()
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    lead_ids = [p.chunk_id for p in response.possible_new_leads]
    assert {scn.UNLINKED_CHUNK, scn.WEAK_CHUNK} <= set(lead_ids)
    assert len(lead_ids) <= 5
    body = search_response_json(response)
    leads_json = repr(body["possible_new_leads"])
    assert scn.OWEN not in leads_json
    assert "contact_id" not in leads_json
    evidence_ids = {p.chunk_id for r in response.results for p in r.evidence}
    assert evidence_ids.isdisjoint(lead_ids)


async def test_s04_ac27_lexical_only_empty_evidence() -> None:
    h = build_harness()
    response = await h.search.search(scn.LEAD_A, "Owen Brooks open house pool")
    lexical_only = [r for r in response.results if r.semantic_rank is None]
    assert lexical_only
    assert all(r.evidence == () for r in lexical_only)
    full = await h.search.search(scn.LEAD_A, POOL_QUERY)
    maria = next(r for r in full.results if r.contact_id == scn.MARIA)
    assert len(maria.evidence) == 3
    assert {p.chunk_id for p in maria.evidence} <= set(scn.MARIA_CHUNKS)


async def test_s04_ac28_limits_sent_to_store() -> None:
    h = build_harness()
    await h.search.search(scn.LEAD_A, FULL_QUERY)
    assert [c.arg.limit for c in h.store.calls_to("lexical_search")] == [50]
    vector_calls = h.store.calls_to("vector_search")
    assert vector_calls
    assert all((c.arg.num_candidates, c.arg.limit) == (200, 50) for c in vector_calls)


# ---------------------------------------------------------------- P04c: lexical fusion modes

A, B, C, D = scn.DANA, scn.LEE, scn.MARIA, scn.PRIYA
BASE_RAW: dict[str, Any] = {"location_text": "Lakeview Drive", "semantic_text": "a place"}
CONTENT_EXTRAS: list[dict[str, Any]] = [
    {"property": {"features": ["pool"]}},
    {"property": {"type": "house"}},
    {"property": {"beds": 0}},
    {"intent": "seller"},
    {"timeframe": {"from": "2026-03-01", "to": "2026-05-31"}},
]


def _lexical_script(scope: SecurityScope, query: LexicalQuery) -> list[LexicalHit]:
    return [
        LexicalHit(contact_id=cid, first_name="First", last_name=cid, score=1.0)
        for cid in (A, B, C)
    ]


def _vector_hit(chunk_id: str, contact_id: str, score: float) -> VectorHit:
    return VectorHit(
        chunk_id=chunk_id,
        doc_id=chunk_id.rsplit(":", 1)[0],
        source="showing_notes",
        event_date=date(2026, 4, 1),
        text=f"note about {contact_id}",
        links=(ContactLink(contact_id=contact_id, confidence=1.0, method="email"),),
        score=score,
    )


def _vector_script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
    return [
        _vector_hit("showing_notes:9001:0", C, 0.9),
        _vector_hit("showing_notes:9002:0", D, 0.8),
    ]


def _harness(raw: Scripted, **overrides: Any) -> Any:
    return build_harness(
        parse_script={POOL_QUERY: raw} if raw is not None else None,
        store_kwargs={"lexical_script": _lexical_script, "vector_script": _vector_script},
        rrf_k=60,
        **overrides,
    )


def _summary(response: SearchResponse) -> list[tuple[str, float, int | None, int | None]]:
    return [(r.contact_id, r.score, r.lexical_rank, r.semantic_rank) for r in response.results]


SET_EXPECTED = [
    (C, 1 / 61 + 1 / 61, 3, 1),
    (A, 1 / 61, 1, None),
    (B, 1 / 61, 2, None),
    (D, 1 / 62, None, 2),
]


@pytest.mark.parametrize("extra", CONTENT_EXTRAS, ids=lambda e: next(iter(e)))
async def test_s04_ac47_content_drops_geo_list(extra: dict[str, Any]) -> None:
    h = _harness({**BASE_RAW, **extra})
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    assert response.query_class == "descriptive"
    assert _summary(response) == [(C, 0.0 + 1 / 61, 3, 1), (D, 0.0 + 1 / 62, None, 2)]
    ids = {r.contact_id for r in response.results}
    assert A not in ids
    assert B not in ids
    assert len(h.store.calls_to("lexical_search")) == 1
    assert all(len(r.evidence) >= 1 for r in response.results)


async def test_s04_ac48_place_only_set() -> None:
    h = _harness(dict(BASE_RAW))
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    assert _summary(response) == SET_EXPECTED
    by_id = {r.contact_id: r for r in response.results}
    assert [p.chunk_id for p in by_id[C].evidence] == ["showing_notes:9001:0"]
    assert [p.chunk_id for p in by_id[D].evidence] == ["showing_notes:9002:0"]
    assert by_id[A].evidence == ()
    assert by_id[B].evidence == ()


async def test_s04_ac49_name_fragment_positional() -> None:
    h = _harness({**BASE_RAW, "name_fragment": "Dana", "property": {"features": ["pool"]}})
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    (lexical_call,) = h.store.calls_to("lexical_search")
    assert lexical_call.arg.name_text is not None
    assert lexical_call.arg.near is not None
    assert _summary(response) == [
        (C, 1 / 63 + 1 / 61, 3, 1),
        (A, 1 / 61, 1, None),
        (B, 1 / 62, 2, None),
        (D, 1 / 62, None, 2),
    ]


async def test_s04_ac49_dropped_content_is_place_only() -> None:
    h = _harness({**BASE_RAW, "intent": "landlord"})
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    assert _summary(response) == SET_EXPECTED


BASELINE_EXPECTED = [(A, 1 / 61, 1, None), (B, 1 / 62, 2, None), (C, 1 / 63, 3, None)]


async def test_s04_ac49_baseline_and_flag_off_unchanged() -> None:
    explicit = fusion.rrf([A, B, C], [], k=60, lexical_fusion="positional")
    assert [(e.contact_id, e.score, e.lexical_rank, None) for e in explicit] == BASELINE_EXPECTED

    # (a) flag off: the content query runs the baseline, positional, no semantic part.
    off = _harness({**BASE_RAW, "property": {"features": ["pool"]}}, semantic_enabled=False)
    response = await off.search.search(scn.LEAD_A, POOL_QUERY)
    assert _summary(response) == BASELINE_EXPECTED
    assert all(r.evidence == () for r in response.results)
    assert off.store.calls_to("vector_search") == []

    # (b) a name-class query is positional.
    named = _harness(None)
    response = await named.search.search(scn.LEAD_A, "Pedersen")
    assert response.query_class == "name"
    assert _summary(response) == BASELINE_EXPECTED

    # (c) a failed parse of a place-free query degrades to the positional baseline (S04-AC-65).
    degraded = build_harness(
        parse_script={PLACE_FREE_QUERY: RuntimeError("parse failed")},
        store_kwargs={"lexical_script": _lexical_script, "vector_script": _vector_script},
        rrf_k=60,
    )
    response = await degraded.search.search(scn.LEAD_A, PLACE_FREE_QUERY)
    assert response.degraded is True
    assert _summary(response) == BASELINE_EXPECTED

    # (d) a failed parse of a query naming a place, whose chunk lookup fails, falls back to the
    # baseline fused with the place set (S04-AC-76, S04-AC-64, ADR-014): the script returns
    # [A, B, C] for both lexical calls.
    place = build_harness(
        parse_script={POOL_QUERY: RuntimeError("parse failed")},
        store_kwargs={
            "lexical_script": _lexical_script,
            "vector_script": _vector_script,
            "raise_on": {"chunks_at_place": StoreError("chunk query")},
        },
        rrf_k=60,
    )
    response = await place.search.search(scn.LEAD_A, POOL_QUERY)
    assert response.degraded is True
    assert len(place.store.calls_to("chunks_at_place")) == 1
    assert _summary(response) == [
        (A, 1 / 61 + 1 / 61, 1, None),
        (B, 1 / 62 + 1 / 61, 2, None),
        (C, 1 / 63 + 1 / 61, 3, None),
    ]

    # (e) the same degraded query with a working chunk lookup fuses the baseline with the
    # positional chunk-contact list (S04-AC-75, ADR-015): C's chunk matches pool and house
    # (count 2), B's matches pool (count 1).
    def place_chunks(scope: SecurityScope, place: LocationFilter) -> list[PlaceChunk]:
        def chunk(chunk_id: str, contact_id: str, **fields: Any) -> PlaceChunk:
            return PlaceChunk(
                chunk_id=chunk_id,
                doc_id=chunk_id.rsplit(":", 1)[0],
                source="showing_notes",
                event_date=date(2026, 4, 1),
                text=f"note about {contact_id}",
                links=(ContactLink(contact_id=contact_id, confidence=1.0, method="email"),),
                **fields,
            )

        return [
            chunk("showing_notes:9102:0", B, features=("pool",)),
            chunk("showing_notes:9101:0", C, features=("pool",), property_type="house"),
        ]

    chunked = build_harness(
        parse_script={POOL_QUERY: RuntimeError("parse failed")},
        store_kwargs={
            "lexical_script": _lexical_script,
            "vector_script": _vector_script,
            "place_chunk_script": place_chunks,
        },
        rrf_k=60,
    )
    response = await chunked.search.search(scn.LEAD_A, POOL_QUERY)
    assert response.degraded is True
    assert _summary(response) == [
        (C, 1 / 63 + 1 / 61, 1, None),
        (B, 1 / 62 + 1 / 62, 2, None),
        (A, 1 / 61, 3, None),
    ]
    by_id = {r.contact_id: r for r in response.results}
    assert [p.chunk_id for p in by_id[C].evidence] == ["showing_notes:9101:0"]
    assert [p.chunk_id for p in by_id[B].evidence] == ["showing_notes:9102:0"]
    assert by_id[A].evidence == ()


async def test_s04_ac49_choice_spy_receives_parse_and_clauses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def spy(*args: Any, **kwargs: Any) -> fusion.LexicalFusion:
        calls.append((args, kwargs))
        return fusion.choose_lexical_fusion(*args, **kwargs)

    monkeypatch.setattr(service_module, "choose_lexical_fusion", spy)

    content = _harness({**BASE_RAW, "property": {"features": ["pool"]}})
    response = await content.search.search(scn.LEAD_A, POOL_QUERY)
    assert [r.contact_id for r in response.results] == [C, D]
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert kwargs == {}
    assert len(args) == 2
    parsed, lexical = args
    assert type(parsed) is ParsedQuery
    assert type(lexical) is LexicalQuery
    assert parsed.property.features == ("pool",)
    assert lexical.near is not None
    assert lexical.name_text is None

    calls.clear()
    await _harness(None).search.search(scn.LEAD_A, "Pedersen")
    off = _harness({**BASE_RAW, "property": {"features": ["pool"]}}, semantic_enabled=False)
    await off.search.search(scn.LEAD_A, POOL_QUERY)
    await _harness(RuntimeError("parse failed")).search.search(scn.LEAD_A, POOL_QUERY)
    assert calls == []


# ---------------------------------------------------------------- P04d: tiered relaxation

SourceKind = Literal["showing_notes", "listing_descriptions"]


def _tier_hit(
    chunk_id: str,
    contact_id: str | None,
    score: float,
    *,
    confidence: float = 1.0,
    source: SourceKind = "showing_notes",
) -> VectorHit:
    links = (
        ()
        if contact_id is None
        else (ContactLink(contact_id=contact_id, confidence=confidence, method="email"),)
    )
    return VectorHit(
        chunk_id=chunk_id,
        doc_id=chunk_id.rsplit(":", 1)[0],
        source=source,
        event_date=date(2026, 4, 1),
        text=f"passage {chunk_id}",
        links=links,
        score=score,
    )


STRICT_ID = "listing_descriptions:L-1104:0"
TIER1_ID = "listing_descriptions:L-1029:0"
LOOSE1_ID = "showing_notes:84410:0"
LOOSE2_ID = "showing_notes:84015:0"
STRICT = _tier_hit(STRICT_ID, scn.PRIYA, 0.7635, source="listing_descriptions")
TIER1 = _tier_hit(TIER1_ID, scn.MARIA, 0.7629, source="listing_descriptions")
LOOSE1 = _tier_hit(LOOSE1_ID, scn.DANA, 0.7737)
LOOSE2 = _tier_hit(LOOSE2_ID, scn.LEE, 0.7636)
H007_RAW: dict[str, Any] = {
    "location_text": "Lakeview Drive",
    "property": {"features": ["pool"]},
    "semantic_text": "pool house",
}
H007_ORDER = [scn.PRIYA, scn.MARIA, scn.DANA, scn.LEE]


def _h007_script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
    assert query.location is not None
    if query.location.field == "geohash6":  # call 0, tier 0
        return [STRICT]
    if query.features:  # call 1 (widen_geohash5), tier 1
        return [STRICT, TIER1]
    return [LOOSE1, LOOSE2, STRICT, TIER1]  # call 2 (drop_features), tier 2


def _h007_harness() -> Any:
    return build_harness(
        parse_script={POOL_QUERY: H007_RAW},
        store_kwargs={"vector_script": _h007_script},
        rrf_k=60,
    )


async def test_s04_ac51_h007_strict_tier_outranks_looser_hits() -> None:
    h = _h007_harness()
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    assert response.relaxations == ("widen_geohash5", "drop_features")
    assert len(h.store.calls_to("vector_search")) == 3
    assert len(h.embedder.calls) == 1
    assert len(h.store.calls_to("lexical_search")) == 1
    # Untiered (last call only, by score) this was [DANA, LEE, PRIYA, MARIA] (H-007).
    assert [r.contact_id for r in response.results] == H007_ORDER
    assert [r.semantic_rank for r in response.results] == [1, 2, 3, 4]
    # Place-only lexical list plus content: S04-AC-47 "ignored", so only the semantic term.
    assert [r.score for r in response.results] == [0.0 + 1 / (60 + i) for i in range(1, 5)]
    assert response.results[0].evidence[0].chunk_id == STRICT_ID


PLACE_RAW: dict[str, Any] = {"location_text": "Lakeview Drive", "semantic_text": "a place"}
PRIYA_CHUNK = _tier_hit(STRICT_ID, D, 0.70, source="listing_descriptions")
DANA_CHUNK = _tier_hit(LOOSE1_ID, A, 0.90)


def _place_script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
    assert query.location is not None
    if query.location.field == "geohash6":
        return [PRIYA_CHUNK]
    return [DANA_CHUNK, PRIYA_CHUNK]


def _place_harness(raw: dict[str, Any]) -> Any:
    return build_harness(
        parse_script={POOL_QUERY: raw},
        store_kwargs={"lexical_script": _lexical_script, "vector_script": _place_script},
        rrf_k=60,
    )


async def test_s04_ac51_set_fusion_uses_tiered_semantic_ranks() -> None:
    h = _place_harness(dict(PLACE_RAW))
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    assert response.relaxations == ("widen_geohash5",)
    assert len(h.store.calls_to("vector_search")) == 2
    by_id = {r.contact_id: r for r in response.results}
    assert by_id[D].semantic_rank == 1
    assert by_id[A].semantic_rank == 2
    # Untiered, DANA would be semantic rank 1 and score 1/61 + 1/61.
    assert [(r.contact_id, r.score) for r in response.results] == [
        (A, 0.0 + 1 / 61 + 1 / 62),
        (B, 0.0 + 1 / 61),
        (C, 0.0 + 1 / 61),
        (D, 0.0 + 1 / 61),
    ]


async def test_s04_ac51_positional_fusion_uses_tiered_semantic_ranks() -> None:
    h = _place_harness({**PLACE_RAW, "name_fragment": "Dana"})
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    (lexical_call,) = h.store.calls_to("lexical_search")
    assert lexical_call.arg.name_text is not None
    by_id = {r.contact_id: r for r in response.results}
    assert (by_id[A].lexical_rank, by_id[A].semantic_rank) == (1, 2)
    assert by_id[A].score == 0.0 + 1 / 61 + 1 / 62
    assert by_id[D].semantic_rank == 1
    assert by_id[D].score == 0.0 + 1 / 61


def _evidence_script(scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
    assert query.location is not None
    if query.location.field == "geohash6":  # tier 0
        return [
            _tier_hit("showing_notes:p-t0:0", D, 0.50),
            _tier_hit("showing_notes:w-t0:0", D, 0.40, confidence=0.85),
        ]
    if query.features:  # tier 1
        return []
    return [  # tier 2
        _tier_hit("showing_notes:p-t2a:0", D, 0.90),
        _tier_hit("showing_notes:p-t2b:0", D, 0.80),
        _tier_hit("showing_notes:p-t2c:0", D, 0.70),
        _tier_hit("showing_notes:u-t2:0", None, 0.95),
        _tier_hit("showing_notes:p-t0:0", D, 0.99),
    ]


async def test_s04_ac52_evidence_and_leads_tier_order_in_response() -> None:
    h = build_harness(
        parse_script={POOL_QUERY: H007_RAW},
        store_kwargs={"vector_script": _evidence_script},
        rrf_k=60,
    )
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    assert response.relaxations == ("widen_geohash5", "drop_features")
    (priya,) = response.results
    assert priya.contact_id == D
    evidence = [p.chunk_id for p in priya.evidence]
    assert evidence == ["showing_notes:p-t0:0", "showing_notes:p-t2a:0", "showing_notes:p-t2b:0"]
    leads = [p.chunk_id for p in response.possible_new_leads]
    assert leads == ["showing_notes:w-t0:0", "showing_notes:u-t2:0"]
    leads_json = repr(search_response_json(response)["possible_new_leads"])
    assert D not in leads_json
    assert "contact_id" not in leads_json
    record = h.log.records[response.search_id]
    assert [r.contact_id for r in record.results] == [D]
    assert list(record.results[0].evidence_chunk_ids) == evidence
    assert list(record.possible_new_lead_chunk_ids) == leads


def _comparable(response: SearchResponse) -> dict[str, Any]:
    body = search_response_json(response)
    body.pop("search_id")
    return body


async def test_s04_ac50_tiered_response_deterministic() -> None:
    first = await _h007_harness().search.search(scn.LEAD_A, POOL_QUERY)
    second = await _h007_harness().search.search(scn.LEAD_A, POOL_QUERY)
    assert first.search_id != second.search_id
    assert _comparable(first) == _comparable(second)
    assert (first.query_class, first.degraded, first.relaxations) == (
        second.query_class,
        second.degraded,
        second.relaxations,
    )
    assert [r.contact_id for r in first.results] == H007_ORDER
    assert first.results == second.results
    assert first.possible_new_leads == second.possible_new_leads


async def test_s04_ac53_trace_relaxations_unchanged() -> None:
    h = _h007_harness()
    run = await h.search.run(scn.LEAD_A, POOL_QUERY, "hybrid")
    assert run.trace["relaxations"] == ["widen_geohash5", "drop_features"]
    assert list(run.response.relaxations) == run.trace["relaxations"]
    last = h.store.calls_to("vector_search")[-1].arg.location
    assert last is not None
    assert last.field == "geohash5"
    trace_filter = run.trace["filter"]
    assert isinstance(trace_filter, dict)
    assert trace_filter["location"] == {"geohash5": list(last.values)}
    semantic = await _h007_harness().search.run(scn.LEAD_A, POOL_QUERY, "semantic")
    assert [r.contact_id for r in semantic.response.results] == H007_ORDER
