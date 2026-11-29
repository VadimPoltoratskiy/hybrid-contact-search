"""Content hash and chunk-set digest (SPEC-02 Contracts 3 and 10). Pure, stdlib only.

Both use SHA-256 over canonical JSON (sorted keys, no insignificant whitespace, UTF-8). The
process-salted built-in hash is never used (A.10), so the same input gives the same value in
every process.
"""

import hashlib
import json
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from typing import Any

from contact_search.domain.models import CanonicalDocument, ChunkDocument


def _utc_text(value: datetime) -> str:
    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return aware.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json_default(value: object) -> object:
    if isinstance(value, datetime):
        return _utc_text(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, frozenset | set):
        return sorted(value)
    raise TypeError(f"not JSON serialisable: {type(value).__name__}")


def canonical_json(obj: object) -> bytes:
    """Sorted keys, compact separators, UTF-8; datetimes as UTC ``YYYY-MM-DDTHH:MM:SSZ``.

    A naive datetime is taken as UTC. NaN and infinities raise ``ValueError``.
    """
    text = json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
        default=_json_default,
    )
    return text.encode("utf-8")


def content_hash(doc: CanonicalDocument) -> str:
    """Lower-case hex SHA-256 of the canonical document without ``updated_at``."""
    payload = doc.model_dump(mode="json", exclude={"updated_at"})
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def chunk_set_digest(chunks: Iterable[ChunkDocument | Mapping[str, Any]]) -> str:
    """``sha256:<hex>`` over every chunk sorted by ``chunk_id``, ``_id`` dropped, one per line."""
    rows: list[dict[str, Any]] = []
    for chunk in chunks:
        row = chunk.model_dump(mode="python") if isinstance(chunk, ChunkDocument) else dict(chunk)
        row.pop("_id", None)
        rows.append(row)
    rows.sort(key=lambda r: str(r["chunk_id"]))
    digest = hashlib.sha256()
    for row in rows:
        digest.update(canonical_json(row))
        digest.update(b"\n")
    return "sha256:" + digest.hexdigest()
