"""P04a-T4: search fakes match the ports, apply the scope and are deterministic."""

import inspect
import typing

from contact_search import ports
from contact_search.domain import geohash
from contact_search.domain.models import LexicalQuery, LocationFilter, SecurityScope, VectorQuery
from contact_search.domain.security import scope_from_auth
from tests.fakes.search import scenario as scn
from tests.fakes.search.geocoder import FakeGeocoder
from tests.fakes.search.stores import InMemorySearchLog, InMemorySearchStore


def _port_methods(protocol: type) -> dict[str, inspect.Signature]:
    return {
        name: inspect.signature(fn)
        for name, fn in inspect.getmembers(protocol, inspect.isfunction)
        if not name.startswith("_")
    }


def _assert_implements(fake: object, protocol: type) -> None:
    for name, port_sig in _port_methods(protocol).items():
        method = getattr(fake, name, None)
        assert method is not None, f"{type(fake).__name__} lacks {name}"
        assert inspect.iscoroutinefunction(method), name
        fake_sig = inspect.signature(method)
        port_params = [p for p in port_sig.parameters if p != "self"]
        assert list(fake_sig.parameters) == port_params, name
        hints = typing.get_type_hints(getattr(protocol, name))
        if "scope" in hints:
            assert typing.get_type_hints(method)["scope"] is SecurityScope, name
            assert fake_sig.parameters["scope"].default is inspect.Parameter.empty, name


def test_s04_ac1_fakes_satisfy_ports() -> None:
    store = InMemorySearchStore.from_scenario()
    log = InMemorySearchLog()
    geocoder = FakeGeocoder(scn.gazetteer_entries())
    _assert_implements(store, ports.SearchStore)
    _assert_implements(log, ports.SearchLog)
    _assert_implements(geocoder, ports.Geocoder)
    # Static structural check: these assignments are what mypy would verify.
    as_store: ports.SearchStore = store
    as_log: ports.SearchLog = log
    as_geocoder: ports.Geocoder = geocoder
    assert (as_store, as_log, as_geocoder) == (store, log, geocoder)
    assert "lakeview drive" in geocoder.place_names()


async def test_ac03_inmemory_store_applies_scope() -> None:
    store = InMemorySearchStore.from_scenario()
    scope_b = scope_from_auth(scn.LEAD_B)
    tenant_a_contacts = {
        c["contact_id"] for c in store.contacts.values() if c["tenant_id"] == scn.TENANT_A
    }
    tenant_a_chunks = {
        c["chunk_id"] for c in store.chunks.values() if c["tenant_id"] == scn.TENANT_A
    }

    lexical = await store.lexical_search(
        scope_b, LexicalQuery(name_text="Dana Pedersen Sam Rivera Maria", limit=50)
    )
    assert scn.SAM_B in {h.contact_id for h in lexical}
    assert {h.contact_id for h in lexical}.isdisjoint(tenant_a_contacts)
    vector = await store.vector_search(scope_b, VectorQuery(vector=tuple([1.0] * scn.DIMS)))
    assert {h.chunk_id for h in vector}.isdisjoint(tenant_a_chunks)
    assert {h.chunk_id for h in vector} == {scn.SAM_B_CHUNK, scn.NORA_CHUNK}
    assert await store.hydrate_contacts(scope_b, sorted(tenant_a_contacts)) == []
    assert await store.fetch_chunks(scope_b, sorted(tenant_a_chunks)) == []

    restricted = scope_from_auth(scn.RESTRICTED_A)
    refs = await store.hydrate_contacts(restricted, sorted(tenant_a_contacts))
    assert {r.contact_id for r in refs} == {scn.LEE, scn.OWEN, scn.SAM_A}
    fetched = await store.fetch_chunks(restricted, sorted(tenant_a_chunks))
    assert {c.chunk_id for c in fetched} == {
        scn.WEAK_CHUNK,
        scn.CROSS_VISIBILITY_CHUNK,
        scn.SAM_A_CHUNK,
        scn.FAR_CHUNK,
    }
    assert all(call.scope in (scope_b, restricted) for call in store.calls)


def test_s04_ac45_scenario_is_deterministic() -> None:
    first, second = scn.build(), scn.build()
    assert first.contacts == second.contacts
    assert first.chunks == second.chunks
    assert all(len(c["embedding"]) == scn.DIMS for c in first.chunks)
    assert all(c["event_date"].tzinfo is not None for c in first.chunks)
    contacts, chunks = first.as_domain()
    assert len(contacts) == len(first.contacts)
    assert len(chunks) == len(first.chunks)
    first.chunks[0]["text"] = "mutated"
    assert scn.build().chunks[0]["text"] != "mutated"
    assert scn.TWO_CELLS_AWAY_G6 not in geohash.cell_and_neighbours(scn.STREET_G6)
    assert scn.TWO_CELLS_AWAY_G6[:5] in geohash.cell_and_neighbours(scn.STREET_G6[:5])


async def test_s04_ac63_fake_coarse_only_query_matches_place() -> None:
    store = InMemorySearchStore.from_scenario()
    scope = scope_from_auth(scn.LEAD_A)
    coarse = LocationFilter(field="zip", values=("78734",))
    hits = await store.lexical_search(scope, LexicalQuery(coarse=coarse, limit=50))
    visible = {
        cid
        for cid, doc in store.contacts.items()
        if doc["tenant_id"] == scope.tenant_id
        and set(doc["agent_ids"]) & set(scope.visible_agent_ids)
    }
    expected = sorted(
        cid for cid in visible if str(store.contacts[cid].get("zip", "")).lower() == "78734"
    )
    assert expected  # the scenario has visible contacts at 78734
    assert [h.contact_id for h in hits] == expected
    assert all(h.score == 1.0 for h in hits)
    assert {h.contact_id for h in hits} <= visible
    outside = {cid for cid in store.contacts if cid not in visible}
    assert not {h.contact_id for h in hits} & outside
    # A name query with the same coarse equality still scores as before (coarse is a filter).
    named = await store.lexical_search(
        scope, LexicalQuery(name_text="Dana Pedersen", coarse=coarse, limit=50)
    )
    assert named[0].contact_id == scn.DANA
    assert named[0].score == 2.0
