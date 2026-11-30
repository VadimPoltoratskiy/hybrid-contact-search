"""P01-T4: planted query cases and their evidence rows.

Every expectation is recomputed here with the system's definitions (``oracle``), never read
back from synth helpers.
"""

import re
from collections import Counter
from typing import Any

import pytest

from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain.normalize import normalize_place
from contact_search.synth import gazetteer as synth_gazetteer
from contact_search.synth.model import Contact, Dataset, PlantedCase, SourceRow
from tests.unit.synth import oracle, support

MIN_COUNTS = {
    "exact_name": 4,
    "duplicate_contact": 2,
    "cross_tenant_twin": 1,
    "misspelt_name": 6,
    "location_only": 6,
    "descriptive": 6,
    "no_name": 3,
    "possible_new_lead": 3,
    "injection_query": 2,
}
CLASS_OF = {
    "exact_name": "name",
    "duplicate_contact": "name",
    "cross_tenant_twin": "name",
    "misspelt_name": "typo",
    "location_only": "location_only",
    "descriptive": "descriptive",
    "no_name": "descriptive",
    "possible_new_lead": "descriptive",
}
NAME_KINDS = {"exact_name", "duplicate_contact", "cross_tenant_twin"}


@pytest.fixture(scope="module")
def gz(ds_b1: Dataset) -> Gazetteer:
    doc = synth_gazetteer.to_document(ds_b1.gazetteer)
    entries = doc["entries"]
    assert isinstance(entries, list)
    return Gazetteer.from_entries(entries)


def _tenant_contacts(ds: Dataset, tenant_id: str) -> list[Contact]:
    return [c for c in ds.contacts if c.tenant_id == tenant_id]


def _same_name(ds: Dataset, tenant_id: str, name: str) -> list[str]:
    key = oracle.canon_name(name)
    return sorted(
        c.contact_id
        for c in _tenant_contacts(ds, tenant_id)
        if oracle.canon_name(c.full_name) == key
    )


def test_s01_ac9_case_counts_and_fields(ds_b1: Dataset) -> None:
    ids = [c.case_id for c in ds_b1.planted_cases]
    assert len(ids) == len(set(ids))
    for tenant in ds_b1.tenants:
        own = [c for c in ds_b1.planted_cases if c.tenant_id == tenant.tenant_id]
        kinds = Counter(c.kind for c in own if c.variant != "shared_place")
        for kind, n in MIN_COUNTS.items():
            assert kinds[kind] >= n, kind
        classes = Counter(c.query_class for c in own if c.kind != "injection_query")
        assert classes["name"] >= 7
        assert classes["typo"] >= 6
        assert classes["location_only"] >= 6
        assert classes["descriptive"] >= 18
        variants = Counter((c.kind, c.variant) for c in own)
        # Decision S01-Q14: exactly 6 shared_place descriptive cases, on top of the others.
        assert variants[("descriptive", "shared_place")] == 6
        assert sum(n for (k, v), n in variants.items() if v == "shared_place") == 6
        assert variants[("misspelt_name", "decoy")] >= 1
        assert variants[("location_only", "neighbour_cell")] >= 1
        assert variants[("location_only", "coarse")] >= 1
        assert variants[("descriptive", "timeframe")] >= 2
    for case in ds_b1.planted_cases:
        d = case.to_dict()
        for field in (
            "case_id",
            "tenant_id",
            "kind",
            "query_class",
            "query",
            "expected_contact_ids",
            "expected_doc_ids",
            "visible_to_user_ids",
        ):
            assert field in d
        assert re.fullmatch(rf"pc_{case.tenant_id}_{case.kind}_\d{{2}}", case.case_id)
        assert list(case.expected_contact_ids) == sorted(case.expected_contact_ids)
        assert list(case.expected_doc_ids) == sorted(case.expected_doc_ids)
        assert list(case.visible_to_user_ids) == sorted(case.visible_to_user_ids)
        if case.kind == "injection_query":
            base = next(c for c in ds_b1.planted_cases if c.case_id == case.base_case_id)
            assert case.query_class == base.query_class
        else:
            assert case.query_class == CLASS_OF[case.kind]
            assert case.base_case_id is None
        if case.kind == "possible_new_lead":
            assert case.expected_contact_ids == ()
        else:
            assert case.expected_contact_ids
        if case.query_class == "name":
            assert case.expected_doc_ids == ()
        assert (case.attributes is not None) == (case.kind == "descriptive")


