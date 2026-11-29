"""P04a-T5: the parse cache (S04-AC-13, S04-Q13)."""

from datetime import date

import pytest

from contact_search.adapters.fake_models import Delay
from contact_search.domain.models import ParsedQuery
from contact_search.query.parse_cache import PARSE_CACHE_SIZE, ParseCache
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import build_harness

TODAY = scn.TODAY
QUERY = "house with a pool near Lakeview Drive"


def test_s04_ac13_lru_unit() -> None:
    assert PARSE_CACHE_SIZE == 1024
    cache = ParseCache(max_entries=2)
    a, b, c = (ParsedQuery(semantic_text=t) for t in "abc")
    cache.put("a", TODAY, a)
    cache.put("b", TODAY, b)
    assert cache.get("a", TODAY) == a  # "a" is now most recently used
    cache.put("c", TODAY, c)
    assert cache.get("b", TODAY) is None
    assert cache.get("a", TODAY) == a
    assert cache.get("c", TODAY) == c
    assert cache.get("a", date(2026, 6, 2)) is None  # keyed by (query, today)
    assert len(cache) == 2
    with pytest.raises(ValueError, match="max_entries"):
        ParseCache(max_entries=0)


async def test_s04_ac13_same_query_twice_one_parse_call() -> None:
    h = build_harness()
    first = await h.search.search(scn.LEAD_A, QUERY)
    second = await h.search.search(scn.LEAD_A, QUERY)
    assert len(h.chat.parse_calls) == 1
    assert first.results == second.results


async def test_s04_ac13_shared_cache_different_today_calls_again() -> None:
    cache = ParseCache()
    h1 = build_harness(cache=cache)
    h2 = build_harness(cache=cache, today=date(2026, 6, 2))
    await h1.search.search(scn.LEAD_A, QUERY)
    await h1.search.search(scn.LEAD_A, QUERY)
    await h2.search.search(scn.LEAD_A, QUERY)
    assert len(h1.chat.parse_calls) == 1
    assert len(h2.chat.parse_calls) == 1
    assert len(cache) == 2


async def test_s04_ac13_eviction_after_1025_distinct_parses() -> None:
    h = build_harness()
    branch = h.search._branch
    queries = [f"pool near lakeview number {i}" for i in range(PARSE_CACHE_SIZE + 1)]
    for q in queries:
        deadline = branch.deadline() + 60
        await branch.parse_and_plan(q, search_id="sid", deadline=deadline)
    assert len(h.chat.parse_calls) == PARSE_CACHE_SIZE + 1
    assert len(h.cache) == PARSE_CACHE_SIZE
    await branch.parse_and_plan(queries[-1], search_id="sid", deadline=branch.deadline())
    assert len(h.chat.parse_calls) == PARSE_CACHE_SIZE + 1  # still cached
    await branch.parse_and_plan(queries[0], search_id="sid", deadline=branch.deadline())
    assert len(h.chat.parse_calls) == PARSE_CACHE_SIZE + 2  # evicted, so parsed again


@pytest.mark.parametrize(
    "scripted",
    [RuntimeError("model down"), Delay(1.0), "oops", [1, 2]],
    ids=["exception", "timeout", "malformed-str", "malformed-list"],
)
async def test_s04_ac13_failures_are_not_cached(scripted: object) -> None:
    h = build_harness(parse_script={QUERY: scripted}, parse_timeout_ms=20)
    await h.search.search(scn.LEAD_A, QUERY)
    await h.search.search(scn.LEAD_A, QUERY)
    assert len(h.chat.parse_calls) == 2
    assert len(h.cache) == 0
