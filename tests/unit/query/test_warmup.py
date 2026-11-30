"""P04g-T5: startup model warm-up in the query layer (S04-AC-59..S04-AC-62, ADR-014).

Hermetic: the scenario harness and test-local stubborn fakes only (TEST-01).
"""

import asyncio
import logging
from dataclasses import astuple

import pytest

from contact_search.adapters.fake_models import Delay
from contact_search.query.warmup import (
    WARMUP_EMBED_TEXT,
    WARMUP_QUERY,
    WARMUP_TIMEOUT_S,
    warm_up_models,
)
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import build_harness, comparable
from tests.fakes.search.geocoder import FakeGeocoder
from tests.unit.query.test_degraded_place import DEGRADE_PLACES, StubbornChat
from tests.unit.query.test_location_fallback import POOL_QUERY

_STANDARD_ATTRS = set(logging.LogRecord("x", logging.INFO, "x", 0, "x", None, None).__dict__) | {
    "message",
    "asctime",
}


def _warmup_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "event", None) == "model_warmup_failed"]


def _rendered(record: logging.LogRecord) -> str:
    """The message plus the structured extras the record carries."""
    extras = {k: v for k, v in record.__dict__.items() if k not in _STANDARD_ATTRS}
    return record.getMessage() + repr(extras)


# ---------------------------------------------------------------- S04-AC-59


async def test_s04_ac59_one_parse_and_one_embed_call() -> None:
    h = build_harness()
    await h.search.warm_up()
    assert h.chat.parse_calls == [(WARMUP_QUERY, scn.TODAY)]
    assert h.embedder.calls == [("embed_query", WARMUP_EMBED_TEXT)]
    assert WARMUP_TIMEOUT_S == 10.0


async def test_s04_ac59_bound_cuts_slow_call() -> None:
    h = build_harness(parse_script={WARMUP_QUERY: Delay(30.0)})
    loop = asyncio.get_running_loop()
    started = loop.time()
    status = await asyncio.wait_for(
        warm_up_models(h.chat, h.embedder, today=scn.TODAY, timeout_s=0.05), 2.0
    )
    assert status == {"parse": "timeout", "embed": "ok"}
    assert loop.time() - started < 1.0

    stubborn = StubbornChat()
    started = loop.time()
    try:
        status = await asyncio.wait_for(
            warm_up_models(stubborn, h.embedder, today=scn.TODAY, timeout_s=0.05), 2.0
        )
        elapsed = loop.time() - started
    finally:
        stubborn.release.set()
        for _ in range(5):
            await asyncio.sleep(0)
    assert status == {"parse": "timeout", "embed": "ok"}
    assert elapsed < 1.0


async def test_s04_ac59_fixed_texts_hold_no_data() -> None:
    scenario = scn.build()
    names = {
        part.lower()
        for contact in scenario.contacts
        for part in (contact["first_name"], contact["last_name"])
        if part
    }
    ids = {scn.TENANT_A, scn.TENANT_B} | {
        agent for contact in scenario.contacts for agent in contact["agent_ids"]
    }
    geocoder = FakeGeocoder(DEGRADE_PLACES)
    for text in (WARMUP_QUERY, WARMUP_EMBED_TEXT):
        words = set(text.lower().split())
        assert not words & names, text
        assert not any(i in text for i in ids), text
        assert await geocoder.find_places(text) == [], text


# ---------------------------------------------------------------- S04-AC-60


async def test_s04_ac60_failures_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="contact_search")
    h = build_harness(
        parse_script={WARMUP_QUERY: RuntimeError("sk-test secret prompt")},
        embedder_mode="delay",
        embed_delay_s=1.0,
    )
    status = await asyncio.wait_for(
        warm_up_models(h.chat, h.embedder, today=scn.TODAY, timeout_s=0.05), 2.0
    )
    assert status == {"parse": "error", "embed": "timeout"}
    records = _warmup_records(caplog)
    assert sorted(
        (r.__dict__["call"], r.__dict__["cause"], r.__dict__["error_type"]) for r in records
    ) == [
        ("embed", "timeout", "TimeoutError"),
        ("parse", "error", "RuntimeError"),
    ]
    secrets = {WARMUP_QUERY, WARMUP_EMBED_TEXT, "sk-test", "secret prompt"}
    settings_values = {str(v) for v in astuple(h.settings)}
    for record in caplog.records:
        flat = _rendered(record)
        for needle in secrets:
            assert needle not in flat
        extras = {k: v for k, v in record.__dict__.items() if k not in _STANDARD_ATTRS}
        for value in extras.values():
            assert str(value) not in settings_values, value


# ---------------------------------------------------------------- S04-AC-61


async def test_s04_ac61_warm_up_leaves_no_search_state() -> None:
    h = build_harness()
    await h.search.warm_up()
    assert len(h.cache) == 0
    assert h.log.records == {}
    assert h.store.calls == []
    response = await h.search.search(scn.LEAD_A, WARMUP_QUERY)
    assert response.query_class == "descriptive"
    assert len(h.chat.parse_calls) == 2  # the warm-up parse was not cached

    warmed, fresh = build_harness(), build_harness()
    await warmed.search.warm_up()
    assert comparable(await warmed.search.search(scn.LEAD_A, POOL_QUERY)) == comparable(
        await fresh.search.search(scn.LEAD_A, POOL_QUERY)
    )


# ---------------------------------------------------------------- S04-AC-62


async def test_s04_ac62_flag_off_makes_no_call() -> None:
    h = build_harness(semantic_enabled=False)
    await h.search.warm_up()
    assert h.model_calls() == 0
