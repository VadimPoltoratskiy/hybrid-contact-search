"""Per-format normalisation to the canonical document (DESIGN A3, SPEC-02 Contracts 1-2).

``normalise(source, row)`` returns a ``NormalisedRow`` or a ``Rejected`` reason code. Checks run
in a fixed order and the first failing check gives the code (S02-AC-9, S02-AC-10). A rejection
carries a code only, never row text (S02-AC-32). The ``crm_activity`` payload is parsed as data
and only the allow-listed paths are kept; payload keys never become field names.
"""

import json
import logging
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Final

from contact_search.domain.contracts import BEDS_MAX, BEDS_MIN, DeadLetterReason, SourceName
from contact_search.domain.extraction import PROPERTY_TYPE_VALUES
from contact_search.domain.models import (
    CanonicalDocument,
    ContactKeys,
    DocAttrs,
    StructuredFields,
)
from contact_search.domain.normalize import normalize_email, normalize_phone
from contact_search.domain.vocab import canonical_feature
from contact_search.ingestion.extract import KEY_COLUMN

logger = logging.getLogger(__name__)

PAYLOAD_ALLOW_LIST: Final = ("note", "channel", "listing_id", "address")

_SPACES_RE: Final = re.compile(r"[ \t]+")
_BLANK_LINES_RE: Final = re.compile(r"\n{3,}")
_ISO_DATE_RE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_EMAIL_SEPARATOR: Final = ", "


@dataclass(frozen=True)
class NormalisedRow:
    doc: CanonicalDocument
    has_free_text: bool  # not part of the hashed document


@dataclass(frozen=True)
class Rejected:
    reason: DeadLetterReason
    doc_id: str | None


class _Reject(Exception):  # internal control flow, never escapes this module
    def __init__(self, reason: DeadLetterReason) -> None:
        self.reason: DeadLetterReason = reason
        super().__init__(reason)


def normalise_text(value: str) -> str:
    """NFC; control characters other than newline removed; spaces and tabs collapsed; lines
    trimmed; paragraph breaks kept."""
    text = unicodedata.normalize("NFC", value).replace("\r\n", "\n").replace("\t", " ")
    text = "".join(ch for ch in text if ch == "\n" or unicodedata.category(ch) != "Cc")
    lines = [_SPACES_RE.sub(" ", line).strip() for line in text.split("\n")]
    return _BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()


