"""P04a-T7: grounded, scoped explain (AC-8, AC-3, S04-AC-30..S04-AC-33, S04-AC-40, S04-AC-44)."""

import inspect
import json
import logging
from typing import Any

import pytest

from contact_search.adapters.fake_models import Delay
from contact_search.adapters.openai_models import explain_messages
from contact_search.domain.models import (
    AuthContext,
    EvidencePassage,
    SearchRecord,
    SearchRecordResult,
    SearchResponse,
)
from contact_search.domain.security import scope_from_auth
from contact_search.query.explain import ExplainService, ExplanationUnavailable, NotFound
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import Harness, build_harness
from tests.fakes.search.stores import InMemorySearchLog

POOL_QUERY = "house with a pool near Lakeview Drive"


def _evidence(response: SearchResponse, contact_id: str) -> list[str]:
    result = next(r for r in response.results if r.contact_id == contact_id)
    return [p.chunk_id for p in result.evidence]


async def _searched(**kwargs: Any) -> tuple[Harness, SearchResponse, list[str]]:
    h = build_harness(**kwargs)
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    evidence = _evidence(response, scn.DANA)
    assert evidence
    return h, response, evidence


async def _write_record(
    log: InMemorySearchLog, auth: AuthContext, contact_id: str, chunk_ids: tuple[str, ...]
) -> str:
    record = SearchRecord(
        search_id="f" * 32,
        user_id=auth.user_id,
        tenant_id=auth.tenant_id,
        created_at=scn.NOW,
        query_class="descriptive",
        degraded=False,
        relaxations=(),
        query_text="crafted",
        results=(SearchRecordResult(contact_id=contact_id, evidence_chunk_ids=chunk_ids),),
        possible_new_lead_chunk_ids=(),
    )
    await log.write_search(record)
    return record.search_id


def _stored_text(h: Harness, chunk_id: str) -> str:
    return str(h.store.chunks[chunk_id]["text"])


# ---------------------------------------------------------------- AC-8, AC-3


async def test_ac08_no_explain_call_during_search() -> None:
    h, _, _ = await _searched()
    await h.search.search(scn.LEAD_A, "house with a pool near Lakeview Drive last spring")
    assert h.chat.explain_calls == []


async def test_ac08_explain_uses_store_passages_and_cites_subset() -> None:
    h, response, evidence = await _searched()
    explanation = await h.explain.explain(scn.LEAD_A, response.search_id, scn.DANA, evidence)
    ((query, passages),) = h.chat.explain_calls
    assert query == POOL_QUERY
    assert [p.chunk_id for p in passages] == evidence
    assert all(p.text == _stored_text(h, p.chunk_id) for p in passages)
    assert explanation.citations
    assert set(explanation.citations) <= set(evidence)
    assert "\n" not in explanation.text
    assert len(explanation.text) <= 300


async def test_ac03_explain_restricted_agent_foreign_chunks_filtered() -> None:
    h = build_harness()
    query = "Sam Rivera toured the house on Lakeview Drive with a pool"
    response = await h.search.search(scn.RESTRICTED_A, query)
    sam = _evidence(response, scn.SAM_A)
    assert sam == [scn.SAM_A_CHUNK]
    explanation = await h.explain.explain(
        scn.RESTRICTED_A, response.search_id, scn.SAM_A, [scn.SAM_A_CHUNK, scn.DANA_POOL_CHUNK]
    )
    assert explanation.citations == (scn.SAM_A_CHUNK,)
    assert h.store.calls_to("fetch_chunks")[-1].arg == (scn.SAM_A_CHUNK,)

    # A record that lists another agent's chunk as evidence: the scoped fetch drops it.
    sid = await _write_record(h.log, scn.RESTRICTED_A, scn.SAM_A, (scn.DANA_POOL_CHUNK,))
    with pytest.raises(NotFound):
        await h.explain.explain(scn.RESTRICTED_A, sid, scn.SAM_A, [scn.DANA_POOL_CHUNK])
    fetch = h.store.calls_to("fetch_chunks")[-1]
    assert fetch.scope == scope_from_auth(scn.RESTRICTED_A)
    assert len(h.chat.explain_calls) == 1


# ---------------------------------------------------------------- S04-AC-30


async def test_s04_ac30_chunk_not_in_evidence_discarded_before_fetch() -> None:
    h, response, evidence = await _searched()
    foreign = scn.TWO_CELLS_AWAY_CHUNK  # Lee's evidence, not Dana's
    await h.explain.explain(scn.LEAD_A, response.search_id, scn.DANA, [evidence[0], foreign])
    (fetch,) = h.store.calls_to("fetch_chunks")
    assert fetch.arg == (evidence[0],)
    with pytest.raises(NotFound):
        await h.explain.explain(scn.LEAD_A, response.search_id, scn.DANA, [foreign])
    assert len(h.store.calls_to("fetch_chunks")) == 1


async def test_s04_ac30_repointed_link_discarded() -> None:
    h, response, evidence = await _searched()
    h.store.chunks[evidence[0]]["links"] = [
        {"contact_id": scn.LEE, "confidence": 1.0, "method": "email"}
    ]
    explanation = await h.explain.explain(scn.LEAD_A, response.search_id, scn.DANA, evidence)
    ((_, passages),) = h.chat.explain_calls
    assert evidence[0] not in [p.chunk_id for p in passages]
    assert evidence[0] not in explanation.citations
    for chunk_id in evidence:  # weaken every remaining link below the minimum
        h.store.chunks[chunk_id]["links"] = [
            {"contact_id": scn.DANA, "confidence": 0.5, "method": "email"}
        ]
    with pytest.raises(NotFound):
        await h.explain.explain(scn.LEAD_A, response.search_id, scn.DANA, evidence)


