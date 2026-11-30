"""Test-side views over a generated dataset: text columns, key resolution, linked rows.

Everything here is recomputed from the rows with the system's normalisation (``oracle``),
never read back from synth helpers.
"""

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from contact_search.adapters.gazetteer import Gazetteer
from contact_search.synth import gazetteer as synth_gazetteer
from contact_search.synth.model import Dataset, SourceRow
from tests.unit.synth import oracle

TEXT_COLUMNS: Final[dict[str, tuple[str, ...]]] = {
    "showing_notes": ("note",),
    "call_summaries": ("summary",),
    "email_log": ("subject", "body_snippet"),
    "open_house_signins": ("name", "comment", "address_free"),
    "listing_descriptions": ("street_address", "description"),
    "crm_activity": ("payload",),
}
# Text-bearing fields (payload "note" for crm_activity).
FREE_TEXT: Final[dict[str, str]] = {
    "showing_notes": "note",
    "call_summaries": "summary",
    "email_log": "body_snippet",
    "open_house_signins": "comment",
    "listing_descriptions": "description",
    "crm_activity": "payload",
}


def all_rows(ds: Dataset) -> Iterator[SourceRow]:
    for rows in ds.rows.values():
        yield from rows


def payload_obj(row: SourceRow) -> dict[str, object] | None:
    try:
        obj = json.loads(str(row.columns["payload"]))
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def row_text(row: SourceRow) -> str:
    """All text-bearing content of the row, payload included."""
    parts = []
    for col in TEXT_COLUMNS[row.source]:
        value = row.columns.get(col)
        if isinstance(value, str):
            parts.append(value)
    return "\n".join(parts)


def free_text(row: SourceRow) -> str:
    """The free-text field; for crm_activity, the payload ``note``."""
    if row.source == "crm_activity":
        obj = payload_obj(row)
        return str(obj.get("note", "")) if obj else ""
    value = row.columns.get(FREE_TEXT[row.source])
    return value if isinstance(value, str) else ""


def row_keys(row: SourceRow) -> list[tuple[str, str]]:
    """``(kind, canonical value)`` of every contact key the row carries."""
    c = row.columns
    out: list[tuple[str, str]] = []
    if row.source in {"showing_notes", "crm_activity"} and c.get("contact_id"):
        out.append(("contact_id", str(c["contact_id"])))
    if row.source == "listing_descriptions" and c.get("seller_contact_id"):
        out.append(("contact_id", str(c["seller_contact_id"])))
    if row.source == "call_summaries" and c.get("phone"):
        out.append(("phone", oracle.canon_phone(str(c["phone"])) or "!" + str(c["phone"])))
    if row.source == "email_log":
        for col in ("from", "to"):
            for part in str(c.get(col) or "").split(", "):
                if part:
                    out.append(("email", oracle.canon_email(part) or "!" + part))
    if row.source == "open_house_signins":
        email = str(c.get("email") or "").strip()
        phone = str(c.get("phone") or "").strip()
        if email:
            out.append(("email", oracle.canon_email(email) or "!" + email))
        if phone:
            out.append(("phone", oracle.canon_phone(phone) or "!" + phone))
    return out


class KeyIndex:
    """Contacts by canonical key, per tenant (the system's normalisation)."""

    def __init__(self, ds: Dataset) -> None:
        self.by: dict[tuple[str, str, str], set[str]] = defaultdict(set)
        self.any_tenant: dict[tuple[str, str], set[str]] = defaultdict(set)
        for ct in ds.contacts:
            keys = [("contact_id", ct.contact_id)]
            if ct.email:
                keys.append(("email", oracle.canon_email(ct.email) or ""))
            if ct.phone:
                keys.append(("phone", oracle.canon_phone(ct.phone) or ""))
            for kind, value in keys:
                self.by[(ct.tenant_id, kind, value)].add(ct.contact_id)
                self.any_tenant[(kind, value)].add(ct.contact_id)

    def resolve(self, tenant_id: str, kind: str, value: str) -> set[str]:
        return set(self.by.get((tenant_id, kind, value), set()))

    def linked(self, row: SourceRow) -> set[str]:
        out: set[str] = set()
        for kind, value in row_keys(row):
            out |= self.resolve(row.tenant_id, kind, value)
        return out