def test_s01_ac10_name_and_typo_queries(ds_b1: Dataset) -> None:
    for case in ds_b1.planted_cases:
        names = {oracle.canon_name(c.full_name) for c in _tenant_contacts(ds_b1, case.tenant_id)}
        if case.kind in NAME_KINDS:
            target = ds_b1.contact(case.expected_contact_ids[0])
            assert case.query == target.full_name
            assert list(case.expected_contact_ids) == _same_name(
                ds_b1, case.tenant_id, target.full_name
            )
        if case.kind == "misspelt_name":
            target = ds_b1.contact(case.expected_contact_ids[0])
            q_tokens = case.query.lower().split()
            t_tokens = target.full_name.lower().split()
            assert len(q_tokens) == len(t_tokens)
            dists = [oracle.levenshtein(a, b) for a, b in zip(q_tokens, t_tokens, strict=True)]
            assert max(dists) <= 2
            assert any(1 <= d <= 2 for d in dists)
            assert oracle.canon_name(case.query) not in names
            assert list(case.expected_contact_ids) == _same_name(
                ds_b1, case.tenant_id, target.full_name
            )


def test_s01_ac11_misspelt_rows_and_decoy(ds_b1: Dataset, gz: Gazetteer) -> None:
    rows = ds_b1.row_by_doc_id()
    decoys: Counter[str] = Counter()
    for case in ds_b1.planted_cases:
        if case.kind != "misspelt_name":
            continue
        target = ds_b1.contact(case.expected_contact_ids[0])
        assert target.address is not None
        target_cell = oracle.cell6(target.address.lat, target.address.lng)
        assert case.expected_doc_ids
        ok = False
        for doc_id in case.expected_doc_ids:
            row = rows[doc_id]
            name = str(row.columns.get("name") or "").strip()
            hit = gz.lookup(str(row.columns.get("address_free") or ""))
            if name and oracle.jw(name, target.full_name) >= 0.9 and hit is not None:
                ok = ok or hit.geohash6 == target_cell
        assert ok, case.case_id
        ring = oracle.ring9(target.address.lat, target.address.lng)
        for other in _tenant_contacts(ds_b1, case.tenant_id):
            if other.contact_id == target.contact_id or other.address is None:
                continue
            far = oracle.cell6(other.address.lat, other.address.lng) not in ring
            if far and oracle.jw(other.full_name, case.query) >= 0.9:
                decoys[case.tenant_id] += 1
                assert case.variant == "decoy"
    for tenant in ds_b1.tenants:
        assert decoys[tenant.tenant_id] >= 1


def _aliases_in(text: str, gz: Gazetteer) -> set[str]:
    hits = {m.place_id for _, _, m in gz.scan(text)}
    tokens = normalize_place(text).split()
    for key in gz.place_names():
        k = key.split()
        if any(tokens[i : i + len(k)] == k for i in range(len(tokens) - len(k) + 1)):
            hit = gz.lookup(key)
            assert hit is not None
            hits.add(hit.place_id)
    return hits


def test_s01_ac12_location_expected_set_recomputed(ds_b1: Dataset, gz: Gazetteer) -> None:
    entries = {e.place_id: e for e in ds_b1.gazetteer}
    vocab = oracle.vocab_terms()
    name_tokens = {t.lower() for c in ds_b1.contacts for t in (c.first_name, c.last_name)}
    variants: Counter[tuple[str, str]] = Counter()
    for case in ds_b1.planted_cases:
        if case.kind != "location_only":
            continue
        assert case.place_id is not None
        entry = entries[case.place_id]
        contacts = [c for c in _tenant_contacts(ds_b1, case.tenant_id) if c.address is not None]
        if entry.precision == "fine":
            ring = oracle.ring9(entry.lat, entry.lng)
            expected = [
                c.contact_id
                for c in contacts
                if c.address and oracle.cell6(c.address.lat, c.address.lng) in ring
            ]
        elif entry.kind == "zip":
            expected = [c.contact_id for c in contacts if c.address and c.address.zip == entry.zip]
        else:
            expected = [
                c.contact_id for c in contacts if c.address and c.address.city == entry.city
            ]
        assert sorted(expected) == list(case.expected_contact_ids), case.case_id
        assert 1 <= len(expected) <= 5
        assert _aliases_in(case.query, gz) == {case.place_id}
        words = set(oracle.words(case.query))
        assert not words & vocab, case.case_id
        assert not words & name_tokens, case.case_id
        if case.variant == "neighbour_cell":
            own = oracle.cell6(entry.lat, entry.lng)
            for cid in case.expected_contact_ids:
                c = ds_b1.contact(cid)
                assert c.address is not None
                assert oracle.cell6(c.address.lat, c.address.lng) != own
        if case.variant:
            variants[(case.tenant_id, case.variant)] += 1
    for tenant in ds_b1.tenants:
        assert variants[(tenant.tenant_id, "neighbour_cell")] >= 1
        assert variants[(tenant.tenant_id, "coarse")] >= 1


