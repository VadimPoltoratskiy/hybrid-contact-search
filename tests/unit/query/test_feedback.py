"""P04a-T7: click/open feedback (S04-AC-39, D12)."""

import pytest

from contact_search.query.explain import NotFound
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import build_harness


async def test_s04_ac39_valid_click_recorded_with_now() -> None:
    h = build_harness()
    response = await h.search.search(scn.LEAD_A, "Pedersen")
    await h.feedback.record_event(scn.LEAD_A, response.search_id, "click", scn.DANA)
    record = await h.log.get_search(response.search_id)
    assert record is not None
    ((event),) = record.events
    assert (event.type, event.contact_id, event.at) == ("click", scn.DANA, scn.NOW)


async def test_s04_ac39_foreign_search_and_unknown_contact_not_found() -> None:
    h = build_harness()
    response = await h.search.search(scn.LEAD_A, "Pedersen")
    for auth, sid, contact in (
        (scn.LEAD_B, response.search_id, scn.DANA),
        (scn.RESTRICTED_A, response.search_id, scn.DANA),
        (scn.LEAD_A, "0" * 32, scn.DANA),
        (scn.LEAD_A, response.search_id, scn.MARIA),
    ):
        with pytest.raises(NotFound):
            await h.feedback.record_event(auth, sid, "open", contact)
    assert h.log.events[response.search_id] == []
    assert [c for c in h.log.calls if c[0] == "append_event"] == []


async def test_s04_ac39_repeated_events_both_recorded() -> None:
    h = build_harness()
    response = await h.search.search(scn.LEAD_A, "Pedersen")
    for _ in range(2):
        await h.feedback.record_event(scn.LEAD_A, response.search_id, "open", scn.DANA)
    assert [e.type for e in h.log.events[response.search_id]] == ["open", "open"]