def event_date(row: SourceRow) -> date | None:
    if row.source == "open_house_signins":
        raw = str(row.columns.get("signin_date") or "").strip()
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    value = row.columns.get("event_date")
    return value if isinstance(value, date) else None


def corrupt_ids(ds: Dataset) -> set[str]:
    return {r.doc_id for r in ds.corrupt_rows}


DEFECTS = {
    "showing_notes": ("missing_agent", "missing_agent_id"),
    "call_summaries": ("empty_text", "empty_text"),
    "email_log": ("missing_event_date", "invalid_event_date"),
    "open_house_signins": ("bad_date", "invalid_csv_value"),
    "listing_descriptions": ("out_of_range", "invalid_structured_value"),
    "crm_activity": ("malformed_json", "malformed_payload"),
}


def defects_of(row: SourceRow) -> set[str]:
    """Every listed defect this row shows (a scan, independent of the manifest)."""
    c = row.columns
    found: set[str] = set()
    if c.get("agent_id") is None or not str(c.get("agent_id")).strip():
        found.add("missing_agent")
    if row.source == "call_summaries" and not str(c.get("summary") or "").strip():
        found.add("empty_text")
    if row.source != "open_house_signins" and c.get("event_date") is None:
        found.add("missing_event_date")
    if row.source == "open_house_signins":
        try:
            date.fromisoformat(str(c.get("signin_date") or "").strip())
        except ValueError:
            found.add("bad_date")
        if not any(str(c.get(col) or "").strip() for col in ("name", "comment", "address_free")):
            found.add("empty_text")  # SPEC-02 joins exactly these three into the text
    if row.source == "listing_descriptions":
        beds = c.get("beds")
        if not isinstance(beds, int) or not 0 <= beds <= 12:
            found.add("out_of_range")
    if row.source == "crm_activity":
        try:
            obj = json.loads(str(c.get("payload")))
            if not isinstance(obj, dict):
                found.add("malformed_json")
        except json.JSONDecodeError:
            found.add("malformed_json")
    return found


def check_corrupt_rows(ds: Dataset, expected_per_tenant: Counter[tuple[int, str]]) -> None:
    rows = ds.row_by_doc_id()
    listed = {r.doc_id: r for r in ds.corrupt_rows}
    counts: Counter[tuple[str, int, str]] = Counter()
    for r in ds.corrupt_rows:
        defect, reason = DEFECTS[r.source]
        assert r.defect == defect
        assert r.expected_reason == reason
        assert r.expected_stage == "normalise"
        row = rows[r.doc_id]
        assert row.tenant_id == r.tenant_id
        assert row.source == r.source
        assert defects_of(row) == {defect}, r.doc_id
        counts[(r.tenant_id, r.batch, r.source)] += 1
    for row in all_rows(ds):
        if row.doc_id not in listed:
            assert defects_of(row) == set(), row.doc_id
    for tenant in ds.tenants:
        for (batch, source), n in expected_per_tenant.items():
            assert counts[(tenant.tenant_id, batch, source)] == n, (batch, source)


def _warehouse_runs(*datasets: Dataset) -> set[tuple[str, ...]]:
    runs: set[tuple[str, ...]] = set()
    for ds in datasets:
        for row in all_rows(ds):
            runs |= oracle.six_word_runs(row_text(row))
            if row.source == "crm_activity":
                obj = payload_obj(row)
                if obj:
                    runs |= oracle.six_word_runs(str(obj.get("note", "")))
    return runs


