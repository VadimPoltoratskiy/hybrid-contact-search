"""P04a-T6: degraded fallback and store errors (AC-9, S04-AC-34, S04-AC-36, S04-AC-37).

P04g-T4: ``QUERY`` names no gazetteer place, so the degraded response is exactly the baseline
(S04-AC-65); the place variant lives in ``test_degraded_place.py`` (S04-AC-63, ADR-014).
"""

import logging
from typing import Any

import pytest

from contact_search.adapters.fake_models import Delay
from contact_search.domain.models import SearchResponse, StoreError
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import build_harness, comparable

QUERY = "Dana Pedersen house with a pool"


async def _baseline(query: str = QUERY) -> SearchResponse:
    return (await build_harness().search.run(scn.LEAD_A, query, "lexical")).response


FAILURES: list[tuple[str, dict[str, Any]]] = [
    ("parse_delay", {"parse_script": {QUERY: Delay(5.0)}, "parse_timeout_ms": 20}),
    ("parse_exception", {"parse_script": {QUERY: RuntimeError("provider down")}}),
    ("embed_exception", {"embedder_mode": "raise"}),
    ("parse_timeout_zero", {"parse_timeout_ms": 0}),
]


@pytest.mark.parametrize(("case", "kwargs"), FAILURES, ids=[c for c, _ in FAILURES])
async def test_ac09_degraded_equals_baseline(case: str, kwargs: dict[str, Any]) -> None:
    h = build_harness(**kwargs)
    response = await h.search.search(scn.LEAD_A, QUERY)
    baseline = await _baseline()
    assert response.degraded is True
    assert response.query_class == "descriptive"
    assert response.results == baseline.results
    assert response.results  # the baseline finds contacts for this query
    assert {c.scope for c in h.store.calls} == {h.store.calls[0].scope}


async def test_ac09_lexical_store_error_is_503_not_degraded() -> None:
    h = build_harness(store_kwargs={"raise_on": {"lexical_search": StoreError("lexical")}})
    with pytest.raises(StoreError):
        await h.search.search(scn.LEAD_A, "Pedersen")
    with pytest.raises(StoreError):
        await h.search.search(scn.LEAD_A, QUERY)
    assert h.log.records == {}


async def test_s04_ac34_degraded_shape_and_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="contact_search.query")
    h = build_harness(parse_script={QUERY: RuntimeError("secret provider text")})
    response = await h.search.search(scn.LEAD_A, QUERY)
    expected = comparable(await _baseline())
    expected["degraded"] = True
    assert comparable(response) == expected
    assert response.relaxations == ()
    assert response.possible_new_leads == ()
    assert all(r.evidence == () for r in response.results)
    degraded = [r for r in caplog.records if getattr(r, "event", None) == "search_degraded"]
    assert len(degraded) == 1
    assert degraded[0].__dict__["cause"] == "error"
    assert degraded[0].__dict__["search_id"] == response.search_id
    for record in caplog.records:
        flat = record.getMessage() + repr(record.__dict__)
        assert QUERY not in flat
        assert "secret provider text" not in flat


@pytest.mark.parametrize("case", ["vector_error", "wrong_length", "nan"])
async def test_s04_ac36_vector_error_degrades_response(case: str) -> None:
    if case == "vector_error":
        h = build_harness(store_kwargs={"raise_on": {"vector_search": StoreError("not queryable")}})
    else:
        h = build_harness(embedder_mode="wrong_length" if case == "wrong_length" else "nan")
    response = await h.search.search(scn.LEAD_A, QUERY)
    assert response.degraded is True
    assert response.results == (await _baseline()).results


async def test_s04_ac37_lexical_error_raises_store_error() -> None:
    h = build_harness(
        store_kwargs={
            "raise_on": {"lexical_search": StoreError("lexical")},
            "delay_s": {"vector_search": 0.2},
        }
    )
    with pytest.raises(StoreError):
        await h.search.search(scn.LEAD_A, QUERY)
    assert ("end", "vector_search") not in h.store.timeline  # semantic task was cancelled
    assert h.log.records == {}

    hydrate = build_harness(store_kwargs={"raise_on": {"hydrate_contacts": StoreError("hydrate")}})
    with pytest.raises(StoreError):
        await hydrate.search.search(scn.LEAD_A, QUERY)
