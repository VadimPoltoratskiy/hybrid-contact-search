"""P05-T5: modes through the real P04a query service over the fakes (S05-AC-8..12, 27, 28)."""

from types import SimpleNamespace

import pytest

from contact_search.adapters.fake_models import Delay
from contact_search.domain.models import StoreError
from contact_search.domain.security import scope_from_auth
from contact_search.eval.golden import GoldenRow
from contact_search.eval.modes import new_lead_hit, run_mode, score_row, team_lead_for
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import build_harness

POOL = "house with a pool near Lakeview Drive"
MIXED = "Dana Pedersen house with a pool near Lakeview Drive"
QUERIES = ("Pedersen", "Sam Rivera", POOL, MIXED, "condo with a garage in 78734")


def _row(
    query: str, relevant: tuple[str, ...], cls: str = "descriptive", **kw: object
) -> GoldenRow:
    return GoldenRow(
        query_id="H-900",
        origin="hand",
        tenant_id=scn.TENANT_A,
        cls=cls,
        query=query,
        relevant_contact_ids=relevant,
        **kw,
    )


# ---------------------------------------------------------------- S05-AC-8


@pytest.mark.parametrize("query", QUERIES)
async def test_s05_ac8_lexical_equals_flag_off_search(query: str) -> None:
    on = build_harness()
    off = build_harness(semantic_enabled=False)
    outcome = await run_mode(on.search, scn.LEAD_A, query, "lexical")
    production = await off.search.search(scn.LEAD_A, query)
    assert outcome.error is None
    assert outcome.ranked_ids == tuple(r.contact_id for r in production.results)
    assert on.model_calls() == 0
    assert on.log.records == {}  # the mode entry writes no search record


# ---------------------------------------------------------------- S05-AC-9


async def test_s05_ac9_semantic_never_uses_the_lexical_retriever() -> None:
    h = build_harness(store_kwargs={"vector_script": lambda scope, q: []})
    lexical = await run_mode(h.search, scn.LEAD_A, "Pedersen", "lexical")
    assert scn.DANA in lexical.ranked_ids
    lexical_calls = len(h.store.calls_to("lexical_search"))
    semantic = await run_mode(h.search, scn.LEAD_A, "Pedersen", "semantic")
    assert scn.DANA not in semantic.ranked_ids
    assert semantic.ranked_ids == ()
    assert len(h.store.calls_to("lexical_search")) == lexical_calls  # no lexical retriever


@pytest.mark.parametrize(
    "parse",
    [Delay(5.0), RuntimeError("provider down")],
    ids=["parse_delay", "parse_exception"],
)
async def test_s05_ac9_semantic_parse_failure_is_empty_and_degraded(parse: object) -> None:
    h = build_harness(parse_script={POOL: parse}, parse_timeout_ms=5)
    outcome = await run_mode(h.search, scn.LEAD_A, POOL, "semantic")
    assert outcome.ranked_ids == ()
    assert outcome.degraded is True
    assert outcome.error is None
    assert h.store.calls_to("lexical_search") == []


async def test_s05_ac9_semantic_bypasses_the_router() -> None:
    h = build_harness()
    outcome = await run_mode(h.search, scn.LEAD_A, "Pedersen", "semantic")
    assert outcome.error is None
    assert outcome.router_class == "name"
    assert len(h.chat.parse_calls) == 1
    assert len(h.embedder.calls) == 1


# ---------------------------------------------------------------- S05-AC-10


@pytest.mark.parametrize("query", QUERIES)
async def test_s05_ac10_hybrid_equals_production_search(query: str) -> None:
    h = build_harness()
    outcome = await run_mode(h.search, scn.LEAD_A, query, "hybrid")
    production = await build_harness().search.search(scn.LEAD_A, query)
    assert outcome.ranked_ids == tuple(r.contact_id for r in production.results)
    assert outcome.new_lead_chunk_ids == tuple(p.chunk_id for p in production.possible_new_leads)
    assert outcome.evidence_chunk_ids == tuple(
        tuple(p.chunk_id for p in r.evidence) for r in production.results
    )


