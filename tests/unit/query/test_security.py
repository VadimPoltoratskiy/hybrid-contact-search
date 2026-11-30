"""P04a-T1: the scope comes from the auth context only (SEC-P2, AC-3, S04-AC-1)."""

import inspect
import typing

from contact_search import ports
from contact_search.domain.models import AuthContext, LocationFilter, PlaceChunk, SecurityScope
from contact_search.domain.security import scope_as_dict, scope_from_auth, scope_is_empty


def test_s04_ac1_every_search_store_method_requires_scope() -> None:
    methods = [
        (name, fn)
        for name, fn in inspect.getmembers(ports.SearchStore, inspect.isfunction)
        if not name.startswith("_")
    ]
    assert {name for name, _ in methods} == {
        "lexical_search",
        "vector_search",
        "hydrate_contacts",
        "fetch_chunks",
        "chunks_at_place",
    }
    for name, fn in methods:
        param = inspect.signature(fn).parameters.get("scope")
        assert param is not None, name
        assert param.default is inspect.Parameter.empty, name
        assert typing.get_type_hints(fn)["scope"] is SecurityScope, name


def test_s04_ac78_chunk_query_requires_scope_first_without_default() -> None:
    fn = ports.SearchStore.chunks_at_place
    params = inspect.signature(fn).parameters
    assert list(params) == ["self", "scope", "place"]
    assert params["scope"].default is inspect.Parameter.empty
    assert params["place"].default is inspect.Parameter.empty
    hints = typing.get_type_hints(fn)
    assert hints["scope"] is SecurityScope
    assert hints["place"] is LocationFilter
    assert hints["return"] == list[PlaceChunk]


def test_ac03_scope_built_from_auth_context_only() -> None:
    lead = AuthContext(
        user_id="u1", tenant_id="brk_001", visible_agent_ids=("agt_1", "agt_2"), role="team_lead"
    )
    agent = lead.model_copy(update={"role": "agent"})
    scope = scope_from_auth(lead)
    assert scope == SecurityScope(tenant_id="brk_001", visible_agent_ids=("agt_1", "agt_2"))
    assert scope_from_auth(agent) == scope  # role never changes the scope
    assert scope_as_dict(scope) == {"tenant_id": "brk_001", "visible_agent_ids": ["agt_1", "agt_2"]}
    assert not scope_is_empty(scope)
    empty = scope_from_auth(lead.model_copy(update={"visible_agent_ids": ()}))
    assert scope_is_empty(empty)
