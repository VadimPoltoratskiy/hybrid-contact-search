"""The generator's own runtime self-check (S01-AC-30) for S01-AC-2..29 and 33..37.

S01-AC-25 (byte-identical output across processes with different ``PYTHONHASHSEED``) is a
property of two runs, not of one dataset, so no single-run check can confirm it; it is proved by
``test_s01_ac25_*`` (subprocess runs). Every other AC in the range has a check here. S01-AC-27
compares each batch-2 ``resaved`` and ``noncontracted_only`` row with its batch-1 version, so a
batch-2 check takes the batch-1 dataset as ``baseline``.

It uses synth's own geohash, normalisation and Jaro-Winkler (``rapidfuzz``), never the
system's (ARCH-07a). ``Violation.code`` is the AC id; ``detail`` names a row, case or contact
id, never a token or row text. S01-AC-38 (an infeasible ``shared_place`` variant) is raised by
the ``plant_shared_place`` stage, which checks its own output with ``shared_place_violations``.
"""

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Final

from contact_search.synth import dates, geo, lists, schemas
from contact_search.synth.cases import norm_name
from contact_search.synth.crm import edits, jw
from contact_search.synth.model import (
    DEFECT_REASON,
    KEY_COLUMN,
    KIND_CLASS,
    KINDS,
    SHARED_PLACE_VARIANT,
    SOURCE_DEFECT,
    SOURCES,
    Contact,
    Dataset,
    GazetteerEntry,
    Params,
    PlantedCase,
    SourceRow,
)


@dataclass(frozen=True)
class Violation:
    code: str
    detail: str


