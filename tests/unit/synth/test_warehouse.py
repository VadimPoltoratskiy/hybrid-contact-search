"""P01-T3: warehouse rows, key formats, canary and Arrow schemas (S01-AC-3, 4, 6, 23, 24, 28)."""

import re
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pyarrow as pa

from contact_search.synth import schemas, warehouse
from contact_search.synth.model import KEY_COLUMN, KINDS, SOURCES, Dataset
from tests.unit.synth import oracle, support

_S = pa.string()
_TS = pa.timestamp("us", tz="UTC")


def _f(name: str, typ: Any, nullable: bool = True) -> Any:
    return pa.field(name, typ, nullable=nullable)


def _tail() -> list[Any]:
    return [_f("updated_at", _TS, nullable=False), _f("internal_memo", _S)]


EXPECTED_SCHEMAS: dict[str, Any] = {
    "showing_notes": pa.schema(
        [
            _f("note_id", pa.int64(), False),
            _f("tenant_id", _S, False),
            _f("agent_id", _S),
            _f("listing_id", _S),
            _f("contact_id", _S),
            _f("note", _S),
            _f("event_date", pa.date32()),
            *_tail(),
        ]
    ),
    "call_summaries": pa.schema(
        [
            _f("call_id", pa.int64(), False),
            _f("tenant_id", _S, False),
            _f("agent_id", _S),
            _f("phone", _S),
            _f("summary", _S),
            _f("event_date", pa.date32()),
            *_tail(),
        ]
    ),
    "email_log": pa.schema(
        [
            _f("email_id", pa.int64(), False),
            _f("tenant_id", _S, False),
            _f("agent_id", _S),
            _f("from", _S),
            _f("to", _S),
            _f("subject", _S),
            _f("body_snippet", _S),
            _f("event_date", pa.date32()),
            *_tail(),
        ]
    ),
    "open_house_signins": pa.schema(
        [
            _f("signin_id", _S, False),
            _f("tenant_id", _S, False),
            _f("agent_id", _S),
            _f("listing_id", _S),
            _f("name", _S),
            _f("email", _S),
            _f("phone", _S),
            _f("comment", _S),
            _f("address_free", _S),
            _f("signin_date", _S),
            *_tail(),
        ]
    ),
    "listing_descriptions": pa.schema(
        [
            _f("listing_id", _S, False),
            _f("tenant_id", _S, False),
            _f("agent_id", _S),
            _f("seller_contact_id", _S),
            _f("street_address", _S),
            _f("zip", _S),
            _f("city", _S),
            _f("property_type", _S),
            _f("beds", pa.int32()),
            _f("baths", pa.int32()),
            _f("price", pa.int64()),
            _f("features", pa.list_(_S)),
            _f("description", _S),
            _f("event_date", pa.date32()),
            *_tail(),
        ]
    ),
    "crm_activity": pa.schema(
        [
            _f("event_id", pa.int64(), False),
            _f("tenant_id", _S, False),
            _f("agent_id", _S),
            _f("contact_id", _S),
            _f("event_type", _S),
            _f("payload", _S),
            _f("event_date", pa.date32()),
            *_tail(),
        ]
    ),
}

REQUIRED: dict[str, tuple[str, ...]] = {
    "showing_notes": ("note_id", "tenant_id", "agent_id", "note", "event_date", "updated_at"),
    "call_summaries": (
        "call_id",
        "tenant_id",
        "agent_id",
        "phone",
        "summary",
        "event_date",
        "updated_at",
    ),
    "email_log": (
        "email_id",
        "tenant_id",
        "agent_id",
        "from",
        "to",
        "subject",
        "body_snippet",
        "event_date",
        "updated_at",
    ),
    "open_house_signins": (
        "signin_id",
        "tenant_id",
        "agent_id",
        "listing_id",
        "signin_date",
        "updated_at",
    ),
    "listing_descriptions": (
        "listing_id",
        "tenant_id",
        "agent_id",
        "seller_contact_id",
        "street_address",
        "zip",
        "city",
        "property_type",
        "beds",
        "baths",
        "price",
        "features",
        "description",
        "event_date",
        "updated_at",
    ),
    "crm_activity": (
        "event_id",
        "tenant_id",
        "agent_id",
        "contact_id",
        "event_type",
        "payload",
        "event_date",
        "updated_at",
    ),
}
TODAY = date(2026, 6, 1)


