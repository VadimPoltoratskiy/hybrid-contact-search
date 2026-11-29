"""One Arrow schema per source table (Contracts "Source tables"), in contract column order.

Nullability (PLAN-SPEC-01 Open question 1): only the key, ``tenant_id`` and ``updated_at`` are
``nullable=False``; they are never null, even in corrupt rows. "Required" is a data constraint.
"""

from collections.abc import Iterable, Mapping
from typing import Any, Final

import pyarrow as pa

from contact_search.synth.model import KEY_COLUMN

_TS: Final = pa.timestamp("us", tz="UTC")
_S: Final = pa.string()


def _f(name: str, typ: Any, nullable: bool = True) -> Any:
    return pa.field(name, typ, nullable=nullable)


def _tail() -> list[Any]:
    return [_f("updated_at", _TS, nullable=False), _f("internal_memo", _S)]


SCHEMAS: Final[Mapping[str, Any]] = {
    "showing_notes": pa.schema(
        [
            _f("note_id", pa.int64(), nullable=False),
            _f("tenant_id", _S, nullable=False),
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
            _f("call_id", pa.int64(), nullable=False),
            _f("tenant_id", _S, nullable=False),
            _f("agent_id", _S),
            _f("phone", _S),
            _f("summary", _S),
            _f("event_date", pa.date32()),
            *_tail(),
        ]
    ),
    "email_log": pa.schema(
        [
            _f("email_id", pa.int64(), nullable=False),
            _f("tenant_id", _S, nullable=False),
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
            _f("signin_id", _S, nullable=False),
            _f("tenant_id", _S, nullable=False),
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
            _f("listing_id", _S, nullable=False),
            _f("tenant_id", _S, nullable=False),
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
            _f("event_id", pa.int64(), nullable=False),
            _f("tenant_id", _S, nullable=False),
            _f("agent_id", _S),
            _f("contact_id", _S),
            _f("event_type", _S),
            _f("payload", _S),
            _f("event_date", pa.date32()),
            *_tail(),
        ]
    ),
}


def column_names(source: str) -> tuple[str, ...]:
    return tuple(SCHEMAS[source].names)


def to_table(source: str, rows: Iterable[Mapping[str, object]]) -> Any:
    """Build the table from Python lists (never pandas), sorted by key."""
    schema = SCHEMAS[source]
    key = KEY_COLUMN[source]
    ordered = sorted(rows, key=lambda r: r[key])  # type: ignore[arg-type,return-value]
    arrays = [
        pa.array([r[name] for r in ordered], type=schema.field(name).type) for name in schema.names
    ]
    return pa.Table.from_arrays(arrays, schema=schema)
