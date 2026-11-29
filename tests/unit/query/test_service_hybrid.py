"""P04a-T6, P04c-T2: the hybrid path and its lexical fusion mode.

AC-2, AC-7, S04-AC-10, S04-AC-12, S04-AC-25..S04-AC-28, S04-AC-47..S04-AC-49 (ADR-003 amendment).
"""

import re
from datetime import date
from typing import Any

import pytest

from contact_search.adapters.fake_models import Scripted
from contact_search.api.schemas import search_response_json
from contact_search.domain import fusion
from contact_search.domain.models import (
    ContactLink,
    LexicalHit,
    LexicalQuery,
    ParsedQuery,
    SearchResponse,
    SecurityScope,
    VectorHit,
    VectorQuery,
)
from contact_search.query import service as service_module
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import build_harness

POOL_QUERY = "house with a pool near Lakeview Drive"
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

    # (c) a failed parse degrades to the positional baseline.
    degraded = _harness(RuntimeError("parse failed"))
    response = await degraded.search.search(scn.LEAD_A, POOL_QUERY)
    assert response.degraded is True
    assert _summary(response) == BASELINE_EXPECTED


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
