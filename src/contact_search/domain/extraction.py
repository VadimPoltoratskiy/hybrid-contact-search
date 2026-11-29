"""Extraction output validation, the leftover rule and signal merging (SEC-P3, D7, ADR-004).

The chat model's ``extract_signals`` output is untrusted. It enters only through
``validate_signals``, which checks it field by field against the closed
``extract_contact_signals`` schema and the SPEC-02 Contracts 4 limits. Each removed field or
item gives one ``Drop`` carrying the field name and a reason code, never the value. No output
field can set a tenant, agent, contact, link, model or coordinate value: those keys are not in
the schema and are dropped as unknown fields.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from contact_search.domain.contracts import (
    ADDRESSES_MAX,
    BEDS_MAX,
    BEDS_MIN,
    LOCATION_TEXT_MAX_LEN,
    NAME_FRAGMENT_MAX_LEN,
    PERSON_NAMES_MAX,
    DropReason,
    Intent,
    PropertyType,
)
from contact_search.domain.models import ContactKeys, StructuredFields
from contact_search.domain.normalize import normalize_name, normalize_place
from contact_search.domain.rules import RuleSignals
from contact_search.domain.vocab import canonical_feature

PROPERTY_TYPE_VALUES: Final[Mapping[str, PropertyType]] = MappingProxyType(
    {
        "house": "house",
        "condo": "condo",
        "townhouse": "townhouse",
        "land": "land",
        "multi_family": "multi_family",
    }
)
INTENT_VALUES: Final[Mapping[str, Intent]] = MappingProxyType(
    {"buyer": "buyer", "seller": "seller", "renter": "renter", "investor": "investor"}
)

_TOP_LEVEL: Final = frozenset({"person_names", "addresses", "property", "intent", "timeframe"})
_PROPERTY_KEYS: Final = frozenset({"type", "beds", "features"})
_ABSENT: Final = "unknown"
# Unknown keys are logged by name only when the name is one of these fixed strings; any other
# key is model-chosen text and is masked, so no model output reaches a log line (S02-AC-32).
KNOWN_FOREIGN_FIELDS: Final = frozenset(
    {
        "tenant_id",
        "tenant_ids",
        "agent_id",
        "agent_ids",
        "contact_id",
        "contact_ids",
        "links",
        "link_confidence",
        "embedding",
        "embedding_model",
        "lat",
        "lng",
        "latitude",
        "longitude",
        "coordinates",
        "location",
        "geohash5",
        "geohash6",
        "zip",
        "city",
        "neighbourhood",
        "source",
        "doc_id",
        "chunk_id",
        "text",
        "type",
        "beds",
        "baths",
        "price",
        "features",
        "property_type",
    }
)
UNKNOWN_KEY: Final = "<unknown_key>"
_WS_RE: Final = re.compile(r"\s+")


class MalformedOutput(Exception):
    """The extraction output is not a JSON object."""


@dataclass(frozen=True)
class Drop:
    """One removed field or item. Never carries the removed value (S02-AC-32)."""

    doc_id: str
    field: str
    reason: DropReason


@dataclass(frozen=True)
class ValidatedSignals:
    person_names: tuple[str, ...] = ()
    addresses: tuple[str, ...] = ()
    property_type: PropertyType | None = None
    beds: int | None = None
    features: tuple[str, ...] = ()
    intent: Intent | None = None


@dataclass(frozen=True)
class DocumentSignals:
    """Merged document-level signals, copied onto every chunk (S02-AC-19)."""

    person_names: tuple[str, ...] = ()
    addresses: tuple[str, ...] = ()
    property_type: PropertyType | None = None
    beds: int | None = None
    features: tuple[str, ...] = ()
    intent: Intent | None = None


def _field_name(key: object, prefix: str = "") -> str:
    """The key as a log-safe field name: a known foreign field by name, anything else masked."""
    if isinstance(key, str) and key in KNOWN_FOREIGN_FIELDS:
        return prefix + key
    return prefix + UNKNOWN_KEY


def _clean(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def _is_name(text: str) -> bool:
    return any(ch.isalpha() for ch in text) and all(ch.isalpha() or ch in " '-" for ch in text)


def _validate_names(value: object, doc_id: str, drops: list[Drop]) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        drops.append(Drop(doc_id, "person_names", "wrong_type"))
        return ()
    kept: list[str] = []
    for item in value:
        if not isinstance(item, str):
            drops.append(Drop(doc_id, "person_names", "wrong_type"))
            continue
        name = _clean(item)
        if len(name) > NAME_FRAGMENT_MAX_LEN:
            drops.append(Drop(doc_id, "person_names", "too_long"))
        elif not _is_name(name):
            drops.append(Drop(doc_id, "person_names", "not_allowed"))
        elif len(kept) >= PERSON_NAMES_MAX:
            drops.append(Drop(doc_id, "person_names", "too_many_items"))
        else:
            kept.append(name)
    return tuple(kept)


def _validate_addresses(value: object, doc_id: str, drops: list[Drop]) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        drops.append(Drop(doc_id, "addresses", "wrong_type"))
        return ()
    kept: list[str] = []
    for item in value:
        if not isinstance(item, str):
            drops.append(Drop(doc_id, "addresses", "wrong_type"))
            continue
        address = _clean(item)
        if not address:
            drops.append(Drop(doc_id, "addresses", "not_allowed"))
        elif len(address) > LOCATION_TEXT_MAX_LEN:
            drops.append(Drop(doc_id, "addresses", "too_long"))
        elif len(kept) >= ADDRESSES_MAX:
            drops.append(Drop(doc_id, "addresses", "too_many_items"))
        else:
            kept.append(address)
    return tuple(kept)


def _validate_enum[T](
    value: object, allowed: Mapping[str, T], field: str, doc_id: str, drops: list[Drop]
) -> T | None:
    if value is None or value == _ABSENT:
        return None
    if not isinstance(value, str):
        drops.append(Drop(doc_id, field, "wrong_type"))
        return None
    if value not in allowed:
        drops.append(Drop(doc_id, field, "not_allowed"))
        return None
    return allowed[value]


def _validate_beds(value: object, doc_id: str, drops: list[Drop]) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        drops.append(Drop(doc_id, "property.beds", "wrong_type"))
        return None
    if not BEDS_MIN <= value <= BEDS_MAX:
        drops.append(Drop(doc_id, "property.beds", "out_of_range"))
        return None
    return value


def _validate_features(value: object, doc_id: str, drops: list[Drop]) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        drops.append(Drop(doc_id, "property.features", "wrong_type"))
        return ()
    kept: list[str] = []
    for item in value:
        if not isinstance(item, str):
            drops.append(Drop(doc_id, "property.features", "wrong_type"))
            continue
        feature = canonical_feature(item[:100])
        if feature is None:
            drops.append(Drop(doc_id, "property.features", "not_allowed"))
        elif feature not in kept:
            kept.append(feature)
    return tuple(sorted(kept))


def validate_signals(raw: object, *, doc_id: str) -> tuple[ValidatedSignals, list[Drop]]:
    """Validate one ``extract_signals`` output field by field (S02-AC-16, S02-AC-18).

    Raises ``MalformedOutput`` when ``raw`` is not a dict. ``timeframe`` is accepted and
    discarded (S02-Q10).
    """
    if not isinstance(raw, dict):
        raise MalformedOutput("extraction output is not an object")
    drops: list[Drop] = []
    for key in sorted(raw, key=str):
        if key not in _TOP_LEVEL:
            drops.append(Drop(doc_id, _field_name(key), "unknown_field"))

    names = _validate_names(raw.get("person_names"), doc_id, drops)
    addresses = _validate_addresses(raw.get("addresses"), doc_id, drops)
    intent = _validate_enum(raw.get("intent"), INTENT_VALUES, "intent", doc_id, drops)

    property_type: PropertyType | None = None
    beds: int | None = None
    features: tuple[str, ...] = ()
    prop = raw.get("property")
    if isinstance(prop, dict):
        for key in sorted(prop, key=str):
            if key not in _PROPERTY_KEYS:
                drops.append(Drop(doc_id, _field_name(key, "property."), "unknown_field"))
        property_type = _validate_enum(
            prop.get("type"), PROPERTY_TYPE_VALUES, "property.type", doc_id, drops
        )
        beds = _validate_beds(prop.get("beds"), doc_id, drops)
        features = _validate_features(prop.get("features"), doc_id, drops)
    elif prop is not None:
        drops.append(Drop(doc_id, "property", "wrong_type"))

    signals = ValidatedSignals(
        person_names=names,
        addresses=addresses,
        property_type=property_type,
        beds=beds,
        features=features,
        intent=intent,
    )
    return signals, drops


def needs_model(
    *,
    has_free_text: bool,
    contact_keys: ContactKeys,
    structured_names: Sequence[str],
    structured_addresses: Sequence[str],
    zips: Sequence[str],
    has_place_mention: bool,
) -> bool:
    """The leftover rule (decisions S02-Q2, S02-Q16; S02-AC-14, S02-AC-15, S02-AC-39).

    ``has_place_mention`` is true when the rules step's gazetteer scan found a place mention;
    it resolves location like a structured address or a zip. It is a required keyword so that
    no call site can forget it.
    """
    has_key = bool(contact_keys.contact_id or contact_keys.emails or contact_keys.phones)
    identity_unresolved = not has_key and not structured_names
    location_unresolved = not structured_addresses and not zips and not has_place_mention
    return has_free_text and (identity_unresolved or location_unresolved)


def _ordered_union(values: Sequence[str], normalise: Callable[[str], str]) -> tuple[str, ...]:
    """First occurrence wins; values are de-duplicated by their normalised form."""
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        norm = normalise(value)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(value)
    return tuple(out)


def merge_signals(
    rules: RuleSignals, structured: StructuredFields, model: ValidatedSignals | None
) -> DocumentSignals:
    """Structured, then rules, then model; the model fills only empty fields (S02-Q2)."""
    model = model or ValidatedSignals()
    structured_type = (
        PROPERTY_TYPE_VALUES.get(structured.property_type) if structured.property_type else None
    )
    property_type = structured_type or rules.property_type or model.property_type

    rule_beds = rules.beds[0] if rules.beds else None
    beds = structured.beds if structured.beds is not None else rule_beds
    if beds is None:
        beds = model.beds

    intent = rules.intent or model.intent

    union = sorted({*structured.features, *rules.features})
    features = tuple(union) if union else tuple(sorted(set(model.features)))

    names = _ordered_union([*structured.person_names, *model.person_names], normalize_name)
    addresses = _ordered_union([*structured.addresses, *model.addresses], normalize_place)
    return DocumentSignals(
        person_names=names,
        addresses=addresses,
        property_type=property_type,
        beds=beds,
        features=features,
        intent=intent,
    )