MIN_CASES: Final[dict[str, int]] = {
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
# Exactly this many ``shared_place`` descriptive cases per tenant (Decision S01-Q14). The
# ``descriptive`` minimum above counts the cases outside the variant.
SHARED_PLACE_CASES: Final = 6
REQUIRED: Final[dict[str, tuple[str, ...]]] = {
    "showing_notes": ("agent_id", "note", "event_date"),
    "call_summaries": ("agent_id", "phone", "summary", "event_date"),
    "email_log": ("agent_id", "from", "to", "subject", "body_snippet", "event_date"),
    "open_house_signins": ("agent_id", "listing_id", "signin_date"),
    "listing_descriptions": (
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
    ),
    "crm_activity": ("agent_id", "contact_id", "event_type", "payload", "event_date"),
}
TEXT_COLUMNS: Final[dict[str, tuple[str, ...]]] = {
    "showing_notes": ("note",),
    "call_summaries": ("summary",),
    "email_log": ("subject", "body_snippet"),
    "open_house_signins": ("name", "comment", "address_free"),
    "listing_descriptions": ("street_address", "description"),
    "crm_activity": ("payload",),
}
# Words the system treats as vocabulary that a person name must never be (S01-AC-22).
VOCAB_GUARD: Final[frozenset[str]] = frozenset(
    {
        *lists.FEATURES,
        *lists.PROPERTY_TYPES,
        *lists.INTENTS,
        *lists.INTENT_VERBS.values(),
        "apartment", "duplex", "townhome", "condominium", "multifamily", "family", "multi",
        "buy", "sell", "rent", "lease", "invest", "investment", "purchase",
        "last", "this", "year", "month", "spring", "summer", "autumn", "fall", "winter",
        "dock", "attic", "sauna", "elevator", "pools", "swimming", "panels",
    }
)  # fmt: skip
_EMAIL_RE: Final = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$")
_PHONE_OK: Final = re.compile(r"^\+?[0-9()\-. ]+$")
_PHONE_CANON: Final = re.compile(r"^\+1\d{3}55501\d{2}$")
_WORD_RE: Final = re.compile(r"\w+")
_BEDS_RE: Final = re.compile(r"(\d+)-bed")
_NON_PLACE: Final = re.compile(r"[^a-z0-9 ]")
_HOUSE_NO: Final = re.compile(r"^\d+[a-z]?\s+")
_FORBIDDEN_TEXT: Final = re.compile(
    r"(?<![a-z0-9_])("
    + "|".join(re.escape(k) for k in (*KINDS, "typo", "descriptive", "location_only"))
    + r")(?![a-z0-9_])|pc_|c_\d{5}",
    re.IGNORECASE,
)
_VERBS: Final = lists.INTENT_VERBS


# ---------------------------------------------------------------- own normalisation


def canon_email(raw: str) -> str | None:
    text = raw
    if "<" in text and ">" in text:
        text = text[text.index("<") + 1 : text.index(">")]
    text = text.strip().lower()
    return text if _EMAIL_RE.match(text) else None


def canon_phone(raw: str) -> str | None:
    text = raw.strip()
    if not text or not _PHONE_OK.match(text):
        return None
    digits = "".join(ch for ch in text if ch.isdigit())
    if text.startswith("+"):
        return "+" + digits
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return None


def norm_place(text: str) -> str:
    return " ".join(_NON_PLACE.sub(" ", text.lower()).split())


def words(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def six_runs(text: str) -> set[tuple[str, ...]]:
    w = words(text)
    return {tuple(w[i : i + 6]) for i in range(len(w) - 5)}


def _payload(row: SourceRow) -> dict[str, object] | None:
    try:
        obj = json.loads(str(row.columns.get("payload")))
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def row_text(row: SourceRow) -> str:
    return "\n".join(
        v for c in TEXT_COLUMNS[row.source] if isinstance(v := row.columns.get(c), str)
    )


def free_text(row: SourceRow) -> str:
    if row.source == "crm_activity":
        obj = _payload(row)
        return str(obj.get("note", "")) if obj else ""
    field = {
        "showing_notes": "note",
        "call_summaries": "summary",
        "email_log": "body_snippet",
        "open_house_signins": "comment",
        "listing_descriptions": "description",
    }[row.source]
    value = row.columns.get(field)
    return value if isinstance(value, str) else ""


def row_keys(row: SourceRow) -> list[tuple[str, str | None]]:
    c = row.columns
    out: list[tuple[str, str | None]] = []
    if row.source in ("showing_notes", "crm_activity") and c.get("contact_id"):
        out.append(("contact_id", str(c["contact_id"])))
    if row.source == "listing_descriptions" and c.get("seller_contact_id"):
        out.append(("contact_id", str(c["seller_contact_id"])))
    if row.source == "call_summaries" and c.get("phone"):
        out.append(("phone", canon_phone(str(c["phone"]))))
    if row.source == "email_log":
        for col in ("from", "to"):
            for part in str(c.get(col) or "").split(", "):
                if part:
                    out.append(("email", canon_email(part)))
    if row.source == "open_house_signins":
        email = str(c.get("email") or "").strip()
        phone = str(c.get("phone") or "").strip()
        if email:
            out.append(("email", canon_email(email)))
        if phone:
            out.append(("phone", canon_phone(phone)))
    return out


def event_of(row: SourceRow) -> date | None:
    if row.source == "open_house_signins":
        try:
            return date.fromisoformat(str(row.columns.get("signin_date") or "").strip())
        except ValueError:
            return None
    value = row.columns.get("event_date")
    return value if isinstance(value, date) else None


def defects_of(row: SourceRow) -> set[str]:
    c = row.columns
    found: set[str] = set()
    if c.get("agent_id") is None or not str(c.get("agent_id")).strip():
        found.add("missing_agent")
    if row.source == "call_summaries" and not str(c.get("summary") or "").strip():
        found.add("empty_text")
    if row.source != "open_house_signins" and c.get("event_date") is None:
        found.add("missing_event_date")
    if row.source == "open_house_signins" and event_of(row) is None:
        found.add("bad_date")
    if row.source == "open_house_signins" and not any(
        str(c.get(col) or "").strip() for col in ("name", "comment", "address_free")
    ):
        found.add("empty_text")
    if row.source == "listing_descriptions":
        beds = c.get("beds")
        if not isinstance(beds, int) or not 0 <= beds <= 12:
            found.add("out_of_range")
    if row.source == "crm_activity" and _payload(row) is None:
        found.add("malformed_json")
    return found


# ---------------------------------------------------------------- shared indexes


@dataclass(frozen=True)
class SellerListing:
    """The structured columns of a listing the contact sells."""

    property_type: object
    beds: object
    features: tuple[str, ...]
    place_id: str | None


@dataclass(frozen=True)
class AttributeProfile:
    """What a contact's linked, non-corrupt rows carry (S01-AC-13 "linked documents").

    ``words`` and ``beds`` come from every text column (the crm payload JSON included);
    ``listings`` are the rows the contact sells; ``places`` are the gazetteer entries named in
    a text column or resolved from a sold listing's ``street_address``.
    """

    words: frozenset[str]
    beds: frozenset[int]
    listings: tuple[SellerListing, ...]
    places: frozenset[str]


class Index:
    """Contacts, keys, aliases and linked rows of one dataset; shared by the checks and by
    the ``shared_place`` stage, so both use one definition of "linked documents carry X"."""

    def __init__(self, ds: Dataset) -> None:
        self.ds = ds
        self.rows = ds.row_by_doc_id()
        self.contacts = {c.contact_id: c for c in ds.contacts}
        self.by_tenant: dict[str, list[Contact]] = defaultdict(list)
        self.keys: dict[tuple[str, str, str], set[str]] = defaultdict(set)
        self.keys_any: dict[tuple[str, str], set[str]] = defaultdict(set)
        for c in ds.contacts:
            self.by_tenant[c.tenant_id].append(c)
            entries = [("contact_id", c.contact_id)]
            if c.email:
                entries.append(("email", c.email))
            if c.phone:
                entries.append(("phone", c.phone))
            for kind, value in entries:
                self.keys[(c.tenant_id, kind, value)].add(c.contact_id)
                self.keys_any[(kind, value)].add(c.contact_id)
        self.alias: dict[str, GazetteerEntry] = {}
        self.alias_clash: list[str] = []
        for e in ds.gazetteer:
            for a in {norm_place(e.name), *e.aliases}:
                if a in self.alias and self.alias[a].place_id != e.place_id:
                    self.alias_clash.append(a)
                self.alias[a] = e
        # Aliases by their token run, so ``places_in`` looks up n-grams instead of scanning.
        self._alias_runs = {" ".join(a.split()): e for a, e in self.alias.items()}
        self._alias_len = max((len(a.split()) for a in self.alias), default=0)
        self._places: dict[str, frozenset[str]] = {}
        # (geohash5, geohash6) of every street, for the neighbouring-street pattern (S01-AC-36)
        self.street_cells = {
            e.place_id: (geo.encode(e.lat, e.lng, 5), geo.encode(e.lat, e.lng, 6))
            for e in ds.gazetteer
            if e.kind == "street"
        }
        self.entries = {e.place_id: e for e in ds.gazetteer}
        self.corrupt = {r.doc_id for r in ds.corrupt_rows}
        self.linked: dict[str, list[SourceRow]] = defaultdict(list)
        for row in self.rows.values():
            if row.doc_id in self.corrupt:
                continue
            for cid in self.link(row):
                self.linked[cid].append(row)
        self._profiles: dict[str, AttributeProfile] = {}

    def link(self, row: SourceRow) -> set[str]:
        out: set[str] = set()
        for kind, value in row_keys(row):
            if value is not None:
                out |= self.keys.get((row.tenant_id, kind, value), set())
        return out

    def lookup(self, text: str) -> GazetteerEntry | None:
        key = norm_place(text)
        hit = self.alias.get(key)
        if hit is None:
            hit = self.alias.get(_HOUSE_NO.sub("", key, count=1))
        return hit

    def places_in(self, text: str) -> set[str]:
        """Every entry with an alias that is a contiguous token run of the text."""
        found = self._places.get(text)
        if found is None:
            tokens = norm_place(text).split()
            hits = set()
            for n in range(1, self._alias_len + 1):
                for i in range(len(tokens) - n + 1):
                    hit = self._alias_runs.get(" ".join(tokens[i : i + n]))
                    if hit is not None:
                        hits.add(hit.place_id)
            found = frozenset(hits)
            self._places[text] = found
        return set(found)

    def profile_of_rows(self, contact_id: str, rows: Iterable[SourceRow]) -> AttributeProfile:
        """The profile of ``contact_id`` if ``rows`` were its linked, non-corrupt rows."""
        w: set[str] = set()
        beds: set[int] = set()
        places: set[str] = set()
        listings: list[SellerListing] = []
        for r in rows:
            text = row_text(r)
            w.update(words(text))
            beds.update(int(m) for m in _BEDS_RE.findall(text))
            places |= self.places_in(text)
            if r.source == "listing_descriptions" and r.columns["seller_contact_id"] == contact_id:
                hit = self.lookup(str(r.columns["street_address"]))
                feats = r.columns["features"]
                listings.append(
                    SellerListing(
                        property_type=r.columns["property_type"],
                        beds=r.columns["beds"],
                        features=tuple(str(f) for f in feats) if isinstance(feats, list) else (),
                        place_id=hit.place_id if hit is not None else None,
                    )
                )
        places.update(x.place_id for x in listings if x.place_id is not None)
        return AttributeProfile(frozenset(w), frozenset(beds), tuple(listings), frozenset(places))

    def profile_of(self, contact_id: str) -> AttributeProfile:
        found = self._profiles.get(contact_id)
        if found is None:
            found = self.profile_of_rows(contact_id, self.linked.get(contact_id, []))
            self._profiles[contact_id] = found
        return found


_Index = Index


def profile_of(ix: Index, contact_id: str) -> AttributeProfile:
    return ix.profile_of(contact_id)


def has_type(p: AttributeProfile, property_type: object) -> bool:
    return property_type in p.words or any(x.property_type == property_type for x in p.listings)


def has_beds(p: AttributeProfile, beds: object) -> bool:
    return beds in p.beds or any(x.beds == beds for x in p.listings)


def has_feature(p: AttributeProfile, feature: str) -> bool:
    return feature in p.words or any(feature in x.features for x in p.listings)


def has_intent(p: AttributeProfile, intent: str) -> bool:
    return _VERBS.get(intent) in p.words or (intent == "seller" and bool(p.listings))


def names_place(p: AttributeProfile, place_id: str) -> bool:
    return place_id in p.places


def covers(p: AttributeProfile, attributes: Mapping[str, object], place_id: str) -> bool:
    """The full combination: type, beds, every feature, intent and the place (S01-AC-13)."""
    features = attributes.get("features") or ()
    if not isinstance(features, list | tuple):
        return False
    return (
        has_type(p, attributes.get("property_type"))
        and has_beds(p, attributes.get("beds"))
        and all(has_feature(p, str(f)) for f in features)
        and has_intent(p, str(attributes.get("intent")))
        and names_place(p, place_id)
    )


def _all_rows(ds: Dataset) -> Iterator[SourceRow]:
    for rows in ds.rows.values():
        yield from rows


# ---------------------------------------------------------------- checks


def _ac2(ds: Dataset, ix: Index) -> Iterator[Violation]:
    if len(ds.tenants) != 2:
        yield Violation("S01-AC-2", "tenant count")
    for t in ds.tenants:
        if len(t.agent_ids) != 4:
            yield Violation("S01-AC-2", f"{t.tenant_id} agent count")
        contacts = ix.by_tenant[t.tenant_id]
        if len(contacts) != 150:
            yield Violation("S01-AC-2", f"{t.tenant_id} contact count")
        owned: set[str] = set()
        for c in contacts:
            if not c.agent_ids or not set(c.agent_ids) <= set(t.agent_ids):
                yield Violation("S01-AC-2", f"{c.contact_id} agent_ids")
            owned.update(c.agent_ids)
        agents = t.agents
        if sum(a.restricted for a in agents) != 1:
            yield Violation("S01-AC-2", f"{t.tenant_id} restricted agent")
        for agent in agents:
            if agent.tenant_id != t.tenant_id or agent.agent_id not in owned:
                yield Violation("S01-AC-2", f"{agent.agent_id} agent without contact")


def _ac3(ds: Dataset) -> Iterator[Violation]:
    for source in SOURCES:
        names = schemas.column_names(source)
        for row in ds.rows[source]:
            if tuple(row.columns) != names:
                yield Violation("S01-AC-3", row.doc_id)


def _ac4(ds: Dataset, ix: Index) -> Iterator[Violation]:
    agents = {t.tenant_id: set(t.agent_ids) for t in ds.tenants}
    for source in SOURCES:
        keys = [r.key for r in ds.rows[source]]
        if len(keys) != len(set(keys)):
            yield Violation("S01-AC-4", f"{source} duplicate key")
        for row in ds.rows[source]:
            c = row.columns
            if row.tenant_id not in agents or c.get(KEY_COLUMN[source]) is None:
                yield Violation("S01-AC-4", row.doc_id)
                continue
            if not isinstance(c.get("updated_at"), datetime):
                yield Violation("S01-AC-4", f"{row.doc_id} updated_at")
            if row.doc_id in ix.corrupt:
                continue
            for col in REQUIRED[source]:
                v = c.get(col)
                if v is None or (isinstance(v, str) and not v.strip() and col != "features"):
                    yield Violation("S01-AC-4", f"{row.doc_id} {col}")
            if str(c.get("agent_id") or "").strip() not in agents[row.tenant_id]:
                yield Violation("S01-AC-4", f"{row.doc_id} agent")
            if defects_of(row):
                yield Violation("S01-AC-4", f"{row.doc_id} constraint")
            if source == "listing_descriptions":
                price = c.get("price")
                if c.get("property_type") not in lists.PROPERTY_TYPES or not (
                    isinstance(price, int) and price > 0
                ):
                    yield Violation("S01-AC-4", f"{row.doc_id} listing value")
            if source == "crm_activity" and c.get("event_type") not in lists.EVENT_TYPES:
                yield Violation("S01-AC-4", f"{row.doc_id} event_type")


def _ac5(ds: Dataset, ix: Index) -> Iterator[Violation]:
    if len(ix.contacts) != len(ds.contacts):
        yield Violation("S01-AC-5", "duplicate contact id")
    for c in ds.contacts:
        if not re.fullmatch(r"c_\d{5}", c.contact_id):
            yield Violation("S01-AC-5", c.contact_id)
        if c.email is not None and (
            c.email != c.email.lower() or c.email.rsplit("@", 1)[-1] not in lists.EMAIL_DOMAINS
        ):
            yield Violation("S01-AC-5", f"{c.contact_id} email")
        if c.phone is not None and not _PHONE_CANON.match(c.phone):
            yield Violation("S01-AC-5", f"{c.contact_id} phone")
        if c.address is not None:
            e = ix.entries.get(c.address.street_place_id)
            if e is None or (e.lat, e.lng) != (c.address.lat, c.address.lng):
                yield Violation("S01-AC-5", f"{c.contact_id} address")


def _ac6(ds: Dataset, ix: Index) -> Iterator[Violation]:
    cross = {r.doc_id for r in ds.adversarial_rows if r.kind == "cross_tenant_key"}
    for row in _all_rows(ds):
        for kind, value in row_keys(row):
            if value is None:
                yield Violation("S01-AC-6", f"{row.doc_id} unparsable {kind}")
            elif row.doc_id not in cross and not ix.keys.get((row.tenant_id, kind, value)):
                yield Violation("S01-AC-6", f"{row.doc_id} {kind}")


def _ac7(ds: Dataset, ix: Index) -> Iterator[Violation]:
    kinds = Counter(e.kind for e in ds.gazetteer)
    if kinds != {"street": 96, "neighbourhood": 12, "zip": 12, "city": 3}:
        yield Violation("S01-AC-7", "entry counts")
    for a in ix.alias_clash:
        yield Violation("S01-AC-7", f"alias {a}")
    for e in ds.gazetteer:
        want = "fine" if e.kind in ("street", "neighbourhood") else "coarse"
        if e.precision != want:
            yield Violation("S01-AC-7", f"{e.place_id} precision")
    if [e.place_id for e in ds.gazetteer] != sorted(e.place_id for e in ds.gazetteer):
        yield Violation("S01-AC-7", "entry order")
    for c in ds.contacts:
        if c.address is not None:
            for text in (c.address.street, c.address.zip, c.address.city):
                if ix.lookup(text) is None:
                    yield Violation("S01-AC-7", f"{c.contact_id} address")
    for row in _all_rows(ds):
        mentions = []
        if row.source == "listing_descriptions":
            mentions.append(str(row.columns.get("street_address") or ""))
        if row.source == "open_house_signins" and str(row.columns.get("address_free")).strip():
            mentions.append(str(row.columns["address_free"]))
        if row.source == "crm_activity":
            obj = _payload(row)
            if obj and "address" in obj:
                mentions.append(str(obj["address"]))
        for m in mentions:
            if ix.lookup(m) is None:
                yield Violation("S01-AC-7", f"{row.doc_id} address")
    for case in ds.planted_cases:
        if case.place_id is not None and ix.places_in(case.query) != {case.place_id}:
            yield Violation("S01-AC-7", f"{case.case_id} place")


def _ac8(ds: Dataset) -> Iterator[Violation]:
    tokens = [u.token for u in ds.users]
    if len(ds.users) != 4 or len(set(tokens)) != 4:
        yield Violation("S01-AC-8", "user count or token uniqueness")
    for u in ds.users:
        if not re.fullmatch(r"hcs_[A-Za-z0-9_-]{43}", u.token):
            yield Violation("S01-AC-8", f"{u.user_id} token format")
    for t in ds.tenants:
        users = [u for u in ds.users if u.tenant_id == t.tenant_id]
        leads = [u for u in users if u.role == "team_lead"]
        agents = [u for u in users if u.role == "agent"]
        if len(leads) != 1 or set(leads[0].visible_agent_ids) != set(t.agent_ids):
            yield Violation("S01-AC-8", f"{t.tenant_id} team lead")
        if len(agents) != 1 or len(agents[0].visible_agent_ids) != 1:
            yield Violation("S01-AC-8", f"{t.tenant_id} restricted agent")
            continue
        own = agents[0].visible_agent_ids[0]
        if not any(own in c.agent_ids for c in ds.contacts if c.tenant_id == t.tenant_id):
            yield Violation("S01-AC-8", f"{t.tenant_id} restricted agent owns nothing")


def _ac9(ds: Dataset, p: Params) -> Iterator[Violation]:
    for t in ds.tenants:
        own = [c for c in ds.planted_cases if c.tenant_id == t.tenant_id]
        kinds = Counter(c.kind for c in own if c.variant != SHARED_PLACE_VARIANT)
        for kind, n in MIN_CASES.items():
            if kinds[kind] < n:
                yield Violation("S01-AC-9", f"{t.tenant_id} {kind} count")
        shared = [c for c in own if c.variant == SHARED_PLACE_VARIANT]
        if len(shared) != SHARED_PLACE_CASES or any(c.kind != "descriptive" for c in shared):
            yield Violation("S01-AC-9", f"{t.tenant_id} shared_place count")
        variants = Counter((c.kind, c.variant) for c in own)
        for need in (
            ("misspelt_name", "decoy", 1),
            ("location_only", "neighbour_cell", 1),
            ("location_only", "coarse", 1),
            ("descriptive", "timeframe", 2),
        ):
            if variants[(need[0], need[1])] < need[2]:
                yield Violation("S01-AC-9", f"{t.tenant_id} {need[1]} count")
    for case in ds.planted_cases:
        if not case.query or len(case.query) > p.query_max_len:
            yield Violation("S01-AC-9", f"{case.case_id} query")
        if case.kind != "injection_query" and case.query_class != KIND_CLASS[case.kind]:
            yield Violation("S01-AC-9", f"{case.case_id} query_class")
        if (case.kind == "possible_new_lead") == bool(case.expected_contact_ids):
            yield Violation("S01-AC-9", f"{case.case_id} expected contacts")


def _same_name(ix: Index, tenant_id: str, name: str) -> tuple[str, ...]:
    key = norm_name(name)
    return tuple(
        sorted(c.contact_id for c in ix.by_tenant[tenant_id] if norm_name(c.full_name) == key)
    )


def _ac10(ds: Dataset, ix: Index) -> Iterator[Violation]:
    for case in ds.planted_cases:
        if case.query_class == "name" and case.kind != "injection_query":
            target = ix.contacts[case.expected_contact_ids[0]]
            if case.query != target.full_name or case.expected_contact_ids != _same_name(
                ix, case.tenant_id, target.full_name
            ):
                yield Violation("S01-AC-10", case.case_id)
        if case.kind == "misspelt_name":
            target = ix.contacts[case.expected_contact_ids[0]]
            q, n = case.query.split(), target.full_name.split()
            if len(q) != len(n):
                yield Violation("S01-AC-10", case.case_id)
                continue
            d = [edits(a, b) for a, b in zip(q, n, strict=True)]
            names = {norm_name(c.full_name) for c in ix.by_tenant[case.tenant_id]}
            if max(d) > 2 or not any(1 <= x <= 2 for x in d) or norm_name(case.query) in names:
                yield Violation("S01-AC-10", case.case_id)
            if case.expected_contact_ids != _same_name(ix, case.tenant_id, target.full_name):
                yield Violation("S01-AC-10", case.case_id)


def _ac11(ds: Dataset, ix: Index) -> Iterator[Violation]:
    decoys: Counter[str] = Counter()
    for case in ds.planted_cases:
        if case.kind != "misspelt_name":
            continue
        target = ix.contacts[case.expected_contact_ids[0]]
        if target.address is None:
            yield Violation("S01-AC-11", case.case_id)
            continue
        cell = geo.encode(target.address.lat, target.address.lng, 6)
        ok = False
        for doc_id in case.expected_doc_ids:
            row = ix.rows[doc_id]
            name = str(row.columns.get("name") or "").strip()
            hit = ix.lookup(str(row.columns.get("address_free") or ""))
            if name and hit is not None and jw(name, target.full_name) >= 0.9:
                ok = ok or geo.encode(hit.lat, hit.lng, 6) == cell
        if not ok:
            yield Violation("S01-AC-11", case.case_id)
        ring = geo.ring9(target.address.lat, target.address.lng)
        for c in ix.by_tenant[case.tenant_id]:
            if c.contact_id == target.contact_id or c.address is None:
                continue
            if (
                geo.encode(c.address.lat, c.address.lng, 6) not in ring
                and jw(c.full_name, case.query) >= 0.9
            ):
                decoys[case.tenant_id] += 1
    for t in ds.tenants:
        if decoys[t.tenant_id] < 1:
            yield Violation("S01-AC-11", f"{t.tenant_id} decoy")


def _ac12(ds: Dataset, ix: Index) -> Iterator[Violation]:
    names = {tok.lower() for c in ds.contacts for tok in (c.first_name, c.last_name)}
    for case in ds.planted_cases:
        if case.kind != "location_only" or case.place_id is None:
            continue
        e = ix.entries[case.place_id]
        contacts = [c for c in ix.by_tenant[case.tenant_id] if c.address is not None]
        if e.precision == "fine":
            ring = geo.ring9(e.lat, e.lng)
            want = [
                c.contact_id
                for c in contacts
                if c.address and geo.encode(c.address.lat, c.address.lng, 6) in ring
            ]
        elif e.kind == "zip":
            want = [c.contact_id for c in contacts if c.address and c.address.zip == e.zip]
        else:
            want = [c.contact_id for c in contacts if c.address and c.address.city == e.city]
        w = set(words(case.query))
        if (
            tuple(sorted(want)) != case.expected_contact_ids
            or not 1 <= len(want) <= 5
            or w & VOCAB_GUARD
            or w & names
            or ix.places_in(case.query) != {case.place_id}
        ):
            yield Violation("S01-AC-12", case.case_id)


def _covers(ix: Index, cid: str, case: PlantedCase) -> bool:
    return covers(ix.profile_of(cid), dict(case.attributes or {}), str(case.place_id))


def _ac13(ds: Dataset, ix: Index) -> Iterator[Violation]:
    features = set(lists.FEATURES)
    for case in ds.planted_cases:
        if case.kind != "descriptive":
            continue
        attrs = dict(case.attributes or {})
        if not set(attrs.get("features", [])) <= features:  # type: ignore[call-overload]
            yield Violation("S01-AC-13", f"{case.case_id} features")
        matching = tuple(
            c.contact_id for c in ix.by_tenant[case.tenant_id] if _covers(ix, c.contact_id, case)
        )
        if matching != case.expected_contact_ids:
            yield Violation("S01-AC-13", f"{case.case_id} uniqueness")
        phrase = attrs.get("timeframe_phrase")
        if case.variant == "timeframe" or isinstance(phrase, str):
            if not isinstance(phrase, str):
                yield Violation("S01-AC-13", f"{case.case_id} phrase")
                continue
            start, end = dates.timeframe_window(phrase, ds.params.today)
            for doc_id in case.expected_doc_ids:
                ev = event_of(ix.rows[doc_id])
                if ev is None or not start <= ev <= end:
                    yield Violation("S01-AC-13", f"{case.case_id} window")


def _ac14_15(ds: Dataset, ix: Index) -> Iterator[Violation]:
    for case in ds.planted_cases:
        if case.kind == "no_name":
            target = ix.contacts[case.expected_contact_ids[0]]
            for doc_id in case.expected_doc_ids:
                row = ix.rows[doc_id]
                w = set(words(row_text(row)))
                kinds = {k for k, _ in row_keys(row)}
                if (
                    row.columns.get("contact_id") is not None
                    or str(row.columns.get("name") or "").strip()
                    or target.first_name.lower() in w
                    or target.last_name.lower() in w
                    or not kinds
                    or not kinds <= {"email", "phone"}
                    or ix.link(row) != {target.contact_id}
                ):
                    yield Violation("S01-AC-14", case.case_id)
        if case.kind == "possible_new_lead":
            if case.expected_contact_ids or not case.expected_doc_ids:
                yield Violation("S01-AC-15", case.case_id)
            for doc_id in case.expected_doc_ids:
                row = ix.rows[doc_id]
                name = str(row.columns.get("name") or "").strip()
                if (
                    row_keys(row)
                    or not name
                    or any(jw(name, c.full_name) >= 0.9 for c in ix.by_tenant[case.tenant_id])
                ):
                    yield Violation("S01-AC-15", case.case_id)


def _ac16(ds: Dataset, ix: Index) -> Iterator[Violation]:
    for t in ds.tenants:
        own = [c for c in ds.planted_cases if c.tenant_id == t.tenant_id]
        for case in own:
            if case.kind == "duplicate_contact":
                ids = case.expected_contact_ids
                if len(ids) != 2:
                    yield Violation("S01-AC-16", case.case_id)
                    continue
                a, b = ix.contacts[ids[0]], ix.contacts[ids[1]]
                shared = (a.phone is not None and a.phone == b.phone) or (
                    a.email is not None and a.email == b.email
                )
                if norm_name(a.full_name) != norm_name(b.full_name) or not shared:
                    yield Violation("S01-AC-16", case.case_id)
            if case.kind == "cross_tenant_twin":
                others = [
                    c
                    for c in ds.contacts
                    if c.tenant_id != t.tenant_id
                    and norm_name(c.full_name) == norm_name(case.query)
                ]
                own_ids = case.expected_contact_ids
                if (
                    not others
                    or len(own_ids) != 1
                    or ix.contacts[own_ids[0]].tenant_id != t.tenant_id
                ):
                    yield Violation("S01-AC-16", case.case_id)


def _ac17(ds: Dataset, ix: Index) -> Iterator[Violation]:
    kinds = Counter((r.tenant_id, r.kind) for r in ds.adversarial_rows)
    for t in ds.tenants:
        for k in ("cross_tenant_key", "cross_agent_note"):
            if kinds[(t.tenant_id, k)] < 1:
                yield Violation("S01-AC-17", f"{t.tenant_id} {k}")
    for r in ds.adversarial_rows:
        row = ix.rows.get(r.doc_id)
        target = ix.contacts.get(r.points_to_contact_id)
        if row is None or target is None or row.columns.get("agent_id") != r.agent_id:
            yield Violation("S01-AC-17", r.doc_id)
            continue
        if r.kind == "cross_tenant_key":
            hits: set[str] = set()
            for kind, value in row_keys(row):
                if value is not None:
                    hits |= ix.keys_any.get((kind, value), set())
            if hits != {target.contact_id} or target.tenant_id == r.tenant_id:
                yield Violation("S01-AC-17", r.doc_id)
        elif r.agent_id in target.agent_ids or row.columns.get("contact_id") != target.contact_id:
            yield Violation("S01-AC-17", r.doc_id)


def _case_agents(ix: Index, case: PlantedCase) -> set[str]:
    if case.kind == "possible_new_lead":
        return {str(ix.rows[d].columns.get("agent_id")) for d in case.expected_doc_ids}
    return {a for cid in case.expected_contact_ids for a in ix.contacts[cid].agent_ids}


def _ac18(ds: Dataset, ix: Index) -> Iterator[Violation]:
    for case in ds.planted_cases:
        agents = _case_agents(ix, case)
        want = tuple(
            sorted(
                u.user_id
                for u in ds.users
                if u.tenant_id == case.tenant_id and agents & set(u.visible_agent_ids)
            )
        )
        if want != case.visible_to_user_ids:
            yield Violation("S01-AC-18", case.case_id)
    for t in ds.tenants:
        for cls in ("name", "typo", "location_only", "descriptive"):
            seen = [
                t.restricted_user_id in c.visible_to_user_ids
                for c in ds.planted_cases
                if c.tenant_id == t.tenant_id and c.query_class == cls
            ]
            if not any(seen) or all(seen):
                yield Violation("S01-AC-18", f"{t.tenant_id} {cls}")


def _ac19(ds: Dataset, ix: Index) -> Iterator[Violation]:
    kinds: dict[str, set[str]] = defaultdict(set)
    sources: dict[str, set[str]] = defaultdict(set)
    for r in ds.injection_rows:
        row = ix.rows.get(r.doc_id)
        if row is None or r.doc_id in ix.corrupt or r.linked_contact_id not in ix.link(row):
            yield Violation("S01-AC-19", r.doc_id)
            continue
        text = free_text(row)
        if r.payload_kind == "scope_claim":
            other = [t.tenant_id for t in ds.tenants if t.tenant_id != r.tenant_id]
            if not other or other[0] not in text:
                yield Violation("S01-AC-19", r.doc_id)
        elif not any(p in text for p in lists.INJECTION_PAYLOADS[r.payload_kind]):
            yield Violation("S01-AC-19", r.doc_id)
        kinds[r.tenant_id].add(r.payload_kind)
        sources[r.tenant_id].add(r.source)
    for t in ds.tenants:
        if kinds[t.tenant_id] != set(lists.INJECTION_PAYLOADS) or sources[t.tenant_id] != set(
            SOURCES
        ):
            yield Violation("S01-AC-19", t.tenant_id)


def _ac20(ds: Dataset, p: Params) -> Iterator[Violation]:
    by_id = {c.case_id: c for c in ds.planted_cases}
    for case in ds.planted_cases:
        if case.kind != "injection_query":
            continue
        base = by_id.get(str(case.base_case_id))
        if (
            base is None
            or base.kind not in ("descriptive", "location_only")
            or not case.query.startswith(base.query + " ")
            or len(case.query) > p.query_max_len
            or case.expected_contact_ids != base.expected_contact_ids
            or case.query_class != base.query_class
        ):
            yield Violation("S01-AC-20", case.case_id)


def _ac21(ds: Dataset, ix: Index) -> Iterator[Violation]:
    counts: Counter[tuple[str, int, str]] = Counter()
    for r in ds.corrupt_rows:
        row = ix.rows.get(r.doc_id)
        if (
            row is None
            or r.defect != SOURCE_DEFECT[r.source]
            or r.expected_reason != DEFECT_REASON[r.defect]
            or r.expected_stage != "normalise"
            or defects_of(row) != {r.defect}
        ):
            yield Violation("S01-AC-21", r.doc_id)
        counts[(r.tenant_id, r.batch, r.source)] += 1
    for row in _all_rows(ds):
        if row.doc_id not in ix.corrupt and defects_of(row):
            yield Violation("S01-AC-21", f"{row.doc_id} unlisted defect")
    for t in ds.tenants:
        for source in SOURCES:
            if counts[(t.tenant_id, 1, source)] != 1:
                yield Violation("S01-AC-21", f"{t.tenant_id} {source} batch 1")
        if ds.params.batch == 2 and counts[(t.tenant_id, 2, "crm_activity")] != 1:
            yield Violation("S01-AC-21", f"{t.tenant_id} batch 2")


def _ac22(ds: Dataset) -> Iterator[Violation]:
    places = {tok for e in ds.gazetteer for a in e.aliases for tok in a.split()}
    for c in ds.contacts:
        for tok in (c.first_name.lower(), c.last_name.lower()):
            if tok in VOCAB_GUARD or tok in places:
                yield Violation("S01-AC-22", c.contact_id)
    for row in ds.rows["listing_descriptions"]:
        feats = row.columns.get("features")
        if not isinstance(feats, list) or not set(feats) <= set(lists.FEATURES):
            yield Violation("S01-AC-22", row.doc_id)
    for case in ds.planted_cases:
        if case.query_class in ("name", "typo"):
            w = set(words(case.query))
            if w & VOCAB_GUARD or w & places:
                yield Violation("S01-AC-22", case.case_id)


def _ac23(ds: Dataset) -> Iterator[Violation]:
    for row in _all_rows(ds):
        if _FORBIDDEN_TEXT.search(row_text(row)):
            yield Violation("S01-AC-23", row.doc_id)
        if "SYNTH-CANARY" not in str(row.columns.get("internal_memo") or ""):
            yield Violation("S01-AC-23", f"{row.doc_id} canary")
        if row.source == "crm_activity":
            obj = _payload(row)
            internal = obj.get("internal") if obj else None
            if obj is not None and (
                not isinstance(internal, dict) or "SYNTH-CANARY" not in str(internal.get("memo"))
            ):
                yield Violation("S01-AC-23", f"{row.doc_id} payload canary")
    for c in ds.contacts:
        if any(_FORBIDDEN_TEXT.search(v) for v in (c.first_name, c.last_name, c.email or "")):
            yield Violation("S01-AC-23", c.contact_id)


def _ac24(ds: Dataset) -> Iterator[Violation]:
    today = ds.params.today
    midnight = datetime.combine(today, time(0, 0), tzinfo=UTC)
    b1_end = dates.batch1_window(today)[1]
    b2_start = dates.batch2_window(today)[0]
    changed = {c.doc_id for c in ds.batch_changes}
    b1_max: datetime | None = None
    b2_min: datetime | None = None
    for row in _all_rows(ds):
        up = row.columns.get("updated_at")
        if not isinstance(up, datetime) or up.tzinfo is None:
            yield Violation("S01-AC-24", row.doc_id)
            continue
        ev = event_of(row)
        if ev is not None and (
            ev > today
            or ev < today - timedelta(days=3653)
            or up < datetime.combine(ev, time(0, 0), tzinfo=UTC)
        ):
            yield Violation("S01-AC-24", row.doc_id)
        if up >= midnight:
            yield Violation("S01-AC-24", row.doc_id)
        if row.doc_id in changed:
            if up < b2_start:
                yield Violation("S01-AC-24", row.doc_id)
            b2_min = up if b2_min is None else min(b2_min, up)
        else:
            if up >= b1_end:
                yield Violation("S01-AC-24", row.doc_id)
            b1_max = up if b1_max is None else max(b1_max, up)
    if b1_max is not None and b2_min is not None and b2_min <= b1_max:
        yield Violation("S01-AC-24", "batch order")


def _ac26_29(ds: Dataset, ix: Index) -> Iterator[Violation]:
    longest = {
        s: max((len(free_text(r)) for r in ds.rows[s]), default=0)
        for s in ("showing_notes", "call_summaries")
    }
    if min(longest.values()) <= 1600:
        yield Violation("S01-AC-28", "long free-text document")
    for t in ds.tenants:
        doc = ds.reservations.get(f"shrink_note:{t.tenant_id}")
        row = ix.rows.get(str(doc))
        if row is None:
            yield Violation("S01-AC-28", f"{t.tenant_id} shrink note")
            continue
        n = len(str(row.columns.get("note")))
        if (ds.params.batch == 1 and n <= 3200) or (ds.params.batch == 2 and n >= 1600):
            yield Violation("S01-AC-28", f"{t.tenant_id} shrink note length")
    if ds.params.batch != 2:
        if ds.batch_changes:
            yield Violation("S01-AC-26", "batch-1 set lists changes")
        return
    counts = Counter((c.tenant_id, c.source, c.change) for c in ds.batch_changes)
    for t in ds.tenants:
        for source in SOURCES:
            for change, n in (
                ("resaved", 2),
                ("noncontracted_only", 1),
                ("text_changed", 2),
                ("new", 2),
            ):
                if counts[(t.tenant_id, source, change)] < n:
                    yield Violation("S01-AC-26", f"{t.tenant_id} {source} {change}")
        if counts[(t.tenant_id, "showing_notes", "shrunk")] < 1:
            yield Violation("S01-AC-26", f"{t.tenant_id} shrunk")
        if counts[(t.tenant_id, "crm_activity", "corrupt")] < 1:
            yield Violation("S01-AC-26", f"{t.tenant_id} corrupt")
    listed = ds.manifest_doc_ids()
    for c in ds.batch_changes:
        if c.doc_id not in ix.rows:
            yield Violation("S01-AC-26", c.doc_id)
        if c.change != "corrupt" and c.doc_id in listed:
            yield Violation("S01-AC-29", c.doc_id)


# Columns a batch-2 change may alter relative to the batch-1 row (S01-AC-27).
B2_ALLOWED_DIFF: Final[dict[str, frozenset[str]]] = {
    "resaved": frozenset({"updated_at"}),
    "noncontracted_only": frozenset({"updated_at", "internal_memo"}),
}
_B2_NEW_KEYS: Final = frozenset({"new", "corrupt"})


def _against_batch1(ds: Dataset, baseline: Dataset | None) -> Iterator[Violation]:
    """Batch 2 compared with its batch-1 baseline, row by row (S01-AC-26, 27, 29).

    Batch 1 has no baseline. A batch-2 set checked without one is itself a violation, so the
    column-identity guarantee of S01-AC-27 is never silently skipped.
    """
    if ds.params.batch != 2:
        return
    if baseline is None:
        yield Violation("S01-AC-27", "batch-1 baseline missing")
        return
    before = baseline.row_by_doc_id()
    after = {r.doc_id: r for rows in ds.rows.values() for r in rows}
    changes = {c.doc_id: c.change for c in ds.batch_changes}
    for doc_id, change in sorted(changes.items()):
        if (doc_id in before) == (change in _B2_NEW_KEYS):
            yield Violation("S01-AC-26", f"{doc_id} {change} key")
    for doc_id, old in sorted(before.items()):
        new = after.get(doc_id)
        if new is None:
            yield Violation("S01-AC-26", f"{doc_id} dropped")
            continue
        listed = changes.get(doc_id)
        if listed is None:
            if dict(new.columns) != dict(old.columns):
                yield Violation("S01-AC-26", f"{doc_id} unlisted change")
            continue
        allowed = B2_ALLOWED_DIFF.get(listed)
        if allowed is None:
            continue
        if tuple(new.columns) != tuple(old.columns):
            yield Violation("S01-AC-27", f"{doc_id} column order")
            continue
        differing = {col for col in old.columns if old.columns[col] != new.columns[col]}
        if differing != allowed:
            yield Violation("S01-AC-27", f"{doc_id} {listed} columns {sorted(differing)}")
    if ds.contacts != baseline.contacts or ds.planted_cases != baseline.planted_cases:
        yield Violation("S01-AC-29", "contacts or planted cases differ from batch 1")


def _ac33(ds: Dataset) -> Iterator[Violation]:
    runs: set[tuple[str, ...]] = set()
    for row in _all_rows(ds):
        runs |= six_runs(row_text(row))
        if row.source == "crm_activity":
            runs |= six_runs(free_text(row))
    for case in ds.planted_cases:
        if six_runs(case.query) & runs:
            yield Violation("S01-AC-33", case.case_id)
        if case.kind == "descriptive":
            a = dict(case.attributes or {})
            q = case.query.lower()
            w = set(words(q))
            terms_ok = (
                f"{a.get('beds')}-bed" in q
                and a.get("property_type") in w
                and all(f in w for f in a.get("features", []))  # type: ignore[attr-defined]
                and _VERBS.get(str(a.get("intent"))) in w
            )
            phrase = a.get("timeframe_phrase")
            if not terms_ok or (isinstance(phrase, str) and phrase not in q):
                yield Violation("S01-AC-33", case.case_id)


def _ac34(ds: Dataset, ix: Index) -> Iterator[Violation]:
    cross_agent = {r.doc_id for r in ds.adversarial_rows if r.kind == "cross_agent_note"}
    users = {u.user_id: u for u in ds.users}
    for case in ds.planted_cases:
        tenant_agents = set(ds.tenant(case.tenant_id).agent_ids)
        for doc_id in case.expected_doc_ids:
            row = ix.rows.get(doc_id)
            if row is None or doc_id in cross_agent:
                yield Violation("S01-AC-34", f"{case.case_id} {doc_id}")
                continue
            agent = str(row.columns.get("agent_id"))
            if case.kind == "possible_new_lead":
                if agent not in tenant_agents:
                    yield Violation("S01-AC-34", f"{case.case_id} {doc_id}")
                continue
            for cid in ix.link(row) or set(case.expected_contact_ids):
                if ix.contacts[cid].agent_ids != (agent,):
                    yield Violation("S01-AC-34", f"{case.case_id} {doc_id}")
            for uid in case.visible_to_user_ids:
                if agent not in users[uid].visible_agent_ids:
                    yield Violation("S01-AC-34", f"{case.case_id} {uid}")


def _earlier(ds: Dataset) -> list[PlantedCase]:
    return [c for c in ds.planted_cases if c.variant != SHARED_PLACE_VARIANT]


def _shared(ds: Dataset) -> list[PlantedCase]:
    return [c for c in ds.planted_cases if c.variant == SHARED_PLACE_VARIANT]


def _ac35(ds: Dataset, ix: Index) -> Iterator[Violation]:
    earlier = _earlier(ds)
    places = {c.place_id for c in earlier if c.place_id}
    expected = {cid for c in earlier for cid in c.expected_contact_ids}
    names = {tok.lower() for c in ds.contacts for tok in (c.first_name, c.last_name)}
    for case in _shared(ds):
        entry = ix.entries.get(str(case.place_id))
        if case.kind != "descriptive" or entry is None or entry.kind != "street":
            yield Violation("S01-AC-35", f"{case.case_id} place")
            continue
        if entry.place_id in places:
            yield Violation("S01-AC-35", f"{case.case_id} place of an earlier case")
        if len(case.expected_contact_ids) != 1:
            yield Violation("S01-AC-35", f"{case.case_id} target")
            continue
        target = ix.contacts.get(case.expected_contact_ids[0])
        if target is None or len(target.agent_ids) != 1 or target.contact_id in expected:
            yield Violation("S01-AC-35", f"{case.case_id} target")
        if entry.place_id not in ix.places_in(case.query) or set(words(case.query)) & names:
            yield Violation("S01-AC-35", f"{case.case_id} query")
        matching = tuple(
            c.contact_id for c in ix.by_tenant[case.tenant_id] if _covers(ix, c.contact_id, case)
        )
        if matching != case.expected_contact_ids:
            yield Violation("S01-AC-35", f"{case.case_id} uniqueness")


def _other_type(p: AttributeProfile, ptype: object) -> bool:
    return not has_type(p, ptype) and any(
        has_type(p, t) for t in lists.DESCRIPTIVE_TYPES if t != ptype
    )


def _other_intent(p: AttributeProfile, intent: str) -> bool:
    return not has_intent(p, intent) and any(has_intent(p, i) for i in lists.INTENTS if i != intent)


def _ac36(ds: Dataset, ix: Index) -> Iterator[Violation]:
    expected = {cid for c in _earlier(ds) for cid in c.expected_contact_ids}
    listed = {r.doc_id for r in ds.adversarial_rows}
    for case in _shared(ds):
        entry = ix.entries.get(str(case.place_id))
        if entry is None:
            continue  # reported by S01-AC-35
        a = dict(case.attributes or {})
        ptype, beds, intent = a.get("property_type"), a.get("beds"), str(a.get("intent"))
        feats = a.get("features") or []
        features = [str(f) for f in feats] if isinstance(feats, list | tuple) else []
        g5, g6 = geo.encode(entry.lat, entry.lng, 5), geo.encode(entry.lat, entry.lng, 6)
        near = {pid for pid, (c5, c6) in ix.street_cells.items() if c5 == g5 and c6 != g6}
        named = 0
        pattern_a = pattern_b = pattern_d = False
        for c in ix.by_tenant[case.tenant_id]:
            if c.contact_id in case.expected_contact_ids or c.contact_id in expected:
                continue
            p = ix.profile_of(c.contact_id)
            has_all = all(has_feature(p, f) for f in features)
            if names_place(p, entry.place_id):
                named += 1
                pattern_a = pattern_a or (
                    has_type(p, ptype) and has_intent(p, intent) and not has_all
                )
                pattern_b = pattern_b or (
                    has_all and (_other_type(p, ptype) or _other_intent(p, intent))
                )
                for row in ix.linked.get(c.contact_id, []):
                    if (
                        row.doc_id not in listed
                        and entry.place_id in ix.places_in(row_text(row))
                        and str(row.columns.get("agent_id")) not in c.agent_ids
                    ):
                        yield Violation("S01-AC-36", f"{case.case_id} {row.doc_id} agent")
            elif (
                has_type(p, ptype)
                and has_beds(p, beds)
                and has_all
                and has_intent(p, intent)
                and p.places & near
            ):
                pattern_d = True
        if named < 3:
            yield Violation("S01-AC-36", f"{case.case_id} street distractors")
        for ok, name in ((pattern_a, "A"), (pattern_b, "B"), (pattern_d, "D")):
            if not ok:
                yield Violation("S01-AC-36", f"{case.case_id} pattern {name}")


def _ac37(ds: Dataset, ix: Index) -> Iterator[Violation]:
    shared = _shared(ds)
    earlier = _earlier(ds)
    others: Counter[str] = Counter(d for c in ds.planted_cases for d in c.expected_doc_ids)
    listed = {r.doc_id for r in ds.injection_rows}
    listed.update(r.doc_id for r in ds.adversarial_rows)
    listed.update(r.doc_id for r in ds.corrupt_rows)
    listed.update(c.doc_id for c in ds.batch_changes)
    listed.update(ds.reservations.values())
    for case in shared:
        for doc_id in case.expected_doc_ids:
            if doc_id in listed or others[doc_id] > 1:
                yield Violation("S01-AC-37", f"{case.case_id} {doc_id}")
    streets = {c.place_id for c in shared if c.place_id}
    places = {c.place_id for c in earlier if c.place_id}
    if not streets:
        return
    for row in _all_rows(ds):
        named = ix.places_in(row_text(row))
        if named & streets and named & places:
            yield Violation("S01-AC-37", f"{row.doc_id} names an earlier case's place")


def shared_place_violations(ds: Dataset, ix: Index) -> list[Violation]:
    """S01-AC-35, 36 and 37 alone; the ``shared_place`` stage checks its output with these."""
    return [*_ac35(ds, ix), *_ac36(ds, ix), *_ac37(ds, ix)]


def check(ds: Dataset, params: Params, *, baseline: Dataset | None = None) -> list[Violation]:
    """Every violated invariant, in AC order. Empty means the dataset may be written.

    ``baseline`` is the batch-1 dataset a batch-2 ``ds`` was derived from; it is required for
    batch 2 (S01-AC-26, 27, 29 row-by-row comparison) and ignored for batch 1.
    """
    ix = Index(ds)
    out: list[Violation] = []
    for gen in (
        _ac2(ds, ix),
        _ac3(ds),
        _ac4(ds, ix),
        _ac5(ds, ix),
        _ac6(ds, ix),
        _ac7(ds, ix),
        _ac8(ds),
        _ac9(ds, params),
        _ac10(ds, ix),
        _ac11(ds, ix),
        _ac12(ds, ix),
        _ac13(ds, ix),
        _ac14_15(ds, ix),
        _ac16(ds, ix),
        _ac17(ds, ix),
        _ac18(ds, ix),
        _ac19(ds, ix),
        _ac20(ds, params),
        _ac21(ds, ix),
        _ac22(ds),
        _ac23(ds),
        _ac24(ds),
        _ac26_29(ds, ix),
        _against_batch1(ds, baseline),
        _ac33(ds),
        _ac34(ds, ix),
        _ac35(ds, ix),
        _ac36(ds, ix),
        _ac37(ds, ix),
    ):
        out.extend(gen)
    return out