def check_six_word_runs(*datasets: Dataset) -> None:
    runs = _warehouse_runs(*datasets)
    for case in datasets[0].planted_cases:
        assert not oracle.six_word_runs(case.query) & runs, case.case_id
        if case.kind == "descriptive":
            attrs = dict(case.attributes or {})
            q = case.query.lower()
            assert f"{attrs['beds']}-bed" in q
            assert str(attrs["property_type"]) in oracle.words(q)
            for f in attrs["features"]:
                assert f in oracle.words(q)
            verb = {
                "seller": "selling",
                "buyer": "buying",
                "renter": "renting",
                "investor": "investing",
            }[str(attrs["intent"])]
            assert verb in oracle.words(q)
            entry = next(e for e in datasets[0].gazetteer if e.place_id == case.place_id)
            assert entry.name.lower() in q
            if attrs.get("timeframe_phrase"):
                assert str(attrs["timeframe_phrase"]) in q


# ---------------------------------------------------------------- attribute profiles

BEDS_RE: Final = re.compile(r"(\d+)-bed")
VERBS: Final[dict[str, str]] = {
    "seller": "selling",
    "buyer": "buying",
    "renter": "renting",
    "investor": "investing",
}
DESCRIPTIVE_TYPES: Final[tuple[str, ...]] = ("house", "condo", "townhouse")


def system_gazetteer(ds: Dataset) -> Gazetteer:
    """The system's gazetteer adapter over the dataset's (serialised) entries."""
    doc = synth_gazetteer.to_document(ds.gazetteer)
    entries = doc["entries"]
    if not isinstance(entries, list):
        raise TypeError("gazetteer document without entries")
    return Gazetteer.from_entries(entries)


@dataclass(frozen=True)
class Profile:
    """What a contact's linked, non-corrupt rows carry, recomputed with system helpers."""

    words: frozenset[str]
    beds: frozenset[int]
    listings: tuple[Mapping[str, object], ...]
    places: frozenset[str]

    def has_type(self, ptype: object) -> bool:
        return ptype in self.words or any(r["property_type"] == ptype for r in self.listings)

    def has_beds(self, beds: object) -> bool:
        return beds in self.beds or any(r["beds"] == beds for r in self.listings)

    def has_feature(self, feature: str) -> bool:
        return feature in self.words or any(
            feature in (r["features"] or [])  # type: ignore[operator]
            for r in self.listings
        )

    def has_intent(self, intent: str) -> bool:
        return VERBS[intent] in self.words or (intent == "seller" and bool(self.listings))

    def covers(self, attrs: Mapping[str, Any], place_id: str) -> bool:
        return (
            self.has_type(attrs["property_type"])
            and self.has_beds(attrs["beds"])
            and all(self.has_feature(f) for f in attrs["features"])
            and self.has_intent(str(attrs["intent"]))
            and place_id in self.places
        )


class Profiles:
    """Per-contact profiles of one dataset: linked rows by the system's key normalisation,
    places by the system gazetteer's ``scan`` and ``lookup``."""

    def __init__(self, ds: Dataset, gz: Gazetteer) -> None:
        self.ds = ds
        self.gz = gz
        index = KeyIndex(ds)
        corrupt = corrupt_ids(ds)
        self.linked: dict[str, list[SourceRow]] = defaultdict(list)
        for row in all_rows(ds):
            if row.doc_id in corrupt:
                continue
            for cid in index.linked(row):
                self.linked[cid].append(row)
        self._cache: dict[str, Profile] = {}

    def places_in(self, text: str) -> set[str]:
        return {m.place_id for _, _, m in self.gz.scan(text)}

    def of(self, contact_id: str) -> Profile:
        found = self._cache.get(contact_id)
        if found is not None:
            return found
        rows = self.linked.get(contact_id, [])
        words: set[str] = set()
        beds: set[int] = set()
        places: set[str] = set()
        listings = []
        for r in rows:
            text = row_text(r)
            words.update(oracle.words(text))
            beds.update(int(m) for m in BEDS_RE.findall(text))
            places |= self.places_in(text)
            if r.source == "listing_descriptions" and r.columns["seller_contact_id"] == contact_id:
                listings.append(r.columns)
                hit = self.gz.lookup(str(r.columns["street_address"]))
                if hit is not None:
                    places.add(hit.place_id)
        found = Profile(frozenset(words), frozenset(beds), tuple(listings), frozenset(places))
        self._cache[contact_id] = found
        return found
