"""Mongo implementation of ``ports.SearchStore`` (SPEC-04, ADR-012, D5, D6, SEC-P2).

Every method takes a required ``scope`` with no default: ``lexical_search``, ``vector_search``,
``hydrate_contacts``, ``fetch_chunks`` and ``chunks_at_place`` (the degraded place chunk query,
plain ``find``, S04-AC-71, ADR-015). An empty ``visible_agent_ids`` returns
``[]`` without sending a query (fail closed, S04-AC-4). Pipelines and filters come from the pure
builders in ``pipelines.py``.

Errors: every ``PyMongoError`` (including an index that is not queryable) becomes the domain
``StoreUnavailable`` (network) or ``StoreError``, whose only argument is the operation name.
No driver text reaches the message (S04-AC-37, S04-AC-41). A document that does not map to its
domain type is also a ``StoreError``, never a pydantic error.
"""

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from typing import Any, Final

from pydantic import ValidationError
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import AutoReconnect, ConnectionFailure, PyMongoError

from contact_search.adapters.mongo.pipelines import (
    CHUNK_PROJECTION,
    CONTACT_PROJECTION,
    PLACE_CHUNK_PROJECTION,
    chunk_fetch_filter,
    hydrate_filter,
    lexical_pipeline,
    place_chunk_filter,
    vector_pipeline,
)
from contact_search.domain.models import (
    ChunkView,
    ContactRef,
    LexicalHit,
    LexicalQuery,
    LocationFilter,
    PlaceChunk,
    SecurityScope,
    StoreError,
    StoreUnavailable,
    VectorHit,
    VectorQuery,
)

logger = logging.getLogger(__name__)

Doc = dict[str, Any]

CONTACTS: Final = "contacts"
CHUNKS: Final = "contact_chunks"
_NETWORK_ERRORS: Final = (ConnectionFailure, AutoReconnect)


class BadDocument(Exception):
    """A stored document does not have the shape its domain type needs."""


@asynccontextmanager
async def store_operation(operation: str) -> AsyncIterator[None]:
    """Translate driver and mapping failures into ``StoreError(operation)``.

    Only the operation and the exception type name are logged; never the driver message, which
    can carry hosts, filters or values.
    """
    try:
        yield
    except _NETWORK_ERRORS as exc:
        _log_failure(operation, exc)
        raise StoreUnavailable(operation) from None
    except PyMongoError as exc:
        _log_failure(operation, exc)
        raise StoreError(operation) from None
    except (ValidationError, BadDocument) as exc:
        _log_failure(operation, exc)
        raise StoreError(operation) from None


def _log_failure(operation: str, exc: BaseException) -> None:
    logger.warning(
        "mongo_search_store_error",
        extra={
            "event": "mongo_search_store_error",
            "operation": operation,
            "error_type": type(exc).__name__,
        },
    )


def to_utc_date(value: object) -> date:
    """A stored ``event_date`` as a calendar date in UTC; naive datetimes are treated as UTC."""
    if isinstance(value, datetime):
        aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return aware.astimezone(UTC).date()
    if isinstance(value, date):
        return value
    raise BadDocument("event_date must be a datetime")


def _chunk_fields(doc: Doc) -> Doc:
    out = {key: doc.get(key) for key in CHUNK_PROJECTION if key != "_id"}
    out["event_date"] = to_utc_date(doc.get("event_date"))
    out["links"] = tuple(doc.get("links") or ())
    return out


def _vector_hit(doc: Doc) -> VectorHit:
    return VectorHit.model_validate({**_chunk_fields(doc), "score": doc.get("score")})


def _chunk_view(doc: Doc) -> ChunkView:
    return ChunkView.model_validate(_chunk_fields(doc))


def _place_chunk(doc: Doc) -> PlaceChunk:
    return PlaceChunk.model_validate(
        {
            **_chunk_fields(doc),
            "property_type": doc.get("property_type"),
            "features": tuple(doc.get("features") or ()),
            "intent": doc.get("intent"),
        }
    )


def _lexical_hit(doc: Doc) -> LexicalHit:
    return LexicalHit.model_validate(
        {
            "contact_id": doc.get("contact_id"),
            "first_name": doc.get("first_name"),
            "last_name": doc.get("last_name"),
            "score": doc.get("score"),
        }
    )


def _contact_ref(doc: Doc) -> ContactRef:
    return ContactRef.model_validate(
        {key: doc.get(key) for key in CONTACT_PROJECTION if key != "_id"}
    )


def _has_ids(ids: Sequence[str]) -> bool:
    return any(isinstance(i, str) for i in ids)


class MongoSearchStore:
    """Implements ``ports.SearchStore`` on ``contacts`` and ``contact_chunks``."""

    def __init__(self, db: AsyncDatabase[Doc]) -> None:
        self._contacts = db[CONTACTS]
        self._chunks = db[CHUNKS]

    async def lexical_search(self, scope: SecurityScope, query: LexicalQuery) -> list[LexicalHit]:
        if not scope.visible_agent_ids:
            return []
        pipeline = lexical_pipeline(scope, query)
        if pipeline is None:
            return []
        async with store_operation("lexical_search"):
            docs = await (await self._contacts.aggregate(pipeline)).to_list()
            return [_lexical_hit(d) for d in docs]

    async def vector_search(self, scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
        if not scope.visible_agent_ids:
            return []
        pipeline = vector_pipeline(scope, query)
        async with store_operation("vector_search"):
            docs = await (await self._chunks.aggregate(pipeline)).to_list()
            return [_vector_hit(d) for d in docs]

    async def hydrate_contacts(
        self, scope: SecurityScope, contact_ids: Sequence[str]
    ) -> list[ContactRef]:
        if not scope.visible_agent_ids or not _has_ids(contact_ids):
            return []
        async with store_operation("hydrate_contacts"):
            cursor = self._contacts.find(
                hydrate_filter(scope, contact_ids), projection=CONTACT_PROJECTION
            )
            docs = await cursor.to_list()
            return [_contact_ref(d) for d in docs]

    async def fetch_chunks(self, scope: SecurityScope, chunk_ids: Sequence[str]) -> list[ChunkView]:
        if not scope.visible_agent_ids or not _has_ids(chunk_ids):
            return []
        async with store_operation("fetch_chunks"):
            cursor = self._chunks.find(
                chunk_fetch_filter(scope, chunk_ids), projection=CHUNK_PROJECTION
            )
            docs = await cursor.to_list()
            return [_chunk_view(d) for d in docs]

    async def chunks_at_place(
        self, scope: SecurityScope, place: LocationFilter
    ) -> list[PlaceChunk]:
        if not scope.visible_agent_ids:
            return []
        async with store_operation("chunks_at_place"):
            cursor = self._chunks.find(
                place_chunk_filter(scope, place), projection=PLACE_CHUNK_PROJECTION
            )
            docs = await cursor.to_list()
            return [_place_chunk(d) for d in docs]