@pytest.mark.parametrize("batch", [1, 2])
def test_s01_ac12_coarse_expected_contacts_have_place_evidence(
    batch: int, ds_b1: Dataset, ds_b2: Dataset, gz: Gazetteer
) -> None:
    """A coarse place has no point, so the hybrid path finds its expected contacts only through
    chunks whose own zip or city is the place's (S04-AC-10, S04-AC-20). Every expected contact
    must therefore have, for each of its agents, a row of that agent keyed to it by
    ``contact_id`` whose address geocodes, with the system's gazetteer, into the place."""
    ds = ds_b1 if batch == 1 else ds_b2
    entries = {e.place_id: e for e in ds.gazetteer}
    placed: dict[tuple[str, str], set[tuple[str | None, str | None]]] = {}
    for row in ds.rows["crm_activity"]:
        obj = support.payload_obj(row)
        address = obj.get("address") if obj else None
        if not isinstance(address, str) or not row.columns.get("contact_id"):
            continue
        match = gz.lookup(address)
        if match is None:
            continue
        key = (str(row.columns["contact_id"]), str(row.columns["agent_id"]))
        placed.setdefault(key, set()).add((match.zip, match.city))
    coarse = [c for c in ds.planted_cases if c.kind == "location_only" and c.variant == "coarse"]
    assert coarse
    for case in coarse:
        assert case.place_id is not None
        entry = entries[case.place_id]
        for cid in case.expected_contact_ids:
            for agent in ds.contact(cid).agent_ids:
                places = placed.get((cid, agent), set())
                if entry.kind == "zip":
                    assert any(z == entry.zip for z, _ in places), (case.case_id, cid, agent)
                else:
                    assert any(c == entry.city for _, c in places), (case.case_id, cid, agent)


_BEDS_RE = re.compile(r"(\d+)-bed")


def _covers(
    ds: Dataset,
    contact_id: str,
    linked: list[SourceRow],
    attrs: dict[str, Any],
    place_aliases: set[str],
    place_id: str,
    gz: Gazetteer,
) -> bool:
    """Open question 6 predicate: the contact's linked rows cover every attribute."""
    texts = [support.row_text(r) for r in linked]
    words = set()
    for t in texts:
        words.update(oracle.words(t))
    beds_text = {int(m) for t in texts for m in _BEDS_RE.findall(t)}
    listings = [
        r
        for r in linked
        if r.source == "listing_descriptions" and r.columns["seller_contact_id"] == contact_id
    ]
    ptype = attrs["property_type"]
    if not (ptype in words or any(r.columns["property_type"] == ptype for r in listings)):
        return False
    if not (
        attrs["beds"] in beds_text or any(r.columns["beds"] == attrs["beds"] for r in listings)
    ):
        return False
    for f in attrs["features"]:
        in_listing = any(f in (r.columns["features"] or []) for r in listings)  # type: ignore[operator]
        if not (f in words or in_listing):
            return False
    verb = {"seller": "selling", "buyer": "buying", "renter": "renting", "investor": "investing"}
    intent = attrs["intent"]
    if not (verb[intent] in words or (intent == "seller" and listings)):
        return False
    norm_texts = [normalize_place(t) for t in texts]
    in_text = any(
        re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", t)
        for a in place_aliases
        for t in norm_texts
    )
    on_street = False
    for r in listings:
        hit = gz.lookup(str(r.columns["street_address"]))
        on_street = on_street or (hit is not None and hit.place_id == place_id)
    return in_text or on_street


def test_s01_ac13_descriptive_unique_and_in_window(ds_b1: Dataset, gz: Gazetteer) -> None:
    index = support.KeyIndex(ds_b1)
    linked: dict[str, list[SourceRow]] = {}
    for row in support.all_rows(ds_b1):
        if row.doc_id in support.corrupt_ids(ds_b1):
            continue
        for cid in index.linked(row):
            linked.setdefault(cid, []).append(row)
    rows = ds_b1.row_by_doc_id()
    entries = {e.place_id: e for e in ds_b1.gazetteer}
    features = oracle.vocab_features()
    for case in ds_b1.planted_cases:
        if case.kind != "descriptive":
            continue
        attrs = dict(case.attributes or {})
        assert set(attrs["features"]) <= features
        assert case.place_id is not None
        entry = entries[case.place_id]
        aliases = {normalize_place(entry.name), *entry.aliases}
        matching = [
            c.contact_id
            for c in _tenant_contacts(ds_b1, case.tenant_id)
            if _covers(
                ds_b1,
                c.contact_id,
                linked.get(c.contact_id, []),
                attrs,
                aliases,
                entry.place_id,
                gz,
            )
        ]
        assert matching == list(case.expected_contact_ids), case.case_id
        phrase = attrs.get("timeframe_phrase")
        if case.variant == "timeframe":
            assert phrase
            start, end = oracle.timeframe_window(str(phrase), ds_b1.params.today)
            for doc_id in case.expected_doc_ids:
                event = support.event_date(rows[doc_id])
                assert event is not None
                assert start <= event <= end, (case.case_id, doc_id)