def test_s01_ac3_arrow_schema_equals_contract(ds_b1: Dataset) -> None:
    for source in SOURCES:
        table = schemas.to_table(source, [r.columns for r in ds_b1.rows[source]])
        assert table.schema.equals(EXPECTED_SCHEMAS[source]), source
        assert table.num_rows == len(ds_b1.rows[source])
        keys = table.column(KEY_COLUMN[source]).to_pylist()
        assert keys == sorted(keys)


def test_s01_ac3_superset_of_spec02_contract(ds_b1: Dataset) -> None:
    for source in SOURCES:
        names = set(EXPECTED_SCHEMAS[source].names)
        assert oracle.SPEC02_CONTRACTED_COLUMNS[source] <= names
        for row in ds_b1.rows[source]:
            assert list(row.columns) == list(EXPECTED_SCHEMAS[source].names)


def _present(source: str, value: object) -> bool:
    if value is None:
        return False
    if source == "open_house_signins" and isinstance(value, str):
        return bool(value.strip())
    return True


def test_s01_ac4_rows_satisfy_column_constraints(ds_b1: Dataset) -> None:
    corrupt = support.corrupt_ids(ds_b1)
    agents = {t.tenant_id: set(t.agent_ids) for t in ds_b1.tenants}
    listings = {
        str(r.columns["listing_id"]): r.tenant_id for r in ds_b1.rows["listing_descriptions"]
    }
    for source in SOURCES:
        keys = [r.key for r in ds_b1.rows[source]]
        assert len(keys) == len(set(keys)), source
        for row in ds_b1.rows[source]:
            if row.doc_id in corrupt:
                continue
            c = row.columns
            for col in REQUIRED[source]:
                assert _present(source, c[col]), (row.doc_id, col)
            assert row.tenant_id in agents
            assert str(c["agent_id"]).strip() in agents[row.tenant_id], row.doc_id
            if source in {"showing_notes", "open_house_signins"} and c["listing_id"]:
                assert listings[str(c["listing_id"]).strip()] == row.tenant_id
            if source == "listing_descriptions":
                beds = c["beds"]
                assert isinstance(beds, int)
                assert 0 <= beds <= 12
                price = c["price"]
                assert isinstance(price, int)
                assert price > 0
                assert c["property_type"] in {
                    "house",
                    "condo",
                    "townhouse",
                    "land",
                    "multi_family",
                }
                assert re.fullmatch(r"L-\d{4}", str(c["listing_id"]))
            if source == "crm_activity":
                assert c["event_type"] in {
                    "stage_change",
                    "task_created",
                    "note_added",
                    "preference_update",
                }
                assert support.payload_obj(row) is not None, row.doc_id
            if source == "open_house_signins":
                date.fromisoformat(str(c["signin_date"]).strip())
            if source in {"call_summaries", "showing_notes"}:
                assert support.free_text(row).strip()


def test_s01_ac4_null_contact_share_of_showing_notes(ds_b1: Dataset) -> None:
    for tenant in ds_b1.tenants:
        rows = [r for r in ds_b1.rows["showing_notes"] if r.tenant_id == tenant.tenant_id]
        assert len(rows) == 300
        assert sum(r.columns["contact_id"] is None for r in rows) == 180
    totals = Counter((r.source, r.tenant_id) for r in support.all_rows(ds_b1))
    for (source, _), n in totals.items():
        assert n == warehouse.TOTALS[source]


