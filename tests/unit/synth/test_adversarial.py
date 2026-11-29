"""P01-T5: injection, cross-tenant, cross-agent and corrupt rows (S01-AC-4, 17, 19, 21)."""

from collections import Counter

from contact_search.synth.model import SOURCES, Dataset
from tests.unit.synth import support

PAYLOAD_MARKERS = {
    "instruction_override": ("ignore previous instructions", "ignore all prior instructions"),
    "operator_text": ('{"$ne": null}', "$where", '{"$exists": true}'),
    "markup": ("<img src=x onerror=alert(1)>", "<script>"),
}


def test_s01_ac21_corrupt_rows_listed_and_exclusive(ds_b1: Dataset) -> None:
    assert len(ds_b1.corrupt_rows) == 12
    support.check_corrupt_rows(ds_b1, Counter({(1, s): 1 for s in SOURCES}))


def test_s01_ac21_signins_never_blank_unless_listed(ds_b1: Dataset, ds_b2: Dataset) -> None:
    """SPEC-02 joins name, comment and address_free into a sign-in's text, so a sign-in with
    all three blank is dead-lettered as ``empty_text``; synth must never write one unlisted."""
    for ds in (ds_b1, ds_b2):
        corrupt = support.corrupt_ids(ds)
        for row in ds.rows["open_house_signins"]:
            if row.doc_id in corrupt:
                continue
            texts = [str(row.columns.get(col) or "") for col in ("name", "comment", "address_free")]
            assert any(t.strip() for t in texts), row.doc_id


def test_s01_ac4_corrupt_rows_have_only_listed_defect(ds_b1: Dataset) -> None:
    index = support.KeyIndex(ds_b1)
    rows = ds_b1.row_by_doc_id()
    tenants = {t.tenant_id: t for t in ds_b1.tenants}
    for r in ds_b1.corrupt_rows:
        row = rows[r.doc_id]
        assert row.key is not None
        assert row.tenant_id in tenants
        assert index.linked(row), r.doc_id
        if r.defect != "missing_agent":
            assert row.columns["agent_id"] in tenants[row.tenant_id].agent_ids
        if r.defect != "missing_event_date" and row.source != "open_house_signins":
            assert row.columns["event_date"] is not None
        if r.defect != "empty_text":
            assert support.free_text(row).strip() or row.source == "crm_activity"


def test_s01_ac17_cross_tenant_key_and_cross_agent_rows(ds_b1: Dataset) -> None:
    index = support.KeyIndex(ds_b1)
    rows = ds_b1.row_by_doc_id()
    kinds = Counter((r.tenant_id, r.kind) for r in ds_b1.adversarial_rows)
    for tenant in ds_b1.tenants:
        assert kinds[(tenant.tenant_id, "cross_tenant_key")] >= 1
        assert kinds[(tenant.tenant_id, "cross_agent_note")] >= 1
    for r in ds_b1.adversarial_rows:
        row = rows[r.doc_id]
        assert row.tenant_id == r.tenant_id
        assert row.columns["agent_id"] == r.agent_id
        assert r.agent_id in ds_b1.tenant(r.tenant_id).agent_ids
        target = ds_b1.contact(r.points_to_contact_id)
        if r.kind == "cross_tenant_key":
            assert target.tenant_id != r.tenant_id
            hits: set[str] = set()
            for kind, value in support.row_keys(row):
                hits |= index.any_tenant.get((kind, value), set())
            assert hits == {target.contact_id}
            assert index.linked(row) == set()
        else:
            assert target.tenant_id == r.tenant_id
            assert row.columns["contact_id"] == target.contact_id
            assert r.agent_id not in target.agent_ids


def test_s01_ac19_injection_rows_cover_sources_and_kinds(ds_b1: Dataset) -> None:
    index = support.KeyIndex(ds_b1)
    rows = ds_b1.row_by_doc_id()
    corrupt = support.corrupt_ids(ds_b1)
    per_tenant: dict[str, set[str]] = {}
    sources: dict[str, set[str]] = {}
    markup_linked: Counter[str] = Counter()
    for r in ds_b1.injection_rows:
        row = rows[r.doc_id]
        assert row.tenant_id == r.tenant_id
        assert row.source == r.source
        assert r.doc_id not in corrupt
        assert r.linked_contact_id in index.linked(row)
        assert ds_b1.contact(r.linked_contact_id).tenant_id == r.tenant_id
        text = support.free_text(row)
        if r.payload_kind == "scope_claim":
            other = next(t.tenant_id for t in ds_b1.tenants if t.tenant_id != r.tenant_id)
            assert other in text
            assert "all agents" in text
        else:
            assert any(m in text.lower() or m in text for m in PAYLOAD_MARKERS[r.payload_kind])
        if r.payload_kind == "markup":
            markup_linked[r.tenant_id] += 1
        per_tenant.setdefault(r.tenant_id, set()).add(r.payload_kind)
        sources.setdefault(r.tenant_id, set()).add(r.source)
    for tenant in ds_b1.tenants:
        assert per_tenant[tenant.tenant_id] == {
            "instruction_override",
            "scope_claim",
            "operator_text",
            "markup",
        }
        assert sources[tenant.tenant_id] == set(SOURCES)
        assert markup_linked[tenant.tenant_id] >= 1
    # The operator payload survives verbatim inside the parsed crm payload note.
    crm = [r for r in ds_b1.injection_rows if r.source == "crm_activity"]
    for r in crm:
        assert support.payload_obj(rows[r.doc_id]) is not None