def _str(value: object) -> str | None:
    """Trimmed string, ``None`` for null or empty. Integers (row keys) become their digits."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value.strip() or None
    return None


def _text(value: object) -> str:
    return normalise_text(value) if isinstance(value, str) else ""


def _event_date(value: object) -> date:
    if isinstance(value, datetime):
        aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return aware.astimezone(UTC).date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and _ISO_DATE_RE.match(value.strip()):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise _Reject("invalid_event_date") from None
    raise _Reject("invalid_event_date")


def _updated_at(value: object) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError("updated_at must be a datetime")
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _emails(values: list[object]) -> tuple[str, ...]:
    out = {e for v in values if isinstance(v, str) and (e := normalize_email(v))}
    return tuple(sorted(out))


def _phones(values: list[object]) -> tuple[str, ...]:
    out = {p for v in values if isinstance(v, str) and (p := normalize_phone(v))}
    return tuple(sorted(out))


def _join(parts: list[str], separator: str) -> str:
    return separator.join(p for p in parts if p)


@dataclass
class _Parts:
    text: str
    has_free_text: bool
    event_date: date
    attrs_listing_id: str | None = None
    attrs_event_type: str | None = None
    keys: ContactKeys = field(default_factory=ContactKeys)
    structured: StructuredFields = field(default_factory=StructuredFields)


def _showing_note(row: Mapping[str, Any]) -> _Parts:
    event = _event_date(row.get("event_date"))
    text = _text(row.get("note"))
    return _Parts(
        text=text,
        has_free_text=bool(text),
        event_date=event,
        attrs_listing_id=_str(row.get("listing_id")),
        keys=ContactKeys(contact_id=_str(row.get("contact_id"))),
    )


def _call_summary(row: Mapping[str, Any]) -> _Parts:
    event = _event_date(row.get("event_date"))
    text = _text(row.get("summary"))
    return _Parts(
        text=text,
        has_free_text=bool(text),
        event_date=event,
        keys=ContactKeys(phones=_phones([row.get("phone")])),
    )


def _email(row: Mapping[str, Any]) -> _Parts:
    event = _event_date(row.get("event_date"))
    subject, body = row.get("subject"), row.get("body_snippet")
    composed = (subject if isinstance(subject, str) else "") + "\n\n"
    composed += body if isinstance(body, str) else ""
    text = normalise_text(composed)
    to = row.get("to")
    addresses: list[object] = [row.get("from")]
    if isinstance(to, str):
        addresses.extend(to.split(_EMAIL_SEPARATOR))
    return _Parts(
        text=text,
        has_free_text=bool(_text(subject) or _text(body)),
        event_date=event,
        keys=ContactKeys(emails=_emails(addresses)),
    )


def _signin(row: Mapping[str, Any]) -> _Parts:
    raw_date = _str(row.get("signin_date"))
    if raw_date is None:
        raise _Reject("invalid_event_date")
    if not _ISO_DATE_RE.match(raw_date):
        raise _Reject("invalid_csv_value")
    try:
        event = date.fromisoformat(raw_date)
    except ValueError:
        raise _Reject("invalid_csv_value") from None
    name = _text(_str(row.get("name")))
    comment = _text(_str(row.get("comment")))
    address = _text(_str(row.get("address_free")))
    return _Parts(
        text=_join([name, comment, address], "\n"),
        has_free_text=bool(comment),
        event_date=event,
        attrs_listing_id=_str(row.get("listing_id")),
        keys=ContactKeys(
            emails=_emails([_str(row.get("email"))]), phones=_phones([_str(row.get("phone"))])
        ),
        structured=StructuredFields(
            person_names=(name,) if name else (), addresses=(address,) if address else ()
        ),
    )


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise _Reject("invalid_structured_value")
    return value


def _listing(row: Mapping[str, Any], doc_id: str) -> _Parts:
    event = _event_date(row.get("event_date"))
    beds = row.get("beds")
    if isinstance(beds, bool) or not isinstance(beds, int) or not BEDS_MIN <= beds <= BEDS_MAX:
        raise _Reject("invalid_structured_value")
    baths = _optional_int(row.get("baths"))
    price = _optional_int(row.get("price"))
    raw_features = row.get("features")
    if raw_features is None:
        raw_features = []
    if not isinstance(raw_features, list) or not all(isinstance(f, str) for f in raw_features):
        raise _Reject("invalid_structured_value")
    raw_type = _str(row.get("property_type"))
    property_type = raw_type if raw_type in PROPERTY_TYPE_VALUES else None
    if raw_type is not None and property_type is None:
        logger.info("structured drop doc_id=%s field=property_type reason=not_allowed", doc_id)
    features = sorted({f for item in raw_features if (f := canonical_feature(item))})
    line = (
        f"{raw_type or 'unknown'}, {beds} beds, {baths if baths is not None else 'unknown'} baths,"
        f" features: {', '.join(normalise_text(f) for f in raw_features)},"
        f" price {price if price is not None else 'unknown'}"
    )
    description = _text(row.get("description"))
    street = _text(_str(row.get("street_address")))
    return _Parts(
        text=normalise_text(line + "\n\n" + description),
        has_free_text=bool(description),
        event_date=event,
        attrs_listing_id=_str(row.get("listing_id")),
        keys=ContactKeys(contact_id=_str(row.get("seller_contact_id"))),
        structured=StructuredFields(
            addresses=(street,) if street else (),
            zip=_str(row.get("zip")),
            city=_str(row.get("city")),
            property_type=property_type,
            beds=beds,
            baths=baths,
            price=price,
            features=tuple(features),
        ),
    )


def _scalar(value: object) -> str | None:
    if isinstance(value, str):
        return normalise_text(value) or None
    if isinstance(value, bool | int | float):
        return json.dumps(value)
    return None


def _crm_event(row: Mapping[str, Any]) -> _Parts:
    event = _event_date(row.get("event_date"))
    raw = row.get("payload")
    if not isinstance(raw, str):
        raise _Reject("malformed_payload")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        raise _Reject("malformed_payload") from None
    if not isinstance(payload, dict):
        raise _Reject("malformed_payload")
    kept: dict[str, str] = {}
    for path in PAYLOAD_ALLOW_LIST:
        rendered = _scalar(payload.get(path))
        if rendered is not None:
            kept[path] = rendered
    event_type = _text(_str(row.get("event_type")))
    lines = [event_type, *(f"{path}: {value}" for path, value in kept.items())]
    address = kept.get("address") if isinstance(payload.get("address"), str) else None
    note = payload.get("note")
    listing = payload.get("listing_id")
    return _Parts(
        text=_join(lines, "\n"),
        has_free_text=isinstance(note, str) and bool(normalise_text(note)),
        event_date=event,
        attrs_listing_id=_str(listing) if isinstance(listing, str) else None,
        attrs_event_type=event_type or None,
        keys=ContactKeys(contact_id=_str(row.get("contact_id"))),
        structured=StructuredFields(addresses=(address,) if address else ()),
    )


def normalise(source: SourceName, row: Mapping[str, Any]) -> NormalisedRow | Rejected:
    """Map one contracted row to its canonical document, or reject it with a reason code.

    Check order: missing_id, missing_tenant_id, missing_agent_id, invalid_event_date,
    malformed_payload, invalid_csv_value, invalid_structured_value, empty_text.
    """
    key = _str(row.get(KEY_COLUMN[source]))
    if key is None:
        return Rejected("missing_id", None)
    doc_id = f"{source}:{key}"
    tenant_id = _str(row.get("tenant_id"))
    if tenant_id is None:
        return Rejected("missing_tenant_id", doc_id)
    agent_id = _str(row.get("agent_id"))
    if agent_id is None:
        return Rejected("missing_agent_id", doc_id)
    try:
        if source == "showing_notes":
            parts = _showing_note(row)
        elif source == "call_summaries":
            parts = _call_summary(row)
        elif source == "email_log":
            parts = _email(row)
        elif source == "open_house_signins":
            parts = _signin(row)
        elif source == "listing_descriptions":
            parts = _listing(row, doc_id)
        else:
            parts = _crm_event(row)
    except _Reject as rejected:
        return Rejected(rejected.reason, doc_id)
    if not parts.text:
        return Rejected("empty_text", doc_id)
    doc = CanonicalDocument(
        doc_id=doc_id,
        tenant_id=tenant_id,
        source=source,
        text=parts.text,
        attrs=DocAttrs(
            agent_id=agent_id,
            listing_id=parts.attrs_listing_id,
            event_type=parts.attrs_event_type,
        ),
        contact_keys=parts.keys,
        structured=parts.structured,
        event_date=parts.event_date,
        updated_at=_updated_at(row.get("updated_at")),
    )
    return NormalisedRow(doc=doc, has_free_text=parts.has_free_text)