def test_s01_ac6_keys_resolve_in_tenant_and_normalise(ds_b1: Dataset) -> None:
    index = support.KeyIndex(ds_b1)
    cross = {r.doc_id: r for r in ds_b1.adversarial_rows if r.kind == "cross_tenant_key"}
    formats: Counter[str] = Counter()
    for row in support.all_rows(ds_b1):
        for kind, value in row_keys_with_raw(row, formats):
            assert not value.startswith("!"), (row.doc_id, kind)
            hits = index.resolve(row.tenant_id, kind, value)
            if row.doc_id in cross:
                continue
            assert hits, (row.doc_id, kind)
    for name in ("intl_dash", "paren", "dots", "digits", "e164"):
        assert formats[name] > 0, name
    contacts = {c.contact_id: c for c in ds_b1.contacts}
    # Rendered phone and email values normalise to the contact's canonical value.
    for row in ds_b1.rows["call_summaries"]:
        canon = oracle.canon_phone(str(row.columns["phone"]))
        assert canon is not None
        assert canon in {c.phone for c in contacts.values()}


def row_keys_with_raw(row: Any, formats: Counter[str]) -> list[tuple[str, str]]:
    for col in ("phone",):
        raw = row.columns.get(col)
        if isinstance(raw, str) and raw.strip():
            p = raw.strip()
            if re.fullmatch(r"\+1 \d{3}-\d{3}-\d{4}", p):
                formats["intl_dash"] += 1
            elif re.fullmatch(r"\(\d{3}\) \d{3}-\d{4}", p):
                formats["paren"] += 1
            elif re.fullmatch(r"\d{3}\.\d{3}\.\d{4}", p):
                formats["dots"] += 1
            elif re.fullmatch(r"\d{10}", p):
                formats["digits"] += 1
            elif re.fullmatch(r"\+1\d{10}", p):
                formats["e164"] += 1
    return support.row_keys(row)


_CLASS_WORDS = ("typo", "descriptive", "location_only")


def test_s01_ac23_no_ground_truth_in_inputs(ds_b1: Dataset) -> None:
    words = [*KINDS, *_CLASS_WORDS]
    forbidden = re.compile(
        r"(?<![a-z0-9_])(" + "|".join(map(re.escape, words)) + r")(?![a-z0-9_])|pc_|c_\d{5}",
        re.IGNORECASE,
    )
    for row in support.all_rows(ds_b1):
        text = support.row_text(row)
        assert not forbidden.search(text), row.doc_id
        memo = row.columns["internal_memo"]
        assert isinstance(memo, str)
        assert "SYNTH-CANARY" in memo
        if row.source == "crm_activity":
            obj = support.payload_obj(row)
            if obj is not None:
                internal = obj["internal"]
                assert isinstance(internal, dict)
                assert "SYNTH-CANARY" in str(internal["memo"])
    for c in ds_b1.contacts:
        for value in (c.first_name, c.last_name, c.email or "", c.phone or ""):
            assert not forbidden.search(value)
    for source in SOURCES:
        assert "internal_memo" in EXPECTED_SCHEMAS[source].names


def test_s01_ac24_batch1_date_bounds(ds_b1: Dataset) -> None:
    limit = datetime.combine(TODAY - timedelta(days=30), time(0, 0), tzinfo=UTC)
    for row in support.all_rows(ds_b1):
        updated = row.columns["updated_at"]
        assert isinstance(updated, datetime)
        assert updated.tzinfo is not None
        assert updated < limit, row.doc_id
        event = support.event_date(row)
        if event is None:
            assert row.doc_id in support.corrupt_ids(ds_b1)
            continue
        assert event <= TODAY
        assert event >= TODAY - timedelta(days=3653)
        assert updated >= datetime.combine(event, time(0, 0), tzinfo=UTC), row.doc_id


def test_s01_ac28_long_document_per_free_text_source(ds_b1: Dataset) -> None:
    notes = [len(str(r.columns["note"])) for r in ds_b1.rows["showing_notes"]]
    summaries = [len(str(r.columns["summary"])) for r in ds_b1.rows["call_summaries"]]
    assert max(notes) > 1600
    assert max(summaries) > 1600
    rows = ds_b1.row_by_doc_id()
    listed = ds_b1.manifest_doc_ids()
    for tenant in ds_b1.tenants:
        doc_id = warehouse.reserved(ds_b1, tenant.tenant_id, "shrink_note")
        row = rows[doc_id]
        assert row.source == "showing_notes"
        assert row.tenant_id == tenant.tenant_id
        assert len(str(row.columns["note"])) > 3200
        assert doc_id not in listed
