"""P01-T2: gazetteer, tenants, agents, contacts and users (S01-AC-2, 5, 7, 8, 16)."""

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain.normalize import normalize_place
from contact_search.synth import gazetteer as synth_gazetteer
from contact_search.synth.model import Dataset
from tests.unit.synth import oracle

_PHONE_RE = re.compile(r"^\+1\d{3}55501\d{2}$")
_TOKEN_RE = re.compile(r"^hcs_[A-Za-z0-9_-]{43}$")


def test_s01_ac2_two_tenants_four_agents_150_contacts(ds_b1: Dataset) -> None:
    assert [t.tenant_id for t in ds_b1.tenants] == ["brk_001", "brk_002"]
    for tenant in ds_b1.tenants:
        assert len(tenant.agent_ids) == 4
        contacts = [c for c in ds_b1.contacts if c.tenant_id == tenant.tenant_id]
        assert len(contacts) == 150
        owned: set[str] = set()
        for c in contacts:
            assert c.agent_ids, c.contact_id
            assert set(c.agent_ids) <= set(tenant.agent_ids)
            owned.update(c.agent_ids)
        assert owned == set(tenant.agent_ids)
        agents = tenant.agents
        assert [a.agent_id for a in agents] == list(tenant.agent_ids)
        assert {a.tenant_id for a in agents} == {tenant.tenant_id}
        assert [a.agent_id for a in agents if a.restricted] == [tenant.restricted_agent_id]
        # Exact values for the spec's "about" ratios (PLAN-SPEC-01 Open question 10).
        assert sum(len(c.agent_ids) == 2 for c in contacts) == 15
        assert sum(c.address is None for c in contacts) == 8
        assert sum(c.email is None for c in contacts) == 15
        assert sum(c.phone is None for c in contacts) == 15


def test_s01_ac5_contact_fields_well_formed(ds_b1: Dataset) -> None:
    ids = [c.contact_id for c in ds_b1.contacts]
    assert len(ids) == len(set(ids)) == 300
    streets = {e.place_id: e for e in ds_b1.gazetteer if e.kind == "street"}
    for c in ds_b1.contacts:
        assert re.fullmatch(r"c_\d{5}", c.contact_id)
        assert c.contact_id[2] == c.tenant_id[-1]
        if c.email is not None:
            assert c.email == c.email.lower()
            assert c.email.rsplit("@", 1)[1] in {"example.com", "example.net", "example.org"}
        if c.phone is not None:
            assert _PHONE_RE.match(c.phone), c.phone
        if c.address is not None:
            entry = streets[c.address.street_place_id]
            assert c.address.street.endswith(" " + entry.name)
            record = c.to_record()
            assert record["address"]["location"] == {  # type: ignore[index]
                "type": "Point",
                "coordinates": [entry.lng, entry.lat],
            }
            assert record["zip"] == entry.zip
            assert record["city"] == entry.city
    emails = Counter(c.email for c in ds_b1.contacts if c.email)
    phones = Counter(c.phone for c in ds_b1.contacts if c.phone)
    # Only duplicate pairs share a key.
    assert all(n <= 2 for n in emails.values())
    assert all(n <= 2 for n in phones.values())


def _write_gazetteer(ds: Dataset, tmp_path: Path) -> Gazetteer:
    path = tmp_path / "gazetteer.json"
    path.write_text(json.dumps(synth_gazetteer.to_document(ds.gazetteer)), encoding="utf-8")
    return Gazetteer.from_file(path)


