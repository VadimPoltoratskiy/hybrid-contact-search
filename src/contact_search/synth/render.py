"""Render a dataset into the Contracts artifact set: ``{relative path: bytes}``, all in memory.

Byte identity (S01-AC-25) rests on fixed Parquet writer options, sorted JSON keys, key-ordered
rows and no timestamps or random values outside the seeded dataset. Nothing here touches the
file system; ``writer.write_atomically`` does.
"""

import hashlib
import io
import json
from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from typing import Final

import pyarrow.parquet as pq

from contact_search.synth import dates, gazetteer, schemas
from contact_search.synth.model import SOURCES, Dataset, SourceRow

WAREHOUSE_DIR: Final = "warehouse"
CONTACTS: Final = "contacts.jsonl"
GAZETTEER: Final = "gazetteer.json"
USERS: Final = "users.json"
MANIFEST: Final = "manifest.json"
MANIFEST_VERSION: Final = 1


def table_path(source: str) -> str:
    return f"{WAREHOUSE_DIR}/{source}.parquet"


ARTIFACT_NAMES: Final[tuple[str, ...]] = (
    *(table_path(s) for s in SOURCES),
    CONTACTS,
    GAZETTEER,
    USERS,
    MANIFEST,
)

# Fixed writer options (P01-T7 gotchas): never vary between runs or processes.
_PARQUET_OPTIONS: Final[Mapping[str, object]] = {
    "compression": "zstd",
    "compression_level": 3,
    "use_dictionary": True,
    "write_statistics": True,
    "row_group_size": 4096,
    "version": "2.6",
    "data_page_version": "1.0",
}
_CONTENT_UNCHANGED: Final = frozenset({"resaved", "noncontracted_only"})


def dump_json(obj: object) -> bytes:
    """Contracts JSON: UTF-8, sorted keys, two-space indent, ``\\n`` endings, trailing newline."""
    return (json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()


def planted_digest(ds: Dataset) -> str:
    """``sha256:`` + hex SHA-256 of the canonical JSON of ``planted_cases`` (S01-AC-32)."""
    cases = [c.to_dict() for c in sorted(ds.planted_cases, key=lambda c: c.case_id)]
    canonical = json.dumps(cases, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


def parquet_bytes(source: str, rows: tuple[SourceRow, ...]) -> bytes:
    table = schemas.to_table(source, [r.columns for r in rows])
    sink = io.BytesIO()
    pq.write_table(table, sink, **_PARQUET_OPTIONS)
    return sink.getvalue()


def contacts_jsonl(ds: Dataset) -> bytes:
    lines = [
        json.dumps(c.to_record(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        for c in sorted(ds.contacts, key=lambda c: c.contact_id)
    ]
    return ("".join(line + "\n" for line in lines)).encode()


def users_document(ds: Dataset) -> dict[str, object]:
    return {u.token: u.to_value() for u in sorted(ds.users, key=lambda u: u.user_id)}


def _updated_at(row: SourceRow) -> datetime:
    value = row.columns["updated_at"]
    if not isinstance(value, datetime):
        raise TypeError(f"{row.doc_id} has no updated_at")
    return value


def batch_of(ds: Dataset, row: SourceRow) -> int:
    """The batch whose ``updated_at`` window holds the row (S01-AC-24 windows)."""
    start, end = dates.batch2_window(ds.params.today)
    return 2 if start <= _updated_at(row) < end else 1


def _batches(ds: Dataset) -> list[dict[str, object]]:
    present = range(1, ds.params.batch + 1)
    out: list[dict[str, object]] = []
    for k in present:
        stamps = [_updated_at(r) for rows in ds.rows.values() for r in rows if batch_of(ds, r) == k]
        if not stamps:
            continue
        out.append(
            {
                "batch": k,
                "updated_at_min": dates.iso_z(min(stamps)),
                "updated_at_max": dates.iso_z(max(stamps)),
            }
        )
    return out


def _row_counts(ds: Dataset) -> dict[str, object]:
    corrupt = {r.doc_id for r in ds.corrupt_rows}
    unchanged = {c.doc_id for c in ds.batch_changes if c.change in _CONTENT_UNCHANGED}
    contacts = Counter(c.tenant_id for c in ds.contacts)
    out: dict[str, object] = {}
    for tenant in sorted(t.tenant_id for t in ds.tenants):
        per_tenant: dict[str, object] = {"contacts": contacts[tenant]}
        for source in SOURCES:
            rows = [r for r in ds.rows[source] if r.tenant_id == tenant]
            entry: dict[str, object] = {"rows_total": len(rows)}
            for k in range(1, ds.params.batch + 1):
                in_window = [r for r in rows if batch_of(ds, r) == k]
                entry[f"batch_{k}"] = {
                    "rows_in_window": len(in_window),
                    "corrupt": sum(r.doc_id in corrupt for r in in_window),
                    "content_unchanged": sum(r.doc_id in unchanged for r in in_window),
                }
            per_tenant[source] = entry
        out[tenant] = per_tenant
    return out


def manifest(ds: Dataset) -> dict[str, object]:
    p = ds.params
    return {
        "manifest_version": MANIFEST_VERSION,
        "seed": p.seed,
        "today": p.today.isoformat(),
        "batch": p.batch,
        "batches": _batches(ds),
        "tenants": [
            {
                "tenant_id": t.tenant_id,
                "agent_ids": list(t.agent_ids),
                "restricted_user_id": t.restricted_user_id,
                "team_lead_user_id": t.team_lead_user_id,
            }
            for t in sorted(ds.tenants, key=lambda t: t.tenant_id)
        ],
        "row_counts": _row_counts(ds),
        "planted_digest": planted_digest(ds),
        "planted_cases": [c.to_dict() for c in sorted(ds.planted_cases, key=lambda c: c.case_id)],
        "injection_rows": [r.to_dict() for r in sorted(ds.injection_rows, key=lambda r: r.doc_id)],
        "adversarial_rows": [
            r.to_dict() for r in sorted(ds.adversarial_rows, key=lambda r: r.doc_id)
        ],
        "corrupt_rows": [r.to_dict() for r in sorted(ds.corrupt_rows, key=lambda r: r.doc_id)],
        "batch_changes": [c.to_dict() for c in sorted(ds.batch_changes, key=lambda c: c.doc_id)],
    }


def render(ds: Dataset) -> dict[str, bytes]:
    """Every artifact of the Contracts set, keyed by its path relative to ``HCS_DATA_DIR``."""
    out: dict[str, bytes] = {
        table_path(source): parquet_bytes(source, ds.rows[source]) for source in SOURCES
    }
    out[CONTACTS] = contacts_jsonl(ds)
    out[GAZETTEER] = dump_json(gazetteer.to_document(ds.gazetteer))
    out[USERS] = dump_json(users_document(ds))
    out[MANIFEST] = dump_json(manifest(ds))
    if tuple(out) != ARTIFACT_NAMES:
        raise ValueError("rendered names differ from the contract set")
    return out