def test_s04_ac30_signature_takes_ids_only() -> None:
    params = list(inspect.signature(ExplainService.explain).parameters)
    assert params == ["self", "auth", "search_id", "contact_id", "chunk_ids"]


# ---------------------------------------------------------------- S04-AC-31


async def test_s04_ac31_unknown_foreign_user_foreign_tenant_out_of_scope_contact() -> None:
    h, response, evidence = await _searched()
    sid = response.search_id
    cases = [
        (scn.LEAD_A, "0" * 32, scn.DANA, evidence),  # unknown search
        (scn.RESTRICTED_A, sid, scn.DANA, evidence),  # same tenant, other user
        (scn.LEAD_B, sid, scn.DANA, evidence),  # other tenant
    ]
    for auth, search_id, contact_id, chunk_ids in cases:
        with pytest.raises(NotFound):
            await h.explain.explain(auth, search_id, contact_id, chunk_ids)
    # Out-of-scope contact: PRIYA is visible only to agt_101.
    crafted = await _write_record(h.log, scn.RESTRICTED_A, scn.PRIYA, (scn.CROSS_VISIBILITY_CHUNK,))
    with pytest.raises(NotFound):
        await h.explain.explain(scn.RESTRICTED_A, crafted, scn.PRIYA, [scn.CROSS_VISIBILITY_CHUNK])
    assert h.store.calls_to("fetch_chunks") == []
    assert h.chat.explain_calls == []


# ---------------------------------------------------------------- S04-AC-32


async def test_s04_ac32_unknown_citation_dropped_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="contact_search.query")
    scripted = {"text": "Matched.", "citations": [scn.DANA_POOL_CHUNK, "bogus:1:0"]}
    h, response, evidence = await _searched(explain_script={POOL_QUERY: scripted})
    assert scn.DANA_POOL_CHUNK in evidence
    explanation = await h.explain.explain(scn.LEAD_A, response.search_id, scn.DANA, evidence)
    assert explanation.citations == (scn.DANA_POOL_CHUNK,)
    dropped = [r for r in caplog.records if getattr(r, "event", None) == "explain_citation_dropped"]
    assert len(dropped) == 1
    assert (dropped[0].__dict__["field"], dropped[0].__dict__["reason"]) == (
        "citations",
        "not_allowed",
    )
    assert "bogus" not in repr(dropped[0].__dict__)


async def test_s04_ac32_no_citation_left_is_unavailable() -> None:
    h, response, evidence = await _searched(
        explain_script={POOL_QUERY: {"text": "Matched.", "citations": ["bogus:1:0"]}}
    )
    with pytest.raises(ExplanationUnavailable):
        await h.explain.explain(scn.LEAD_A, response.search_id, scn.DANA, evidence)


async def test_s04_ac32_long_multiline_text_one_line() -> None:
    text = "\n".join(["Seller near Lakeview with a pool."] * 40)
    assert len(text) > 1000
    scripted = {"text": text, "citations": [scn.DANA_POOL_CHUNK]}
    h, response, evidence = await _searched(explain_script={POOL_QUERY: scripted})
    explanation = await h.explain.explain(scn.LEAD_A, response.search_id, scn.DANA, evidence)
    assert "\n" not in explanation.text
    assert len(explanation.text) <= 300


@pytest.mark.parametrize("scripted", [Delay(5.0), RuntimeError("openai gpt-4.1-mini failed")])
async def test_s04_ac32_delay_or_exception_unavailable(scripted: object) -> None:
    h, response, evidence = await _searched(explain_script={POOL_QUERY: scripted})
    fast = ExplainService(
        h.store, h.log, h.chat, semantic_enabled=True, search_timeout_ms=30, link_confidence_min=0.9
    )
    with pytest.raises(ExplanationUnavailable):
        await fast.explain(scn.LEAD_A, response.search_id, scn.DANA, evidence)


# ---------------------------------------------------------------- S04-AC-33, S04-AC-40, S04-AC-44


async def test_s04_ac33_flag_off_not_found_no_calls() -> None:
    h = build_harness(semantic_enabled=False)
    sid = await _write_record(h.log, scn.LEAD_A, scn.DANA, (scn.DANA_POOL_CHUNK,))
    calls_before = list(h.log.calls)
    with pytest.raises(NotFound):
        await h.explain.explain(scn.LEAD_A, sid, scn.DANA, [scn.DANA_POOL_CHUNK])
    assert h.log.calls == calls_before
    assert h.store.calls == []
    assert h.chat.explain_calls == []


async def test_s04_ac40_explain_after_failed_write_not_found() -> None:
    log = InMemorySearchLog(raise_on_write=RuntimeError("down"))
    h = build_harness(log=log)
    response = await h.search.search(scn.LEAD_A, POOL_QUERY)
    evidence = _evidence(response, scn.DANA)
    log.raise_on_write = None
    with pytest.raises(NotFound):
        await h.explain.explain(scn.LEAD_A, response.search_id, scn.DANA, evidence)
    assert h.chat.explain_calls == []


async def test_s04_ac44_explain_passages_labelled_by_chunk_id() -> None:
    h, response, evidence = await _searched()
    await h.explain.explain(scn.LEAD_A, response.search_id, scn.DANA, evidence)
    ((query, passages),) = h.chat.explain_calls
    assert all(isinstance(p, EvidencePassage) for p in passages)
    assert [p.chunk_id for p in passages] == evidence
    (_, system), (_, human) = explain_messages(query, passages)
    assert "DATA" in system
    for p in passages:
        assert f"<passage id={json.dumps(p.chunk_id)}>{json.dumps(p.text)}</passage>" in human
    assert human.startswith("<query>" + json.dumps(query) + "</query>")