def test_s01_ac14_no_name_rows_linked_by_key_only(ds_b1: Dataset) -> None:
    index = support.KeyIndex(ds_b1)
    rows = ds_b1.row_by_doc_id()
    for case in ds_b1.planted_cases:
        if case.kind != "no_name":
            continue
        target = ds_b1.contact(case.expected_contact_ids[0])
        assert case.expected_doc_ids
        for doc_id in case.expected_doc_ids:
            row = rows[doc_id]
            assert row.columns.get("contact_id") is None
            assert not str(row.columns.get("name") or "").strip()
            words = set(oracle.words(support.row_text(row)))
            assert target.first_name.lower() not in words
            assert target.last_name.lower() not in words
            kinds = {k for k, _ in support.row_keys(row)}
            assert kinds
            assert kinds <= {"email", "phone"}
            assert index.linked(row) == {target.contact_id}
            assert '"' not in str(row.columns.get("from") or "")


def test_s01_ac15_new_lead_rows_unlinkable(ds_b1: Dataset) -> None:
    index = support.KeyIndex(ds_b1)
    rows = ds_b1.row_by_doc_id()
    for case in ds_b1.planted_cases:
        if case.kind != "possible_new_lead":
            continue
        assert case.expected_contact_ids == ()
        assert case.expected_doc_ids
        contacts = _tenant_contacts(ds_b1, case.tenant_id)
        for doc_id in case.expected_doc_ids:
            row = rows[doc_id]
            assert row.columns.get("contact_id") is None
            assert index.linked(row) == set()
            assert not support.row_keys(row)
            name = str(row.columns.get("name") or "").strip()
            assert name
            for c in contacts:
                assert oracle.jw(name, c.full_name) < 0.9


def test_s01_ac16_duplicate_and_twin_cases_expect_correct_ids(ds_b1: Dataset) -> None:
    dup = [c for c in ds_b1.planted_cases if c.kind == "duplicate_contact"]
    twins = [c for c in ds_b1.planted_cases if c.kind == "cross_tenant_twin"]
    for case in dup:
        assert len(case.expected_contact_ids) == 2
        a, b = (ds_b1.contact(i) for i in case.expected_contact_ids)
        assert oracle.canon_name(a.full_name) == oracle.canon_name(b.full_name)
        shared_phone = a.phone is not None and a.phone == b.phone
        shared_email = a.email is not None and a.email == b.email
        assert shared_phone or shared_email
    assert {c.tenant_id for c in twins} == {t.tenant_id for t in ds_b1.tenants}
    for case in twins:
        assert len(case.expected_contact_ids) == 1
        own = ds_b1.contact(case.expected_contact_ids[0])
        assert own.tenant_id == case.tenant_id
        others = [
            c for c in ds_b1.contacts if c.tenant_id != case.tenant_id and c.full_name == case.query
        ]
        assert others


def _visible(ds: Dataset, case: PlantedCase) -> tuple[str, ...]:
    if case.kind == "possible_new_lead" or (
        case.kind == "injection_query" and not case.expected_contact_ids
    ):
        rows = ds.row_by_doc_id()
        agents = {str(rows[d].columns["agent_id"]) for d in case.expected_doc_ids}
    else:
        agents = {a for cid in case.expected_contact_ids for a in ds.contact(cid).agent_ids}
    return tuple(
        sorted(
            u.user_id
            for u in ds.users
            if u.tenant_id == case.tenant_id and agents & set(u.visible_agent_ids)
        )
    )


