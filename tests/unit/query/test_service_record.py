"""P04a-T6: the search record (S04-AC-38, S04-AC-40, D12)."""

import logging
import re

import pytest

from tests.fakes.search import scenario as scn
from tests.fakes.search.app import build_harness
from tests.fakes.search.stores import InMemorySearchLog

POOL_QUERY = "house with a pool near Lakeview Drive"


async def test_s04_ac38_record_fields() -> None:
    h = build_harness()
    name = await h.search.search(scn.LEAD_A, "Pedersen")
    descriptive = await h.search.search(scn.LEAD_A, "  house with a pool near   Lakeview Drive ")
    assert len(h.log.records) == 2
    name_record = h.log.records[name.search_id]
    assert name_record.query_class == "name"
    assert name_record.query_text is None
    record = h.log.records[descriptive.search_id]
    assert (record.user_id, record.tenant_id) == (scn.LEAD_A.user_id, scn.LEAD_A.tenant_id)
    assert record.created_at == scn.NOW
    assert record.query_class == "descriptive"
    assert record.degraded is False
    assert record.query_text == POOL_QUERY
    assert record.relaxations == descriptive.relaxations
    assert [r.contact_id for r in record.results] == [r.contact_id for r in descriptive.results]
    for stored, returned in zip(record.results, descriptive.results, strict=True):
        assert stored.evidence_chunk_ids == tuple(p.chunk_id for p in returned.evidence)
    assert record.possible_new_lead_chunk_ids == tuple(
        p.chunk_id for p in descriptive.possible_new_leads
    )
    assert record.events == ()
    # eval mode writes no record
    await h.search.run(scn.LEAD_A, POOL_QUERY, "hybrid")
    assert len(h.log.records) == 2


async def test_s04_ac38_search_ids_unique_128bit() -> None:
    h = build_harness()
    ids = [(await h.search.search(scn.LEAD_A, "Pedersen")).search_id for _ in range(1000)]
    assert len(set(ids)) == 1000
    assert all(re.fullmatch(r"[0-9a-f]{32}", sid) for sid in ids)


async def test_s04_ac40_write_failure_still_returns(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="contact_search.query")
    log = InMemorySearchLog(raise_on_write=RuntimeError("write failed: " + POOL_QUERY))
    h = build_harness(log=log)
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    assert response.results
    failures = [r for r in caplog.records if getattr(r, "event", None) == "search_log_write_failed"]
    assert len(failures) == 1
    assert failures[0].__dict__["search_id"] == response.search_id
    assert failures[0].__dict__["error_type"] == "RuntimeError"
    for record in caplog.records:
        assert POOL_QUERY not in record.getMessage() + repr(record.__dict__)
    assert log.records == {}
