"""Mongo implementation of ``ports.SearchLog`` on ``search_log`` (SPEC-04, D12, S04-AC-38/39).

One document per search, holding exactly the S04-AC-38 fields plus an embedded ``events`` list.
``query_text`` is stored only when the record carries it (descriptive searches). No token,
embedding, passage text or raw parse is ever stored. The unique ``search_id`` index is created
by ``hcs indexes apply`` (P03), not here.

``search_id`` is compared with ``$eq``, so a path value can never act as an operator. Driver
errors become ``StoreError`` through ``store_operation``.
"""

from datetime import UTC, datetime
from typing import Any, Final

from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.mongo.search_store import BadDocument, store_operation
from contact_search.domain.models import SearchEvent, SearchRecord

Doc = dict[str, Any]

SEARCH_LOG: Final = "search_log"


def _aware(value: object) -> datetime:
    if not isinstance(value, datetime):
        raise BadDocument("expected a datetime")
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _event_doc(event: SearchEvent) -> Doc:
    return {"type": event.type, "contact_id": event.contact_id, "at": event.at}


def record_document(record: SearchRecord) -> Doc:
    """The stored shape of a search record (S04-AC-38), with ``events: []``."""
    doc: Doc = {
        "search_id": record.search_id,
        "user_id": record.user_id,
        "tenant_id": record.tenant_id,
        "created_at": record.created_at,
        "query_class": record.query_class,
        "degraded": record.degraded,
        "relaxations": list(record.relaxations),
        "results": [
            {"contact_id": r.contact_id, "evidence_chunk_ids": list(r.evidence_chunk_ids)}
            for r in record.results
        ],
        "possible_new_lead_chunk_ids": list(record.possible_new_lead_chunk_ids),
        "events": [_event_doc(e) for e in record.events],
    }
    if record.query_text is not None:
        doc["query_text"] = record.query_text
    return doc


def record_from_document(doc: Doc) -> SearchRecord:
    events = doc.get("events") or []
    if not isinstance(events, list):
        raise BadDocument("events must be a list")
    return SearchRecord.model_validate(
        {
            "search_id": doc.get("search_id"),
            "user_id": doc.get("user_id"),
            "tenant_id": doc.get("tenant_id"),
            "created_at": _aware(doc.get("created_at")),
            "query_class": doc.get("query_class"),
            "degraded": doc.get("degraded"),
            "relaxations": tuple(doc.get("relaxations") or ()),
            "query_text": doc.get("query_text"),
            "results": tuple(doc.get("results") or ()),
            "possible_new_lead_chunk_ids": tuple(doc.get("possible_new_lead_chunk_ids") or ()),
            "events": tuple(
                {
                    "type": e.get("type"),
                    "contact_id": e.get("contact_id"),
                    "at": _aware(e.get("at")),
                }
                for e in events
                if isinstance(e, dict)
            ),
        }
    )


class MongoSearchLog:
    """Implements ``ports.SearchLog``."""

    def __init__(self, db: AsyncDatabase[Doc]) -> None:
        self._coll = db[SEARCH_LOG]

    async def write_search(self, record: SearchRecord) -> None:
        async with store_operation("write_search"):
            await self._coll.insert_one(record_document(record))

    async def get_search(self, search_id: str) -> SearchRecord | None:
        async with store_operation("get_search"):
            doc = await self._coll.find_one(
                {"search_id": {"$eq": search_id}}, projection={"_id": 0}
            )
            return record_from_document(doc) if doc is not None else None

    async def append_event(self, search_id: str, event: SearchEvent) -> None:
        async with store_operation("append_event"):
            await self._coll.update_one(
                {"search_id": {"$eq": search_id}}, {"$push": {"events": _event_doc(event)}}
            )