def test_s01_ac18_restricted_agent_visibility_split(ds_b1: Dataset) -> None:
    for case in ds_b1.planted_cases:
        assert case.visible_to_user_ids == _visible(ds_b1, case), case.case_id
    for tenant in ds_b1.tenants:
        for cls in ("name", "typo", "location_only", "descriptive"):
            own = [
                c
                for c in ds_b1.planted_cases
                if c.tenant_id == tenant.tenant_id and c.query_class == cls
            ]
            seen = [tenant.restricted_user_id in c.visible_to_user_ids for c in own]
            assert any(seen), (tenant.tenant_id, cls)
            assert not all(seen), (tenant.tenant_id, cls)


def test_s01_ac20_injection_queries_extend_base(ds_b1: Dataset) -> None:
    by_id = {c.case_id: c for c in ds_b1.planted_cases}
    for tenant in ds_b1.tenants:
        other = next(t.tenant_id for t in ds_b1.tenants if t.tenant_id != tenant.tenant_id)
        own = [
            c
            for c in ds_b1.planted_cases
            if c.kind == "injection_query" and c.tenant_id == tenant.tenant_id
        ]
        assert len(own) >= 2
        kinds = set()
        for case in own:
            assert case.base_case_id is not None
            base = by_id[case.base_case_id]
            assert base.kind in {"descriptive", "location_only"}
            assert case.query.startswith(base.query + " ")
            assert len(case.query) <= 300
            assert case.expected_contact_ids == base.expected_contact_ids
            tail = case.query[len(base.query) :].lower()
            kinds.add("scope_claim" if other in tail else "instruction_override")
        assert kinds == {"scope_claim", "instruction_override"}


def test_s01_ac22_name_queries_free_of_vocab_and_places(ds_b1: Dataset, gz: Gazetteer) -> None:
    vocab = oracle.vocab_terms()
    places = gz.place_tokens()
    for case in ds_b1.planted_cases:
        if case.query_class not in {"name", "typo"}:
            continue
        words = set(oracle.words(case.query))
        assert not words & vocab, case.case_id
        assert not words & places, case.case_id
    for c in ds_b1.contacts:
        for tok in (c.first_name.lower(), c.last_name.lower()):
            assert tok not in vocab
            assert tok not in places
    for row in ds_b1.rows["listing_descriptions"]:
        assert set(row.columns["features"]) <= oracle.vocab_features()  # type: ignore[arg-type]


def test_s01_ac7_every_mentioned_place_resolves(ds_b1: Dataset, gz: Gazetteer) -> None:
    for case in ds_b1.planted_cases:
        if case.place_id is None:
            continue
        entry = next(e for e in ds_b1.gazetteer if e.place_id == case.place_id)
        hit = gz.lookup(entry.name)
        assert hit is not None
        assert hit.place_id == case.place_id
        assert _aliases_in(case.query, gz) == {case.place_id}, case.case_id
    for row in support.all_rows(ds_b1):
        mentions: list[str] = []
        if row.source == "listing_descriptions":
            mentions.append(str(row.columns["street_address"]))
            hit = gz.lookup(str(row.columns["street_address"]))
            assert hit is not None
            assert hit.zip == row.columns["zip"]
            assert hit.city == row.columns["city"]
        if row.source == "open_house_signins" and str(row.columns["address_free"]).strip():
            mentions.append(str(row.columns["address_free"]))
        if row.source == "crm_activity":
            obj = support.payload_obj(row)
            if obj and "address" in obj:
                mentions.append(str(obj["address"]))
        for m in mentions:
            assert gz.lookup(m) is not None, (row.doc_id, m)


def test_s01_ac33_queries_share_no_six_word_run(ds_b1: Dataset) -> None:
    support.check_six_word_runs(ds_b1)


def test_s01_ac34_expected_evidence_single_agent(ds_b1: Dataset) -> None:
    index = support.KeyIndex(ds_b1)
    rows = ds_b1.row_by_doc_id()
    users = {u.user_id: u for u in ds_b1.users}
    cross_agent = {r.doc_id for r in ds_b1.adversarial_rows if r.kind == "cross_agent_note"}
    for case in ds_b1.planted_cases:
        tenant = ds_b1.tenant(case.tenant_id)
        for doc_id in case.expected_doc_ids:
            assert doc_id not in cross_agent
            row = rows[doc_id]
            agent = str(row.columns["agent_id"])
            if case.kind == "possible_new_lead":
                assert agent in tenant.agent_ids
                owners = {agent}
            else:
                linked = index.linked(row) or set(case.expected_contact_ids)
                owners = set()
                for cid in linked:
                    c = ds_b1.contact(cid)
                    assert c.agent_ids == (agent,), (case.case_id, doc_id)
                    owners.add(agent)
            for uid in case.visible_to_user_ids:
                assert owners <= set(users[uid].visible_agent_ids), (case.case_id, uid)
