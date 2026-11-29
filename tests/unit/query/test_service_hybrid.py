"""P04a-T6: the hybrid path (AC-2, AC-7, S04-AC-10, S04-AC-12, S04-AC-25..S04-AC-28)."""

import re

from contact_search.api.schemas import search_response_json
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
