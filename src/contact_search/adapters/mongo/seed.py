"""Seed ``contacts`` from the synthetic CRM ``contacts.jsonl`` (SPEC-03 T5).

``parse_contacts`` is pure: it validates each row, normalises ``email`` and ``phone`` with the
P00 normalisers, computes ``geohash6`` and builds documents from a fixed key order, so no
source key ever becomes a stored field name and re-seeding is byte-identical (S03-AC-14).
Invalid rows are counted by reason, never written to ``dead_letter`` (S03-Q6). No message or
exception carries a contact field value.
"""

import asyncio
import json
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from pymongo import ReplaceOne
from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.mongo.indexes import ensure_collections
from contact_search.domain import geohash
from contact_search.domain.normalize import normalize_email, normalize_phone

Doc = dict[str, Any]

MALFORMED_JSON: Final = "malformed json"
MISSING_CONTACT_ID: Final = "missing contact_id"
MISSING_TENANT_ID: Final = "missing tenant_id"
MISSING_NAME: Final = "missing name"
MISSING_AGENT_ID: Final = "missing agent_id"
WRONG_TYPE: Final = "wrong type"
INVALID_EMAIL: Final = "invalid email"
INVALID_PHONE: Final = "invalid phone"
BAD_COORDINATES: Final = "bad coordinates"
DUPLICATE_CONTACT_ID: Final = "duplicate contact_id"

REJECT_REASONS: Final[tuple[str, ...]] = (
    MALFORMED_JSON,
    MISSING_CONTACT_ID,
    MISSING_TENANT_ID,
    MISSING_NAME,
    MISSING_AGENT_ID,
    WRONG_TYPE,
    INVALID_EMAIL,
    INVALID_PHONE,
    BAD_COORDINATES,
    DUPLICATE_CONTACT_ID,
)
GEOHASH_PRECISION: Final = 6


class SeedSourceMissing(Exception):
    def __init__(self, path: Path) -> None:
        self.path = path
        super().__init__(f"contacts source not found: {path}")


class SeedNoValidRows(Exception):
    def __init__(self, path: Path, read: int) -> None:
        self.path = path
        self.read = read
        super().__init__(f"contacts source {path} has no valid row ({read} read); nothing written")


