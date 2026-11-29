"""Mongo implementation of the read-only ``ContactDirectory`` port (SPEC-03 T4, S03-AC-21).

Every lookup is scoped to exactly one tenant, given as a ``str``; keys that are not ``str`` are
dropped before the query, so an operator-shaped value can never reach the filter. Errors are
mapped by ``store_errors()`` (``StoreUnavailable`` / ``StoreError``, no URI). There is no write
method (S02-AC-34).
"""

from collections.abc import Sequence
from typing import Any, Final

from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.mongo.ingest_store import store_errors
from contact_search.domain.models import ContactRef

_PROJECTION: Final = {"_id": 0, "contact_id": 1, "first_name": 1, "last_name": 1}


def _tenant(tenant_id: object) -> str:
    if not isinstance(tenant_id, str):
        raise TypeError("tenant_id must be a str")
    return tenant_id


def _keys(values: object) -> list[str]:
    if isinstance(values, str) or not isinstance(values, Sequence):
        return []
    return sorted({v for v in values if isinstance(v, str)})


class MongoContactDirectory:
    """Implements ``ports.ContactDirectory`` on ``contacts``."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._contacts = db["contacts"]

    async def _find(self, tenant_id: str, field: str, keys: list[str]) -> list[ContactRef]:
        if not keys:
            return []
        refs: list[ContactRef] = []
        async with store_errors():
            cursor = self._contacts.find(
                {"tenant_id": tenant_id, field: {"$in": keys}}, projection=_PROJECTION
            )
            async for doc in cursor:
                refs.append(ContactRef.model_validate(doc))
        return sorted(refs, key=lambda r: r.contact_id)

    async def find_by_contact_ids(
        self, tenant_id: str, contact_ids: Sequence[str]
    ) -> list[ContactRef]:
        return await self._find(_tenant(tenant_id), "contact_id", _keys(contact_ids))

    async def find_by_emails(self, tenant_id: str, emails: Sequence[str]) -> list[ContactRef]:
        return await self._find(_tenant(tenant_id), "email", _keys(emails))

    async def find_by_phones(self, tenant_id: str, phones: Sequence[str]) -> list[ContactRef]:
        return await self._find(_tenant(tenant_id), "phone", _keys(phones))

    async def find_by_geohash6(self, tenant_id: str, geohash6: str) -> list[ContactRef]:
        tenant = _tenant(tenant_id)
        cell: object = geohash6
        return await self._find(tenant, "geohash6", [cell] if isinstance(cell, str) else [])
