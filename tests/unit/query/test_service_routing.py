"""P04a-T6: routing and the lexical baseline (AC-1, AC-13, S04-AC-9, S04-AC-11, P1-LEX)."""

import pytest

from contact_search.domain.models import LexicalQuery
from contact_search.query.service import InvalidQuery
from tests.fakes.search import scenario as scn
from tests.fakes.search.app import build_harness, comparable

LEXICAL_QUERIES = [
    ("Pedersen", "name"),
    ("Pedersn", "name"),
    ("dana.pedersen@example.test", "email"),
    ("(512) 555-0143", "phone"),
]


@pytest.mark.parametrize(("query", "query_class"), LEXICAL_QUERIES)
async def test_ac01_name_email_phone_typo_no_model_no_vector(query: str, query_class: str) -> None:
    h = build_harness()
    response = await h.search.search(scn.LEAD_A, query)
    assert response.query_class == query_class
    assert h.chat.calls == []
    assert h.chat.inner.calls == []
    assert h.embedder.calls == []
    assert h.store.calls_to("vector_search") == []
    assert h.store.calls_to("hydrate_contacts") == []
    assert [c.method for c in h.store.calls] == ["lexical_search"]
    assert response.results[0].contact_id == scn.DANA
    assert response.relaxations == ()
    assert response.possible_new_leads == ()
    assert all(r.evidence == () and r.semantic_rank is None for r in response.results)
    assert response.degraded is False


@pytest.mark.parametrize(
    "query",
    ["Pedersen", "dana.pedersen@example.test", "(512) 555-0143", "pool near Lakeview Drive"],
)
async def test_ac13_flag_off_equals_baseline(query: str) -> None:
    off = build_harness(semantic_enabled=False)
    on = build_harness()
    flag_off = await off.search.search(scn.LEAD_A, query)
    baseline = await on.search.run(scn.LEAD_A, query, "lexical")
    assert comparable(flag_off) == comparable(baseline.response)
    assert off.chat.calls == []
    assert off.embedder.calls == []
    assert off.store.calls_to("vector_search") == []
    assert flag_off.degraded is False
    assert flag_off.relaxations == ()


async def test_s04_ac9_baseline_spec_fields() -> None:
    h = build_harness()
    await h.search.search(scn.LEAD_A, "  JOHN.SMITH@EXAMPLE.TEST ")
    (call,) = h.store.calls_to("lexical_search")
    assert call.arg == LexicalQuery(
        name_text="JOHN.SMITH@EXAMPLE.TEST",
        email="john.smith@example.test",
        phone=None,
        limit=50,
    )
    h = build_harness()
    await h.search.search(scn.LEAD_A, "+1 512 555 0143")
    (call,) = h.store.calls_to("lexical_search")
    assert call.arg.phone == "+15125550143"
    assert call.arg.email is None
    assert call.arg.name_text == "+1 512 555 0143"
    assert call.arg.limit == 50
    assert call.arg.near is None
    assert call.arg.coarse is None


async def test_s04_ac11_length_and_empty() -> None:
    h = build_harness()
    for bad in ("a" * 301, "", "   ", "\t\n", "\u0000\u0007\u200b"):
        with pytest.raises(InvalidQuery):
            await h.search.search(scn.LEAD_A, bad)
    assert h.store.calls == []
    assert h.model_calls() == 0
    assert h.log.calls == []
    accepted = await h.search.search(scn.LEAD_A, "a" * 300)
    assert accepted.query_class == "name"
    with pytest.raises(InvalidQuery):
        await h.search.run(scn.LEAD_A, "b" * 301, "semantic")