def test_s01_ac7_gazetteer_structure_and_unique_aliases(ds_b1: Dataset, tmp_path: Path) -> None:
    kinds = Counter(e.kind for e in ds_b1.gazetteer)
    assert kinds == {"city": 3, "neighbourhood": 12, "street": 96, "zip": 12}
    ids = [e.place_id for e in ds_b1.gazetteer]
    assert ids == sorted(ids)
    keys: dict[str, str] = {}
    for e in ds_b1.gazetteer:
        assert e.precision == ("fine" if e.kind in {"street", "neighbourhood"} else "coarse")
        for alias in {normalize_place(e.name), *e.aliases}:
            assert alias == normalize_place(alias), alias
            assert keys.setdefault(alias, e.place_id) == e.place_id, alias
    # Street tokens never reuse a neighbourhood or city token (one place per query).
    area_tokens = {
        tok for e in ds_b1.gazetteer if e.kind in {"neighbourhood", "city"} for tok in e.aliases
    }
    area_words = {w for a in area_tokens for w in a.split()}
    for e in ds_b1.gazetteer:
        if e.kind == "street":
            assert not set(e.aliases[0].split()) & area_words
    gz = _write_gazetteer(ds_b1, tmp_path)
    for c in ds_b1.contacts:
        if c.address is None:
            continue
        hit = gz.lookup(c.address.street)
        assert hit is not None
        assert hit.place_id == c.address.street_place_id
        zip_hit = gz.lookup(c.address.zip)
        city_hit = gz.lookup(c.address.city)
        assert zip_hit is not None
        assert zip_hit.place_id == f"zp_{c.address.zip}"
        assert city_hit is not None
        assert city_hit.city == c.address.city
        assert city_hit.kind == "city"
        assert hit.geohash6 == oracle.cell6(c.address.lat, c.address.lng)


def test_s01_ac7_street_cells_and_neighbour_points(ds_b1: Dataset) -> None:
    streets = [e for e in ds_b1.gazetteer if e.kind == "street"]
    cells = {e.place_id: oracle.cell6(e.lat, e.lng) for e in streets}
    for e in streets:
        ring = oracle.ring9(e.lat, e.lng)
        assert [p for p, cell in cells.items() if cell in ring] == [e.place_id]
    for nb in (e for e in ds_b1.gazetteer if e.kind == "neighbourhood"):
        ring = oracle.ring9(nb.lat, nb.lng)
        own = oracle.cell6(nb.lat, nb.lng)
        assert own not in cells.values()
        assert len([p for p, cell in cells.items() if cell in ring]) == 1


def test_s01_ac8_users_roles_scopes_tokens(ds_b1: Dataset) -> None:
    assert len(ds_b1.users) == 4
    tokens = [u.token for u in ds_b1.users]
    assert len(set(tokens)) == 4
    for t in tokens:
        assert _TOKEN_RE.match(t)
    for tenant in ds_b1.tenants:
        users = [u for u in ds_b1.users if u.tenant_id == tenant.tenant_id]
        leads = [u for u in users if u.role == "team_lead"]
        agents = [u for u in users if u.role == "agent"]
        assert len(leads) == 1
        assert len(agents) == 1
        assert set(leads[0].visible_agent_ids) == set(tenant.agent_ids)
        assert len(agents[0].visible_agent_ids) == 1
        own = agents[0].visible_agent_ids[0]
        assert own in tenant.agent_ids
        assert any(own in c.agent_ids for c in ds_b1.contacts if c.tenant_id == tenant.tenant_id)
    for u in ds_b1.users:
        assert set(u.to_value()) == {"user_id", "tenant_id", "visible_agent_ids", "role"}
        assert u.token not in repr(u)


def test_s01_ac16_duplicate_pairs_and_twins_in_crm(ds_b1: Dataset) -> None:
    by_name: dict[tuple[str, str], list[str]] = defaultdict(list)
    for c in ds_b1.contacts:
        by_name[(c.tenant_id, oracle.canon_name(c.full_name))].append(c.contact_id)
    for tenant in ds_b1.tenants:
        groups = [ids for (t, _), ids in by_name.items() if t == tenant.tenant_id and len(ids) > 1]
        assert len(groups) >= 2
        for ids in groups:
            a, b = (ds_b1.contact(i) for i in ids)
            assert a.contact_id != b.contact_id
            same_phone = a.phone is not None and oracle.canon_phone(a.phone) == (
                oracle.canon_phone(b.phone or "")
            )
            same_email = a.email is not None and oracle.canon_email(a.email) == (
                oracle.canon_email(b.email or "")
            )
            assert same_phone or same_email
    names_1 = {n for (t, n) in by_name if t == "brk_001"}
    names_2 = {n for (t, n) in by_name if t == "brk_002"}
    assert names_1 & names_2