class _Reject(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason


@dataclass
class TenantCounts:
    read: int = 0
    upserted: int = 0
    rejected: int = 0
    deleted: int = 0


@dataclass
class SeedParse:
    documents: list[Doc] = field(default_factory=list)
    read: int = 0
    rejected_by_reason: dict[str, int] = field(default_factory=dict)
    read_by_tenant: dict[str, int] = field(default_factory=dict)
    rejected_by_tenant: dict[str, int] = field(default_factory=dict)
    seen_ids_by_tenant: dict[str, list[str]] = field(default_factory=dict)

    @property
    def rejected(self) -> int:
        return sum(self.rejected_by_reason.values())


@dataclass
class SeedReport:
    read: int
    upserted: int
    rejected: int
    deleted: int
    per_tenant: dict[str, TenantCounts]
    rejected_by_reason: list[tuple[str, int]]


def _required_str(row: Doc, key: str, missing: str) -> str:
    value = row.get(key)
    if value is None or value == "":
        raise _Reject(missing)
    if not isinstance(value, str):
        raise _Reject(WRONG_TYPE)
    return value


def _optional_str(container: Doc, key: str) -> str | None:
    value = container.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise _Reject(WRONG_TYPE)
    return value


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _Reject(BAD_COORDINATES)
    number = float(value)
    if not math.isfinite(number):
        raise _Reject(BAD_COORDINATES)
    return number


def _location(value: object) -> tuple[float, float]:
    """``(lng, lat)`` from a GeoJSON Point; longitude first."""
    if not isinstance(value, dict) or value.get("type") != "Point":
        raise _Reject(BAD_COORDINATES)
    coords = value.get("coordinates")
    if not isinstance(coords, list) or len(coords) != 2:
        raise _Reject(BAD_COORDINATES)
    lng, lat = _number(coords[0]), _number(coords[1])
    if not -180.0 <= lng <= 180.0 or not -90.0 <= lat <= 90.0:
        raise _Reject(BAD_COORDINATES)
    return lng, lat


def _build(row: Doc) -> Doc:
    """One ``contacts`` document in the fixed Contracts key order; raises ``_Reject``."""
    contact_id = _required_str(row, "contact_id", MISSING_CONTACT_ID)
    tenant_id = _required_str(row, "tenant_id", MISSING_TENANT_ID)
    first_name = _required_str(row, "first_name", MISSING_NAME)
    last_name = _required_str(row, "last_name", MISSING_NAME)
    agents = row.get("agent_ids")
    if agents is None or agents == []:
        raise _Reject(MISSING_AGENT_ID)
    if not isinstance(agents, list) or not all(isinstance(a, str) and a for a in agents):
        raise _Reject(WRONG_TYPE)
    email_raw = _optional_str(row, "email")
    phone_raw = _optional_str(row, "phone")
    zip_code = _optional_str(row, "zip")
    city = _optional_str(row, "city")
    address = row.get("address")
    street = neighbourhood = None
    point: tuple[float, float] | None = None
    if address is not None:
        if not isinstance(address, dict):
            raise _Reject(WRONG_TYPE)
        street = _optional_str(address, "street")
        neighbourhood = _optional_str(address, "neighbourhood")
        if address.get("location") is not None:
            point = _location(address["location"])
    email = phone = None
    if email_raw is not None:
        email = normalize_email(email_raw)
        if email is None:
            raise _Reject(INVALID_EMAIL)
    if phone_raw is not None:
        phone = normalize_phone(phone_raw)
        if phone is None:
            raise _Reject(INVALID_PHONE)

    doc: Doc = {
        "contact_id": contact_id,
        "tenant_id": tenant_id,
        "agent_ids": list(agents),
        "first_name": first_name,
        "last_name": last_name,
    }
    for key, value in (("email", email), ("phone", phone), ("zip", zip_code), ("city", city)):
        if value is not None:
            doc[key] = value
    stored_address: Doc = {}
    if street is not None:
        stored_address["street"] = street
    if neighbourhood is not None:
        stored_address["neighbourhood"] = neighbourhood
    if point is not None:
        stored_address["location"] = {"type": "Point", "coordinates": [point[0], point[1]]}
    if stored_address:
        doc["address"] = stored_address
    if point is not None:
        doc["geohash6"] = geohash.encode(point[1], point[0], GEOHASH_PRECISION)
    return doc


def parse_contacts(lines: Iterable[str]) -> SeedParse:
    """Validate rows in source order; the first row with a given ``contact_id`` wins.

    A later row with an id already seen (valid or not) is ``duplicate contact_id``.
    """
    out = SeedParse()
    seen: set[str] = set()
    for line in lines:
        if not line.strip():
            continue
        out.read += 1
        tenant: str | None = None
        try:
            try:
                row = json.loads(line)
            except ValueError:
                raise _Reject(MALFORMED_JSON) from None
            if not isinstance(row, dict):
                raise _Reject(MALFORMED_JSON)
            raw_tenant, raw_id = row.get("tenant_id"), row.get("contact_id")
            if isinstance(raw_tenant, str) and raw_tenant:
                tenant = raw_tenant
                out.read_by_tenant[tenant] = out.read_by_tenant.get(tenant, 0) + 1
                if isinstance(raw_id, str) and raw_id:
                    out.seen_ids_by_tenant.setdefault(tenant, []).append(raw_id)
            if isinstance(raw_id, str) and raw_id:
                if raw_id in seen:
                    raise _Reject(DUPLICATE_CONTACT_ID)
                seen.add(raw_id)
            out.documents.append(_build(row))
        except _Reject as reject:
            reason = reject.reason
            out.rejected_by_reason[reason] = out.rejected_by_reason.get(reason, 0) + 1
            if tenant is not None:
                out.rejected_by_tenant[tenant] = out.rejected_by_tenant.get(tenant, 0) + 1
    return out


def _read_lines(path: Path) -> list[str]:
    if not path.is_file():
        raise SeedSourceMissing(path)
    with path.open(encoding="utf-8", errors="replace") as fh:
        return fh.readlines()


async def seed_contacts(db: AsyncDatabase[Doc], path: Path) -> SeedReport:
    """Upsert valid rows by ``contact_id`` and delete stale contacts of the source's tenants.

    A missing source or one without a valid row raises and writes nothing (S03-Q5).
    """
    parsed = parse_contacts(await asyncio.to_thread(_read_lines, path))
    if not parsed.documents:
        raise SeedNoValidRows(path, parsed.read)

    await ensure_collections(db, collections=("contacts",))
    contacts = db["contacts"]
    ops = [ReplaceOne({"contact_id": d["contact_id"]}, d, upsert=True) for d in parsed.documents]
    await contacts.bulk_write(ops, ordered=False)

    per_tenant: dict[str, TenantCounts] = {}
    for tenant, n in parsed.read_by_tenant.items():
        per_tenant[tenant] = TenantCounts(read=n, rejected=parsed.rejected_by_tenant.get(tenant, 0))
    for doc in parsed.documents:
        per_tenant[doc["tenant_id"]].upserted += 1
    for tenant in sorted(per_tenant):
        counts = per_tenant[tenant]
        if counts.upserted == 0:
            continue  # a tenant without a valid row is never emptied
        keep = sorted(set(parsed.seen_ids_by_tenant.get(tenant, [])))
        res = await contacts.delete_many({"tenant_id": tenant, "contact_id": {"$nin": keep}})
        counts.deleted = int(res.deleted_count)

    return SeedReport(
        read=parsed.read,
        upserted=len(parsed.documents),
        rejected=parsed.rejected,
        deleted=sum(c.deleted for c in per_tenant.values()),
        per_tenant=dict(sorted(per_tenant.items())),
        rejected_by_reason=[
            (r, parsed.rejected_by_reason[r])
            for r in REJECT_REASONS
            if r in parsed.rejected_by_reason
        ],
    )