async def test_s05_ac10_hybrid_name_query_makes_no_model_call() -> None:
    h = build_harness()
    outcome = await run_mode(h.search, scn.LEAD_A, "Dana Pedersen", "hybrid")
    assert scn.DANA in outcome.ranked_ids
    assert h.model_calls() == 0


# ---------------------------------------------------------------- S05-AC-11


async def test_s05_ac11_team_lead_from_registry_and_scope(kit: SimpleNamespace) -> None:
    registry = list(scn.TOKENS.values())
    lead = team_lead_for(scn.TENANT_A, registry)
    assert lead == scn.LEAD_A
    assert team_lead_for(scn.TENANT_B, registry) == scn.LEAD_B
    assert team_lead_for(kit.TENANT_A, kit.USERS) == kit.LEAD_A
    with pytest.raises(LookupError):
        team_lead_for("brk_999", registry)
    h = build_harness()
    await run_mode(h.search, lead, POOL, "hybrid")
    assert {c.scope for c in h.store.calls} == {scope_from_auth(scn.LEAD_A)}


# ---------------------------------------------------------------- S05-AC-12


async def test_s05_ac12_repeats_and_new_leads_are_not_found(kit: SimpleNamespace) -> None:
    scripted = kit.response(["c_1", "c_1", "c_2"], new_leads=["open_house_signins:OH-1:0"])
    stub = kit.StubSearch(script=lambda a, q, m: scripted)
    outcome = await run_mode(stub, kit.LEAD_A, "q", "hybrid")
    assert outcome.ranked_ids == ("c_1", "c_1", "c_2")
    row = _row("q", ("c_9", "c_2"))
    score = score_row(row, outcome)
    assert score.repeated_ids == 1
    assert score.first_relevant_rank == 3
    assert score.recall_at_10 == 0.5
    only_new_lead = _row("q", ("c_7",))
    lead_outcome = await run_mode(
        kit.StubSearch(script=lambda a, q, m: kit.response([], new_leads=["x:1:0"])),
        kit.LEAD_A,
        "q",
        "hybrid",
    )
    assert score_row(only_new_lead, lead_outcome).recall_at_10 == 0.0
    case = _row("q", (), new_lead_doc_ids=("open_house_signins:OH-1",))
    assert new_lead_hit(case, outcome) is True
    assert score_row(case, outcome).recall_at_10 is None  # not a ranked row


# ---------------------------------------------------------------- S05-AC-27


async def test_s05_ac27_query_error_is_recorded_not_raised() -> None:
    h = build_harness(
        store_kwargs={"raise_on": {"lexical_search": StoreError("secret store text")}}
    )
    outcome = await run_mode(h.search, scn.LEAD_A, "Pedersen", "lexical")
    assert outcome.error == "StoreError"
    assert outcome.ranked_ids == ()
    score = score_row(_row("Pedersen", (scn.DANA,), cls="name"), outcome)
    assert score.error == "StoreError"
    assert (score.recall_at_10, score.rr, score.ndcg_at_10) == (None, None, None)
    assert "secret" not in repr(outcome)


# ---------------------------------------------------------------- S05-AC-28


async def test_s05_ac28_degraded_hybrid_scored_as_returned() -> None:
    h = build_harness(parse_script={MIXED: Delay(5.0)}, parse_timeout_ms=5)
    outcome = await run_mode(h.search, scn.LEAD_A, MIXED, "hybrid")
    assert outcome.degraded is True
    assert outcome.error is None
    assert scn.DANA in outcome.ranked_ids
    score = score_row(_row(MIXED, (scn.DANA,)), outcome)
    assert score.degraded is True
    assert score.recall_at_10 is not None
    assert score.recall_at_10 > 0
