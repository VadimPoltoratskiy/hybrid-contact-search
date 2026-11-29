"""Source contracts and the windowed extract (DESIGN A1, A2; SPEC-02 Contracts 1).

Only the contracted columns of each source are read; any other column in the file (for example
the SPEC-01 canary ``internal_memo``) never leaves pyarrow (S02-AC-1). The schema is checked
before any row is read: a missing file or a missing contracted column fails that source
(S02-AC-5). The file path is fixed by the source name, never built from row data.
"""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Literal

import pyarrow as pa
import pyarrow.parquet as pq

from contact_search.domain.contracts import SOURCES as _SOURCES
from contact_search.domain.contracts import SourceName
from contact_search.domain.models import SourceWindow

SOURCES: Final[tuple[SourceName, ...]] = _SOURCES

CONTRACT: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "showing_notes": (
            "note_id",
            "tenant_id",
            "agent_id",
            "contact_id",
            "listing_id",
            "note",
            "event_date",
            "updated_at",
        ),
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
            "name",
            "email",
            "phone",
            "comment",
            "address_free",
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
)

KEY_COLUMN: Final[Mapping[str, str]] = MappingProxyType(
    {
        "showing_notes": "note_id",
        "call_summaries": "call_id",
        "email_log": "email_id",
        "open_house_signins": "signin_id",
        "listing_descriptions": "listing_id",
        "crm_activity": "event_id",
    }
)

UnavailableReason = Literal["source_unreadable", "missing_column"]

type Row = dict[str, Any]
type SourceReader = Callable[[str, SourceWindow], list[Row]]


class SourceUnavailable(Exception):
    """A source file cannot be read or lacks a contracted column. Carries codes only."""

    def __init__(self, source: str, reason: UnavailableReason) -> None:
        self.source = source
        self.reason: UnavailableReason = reason
        super().__init__(f"source={source} reason={reason}")


def source_path(data_dir: Path, source: str) -> Path:
    if source not in CONTRACT:
        raise ValueError("unknown source")
    return data_dir / "warehouse" / f"{source}.parquet"


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def in_window(updated_at: object, window: SourceWindow) -> bool:
    """``from_ < updated_at <= to``; a null or non-datetime ``updated_at`` is never in a window."""
    if not isinstance(updated_at, datetime):
        return False
    at = _utc(updated_at)
    if window.from_ is not None and at <= window.from_:
        return False
    return at <= window.to


def read_window(data_dir: Path, source: str, window: SourceWindow) -> list[Row]:
    """Rows of ``source`` with ``window.from_ < updated_at <= window.to``, in file order."""
    path = source_path(data_dir, source)
    columns = list(CONTRACT[source])
    try:
        schema = pq.read_schema(path)
    except (OSError, pa.ArrowException):
        raise SourceUnavailable(source, "source_unreadable") from None
    present = set(schema.names)
    if any(column not in present for column in columns):
        raise SourceUnavailable(source, "missing_column")
    try:
        table = pq.read_table(path, columns=columns)
    except (OSError, pa.ArrowException):
        raise SourceUnavailable(source, "source_unreadable") from None
    rows: list[Row] = table.to_pylist()
    out: list[Row] = []
    for row in rows:
        if in_window(row.get("updated_at"), window):
            row["updated_at"] = _utc(row["updated_at"])
            out.append(row)
    return out
