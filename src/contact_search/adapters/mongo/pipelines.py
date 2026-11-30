"""Pure Mongo pipeline and filter builders for the query path (ADR-012, BLUEPRINT A.6.4).

Every input is a typed domain object (``SecurityScope``, ``LexicalQuery``, ``VectorQuery``) or a
list of id strings; no raw request or LLM dict ever reaches a stage. User and model strings are
used only as operator *values* at fixed paths chosen here (SEC-P3, A05).

The scope always sits inside the search stage: ``compound.filter`` for ``$search`` and the
``$vectorSearch.filter`` ``$and`` (S04-AC-5). No ``$match`` follows either stage. Callers fail
closed on an empty ``visible_agent_ids`` before building anything, because an empty ``in`` list
is a server error on atlas-local (INSIGHTS foundation).

The degraded place chunk query (S04-AC-71, ADR-015) is plain MQL on ``contact_chunks``, with the
scope in the same filter document as the place condition.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from contact_search.domain.filters import GEO_RADIUS_M
from contact_search.domain.models import (
    DateRange,
    LexicalQuery,
    LocationFilter,
    SecurityScope,
    VectorQuery,
)

Stage = dict[str, Any]

SEARCH_INDEX: Final = "contacts_search"
VECTOR_INDEX: Final = "contact_chunks_vec"
VECTOR_PATH: Final = "embedding"
NAME_PATHS: Final = ("first_name", "last_name")
GEO_PATH: Final = "address.location"
FUZZY_MAX_EDITS: Final = 2
MAX_NUM_CANDIDATES: Final = 10000

CONTACT_PROJECTION: Final[dict[str, int]] = {
    "_id": 0,
    "contact_id": 1,
    "first_name": 1,
    "last_name": 1,
}
# Every ``ChunkView`` field, so each document maps without a validation error.
CHUNK_PROJECTION: Final[dict[str, int]] = {
    "_id": 0,
    "chunk_id": 1,
    "doc_id": 1,
    "source": 1,
    "event_date": 1,
    "text": 1,
    "links": 1,
}
# Every ``PlaceChunk`` field (so every ``ChunkView`` field), never ``embedding``.
PLACE_CHUNK_PROJECTION: Final[dict[str, int]] = {
    **CHUNK_PROJECTION,
    "property_type": 1,
    "features": 1,
    "intent": 1,
}


def _agents(scope: SecurityScope) -> list[str]:
    agents = list(scope.visible_agent_ids)
    if not agents:  # callers fail closed first; never send an empty ``in`` list
        raise ValueError("scope has no visible agents")
    return agents


def _utc_midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


# ---------------------------------------------------------------- lexical ($search)


def security_compound_filter(scope: SecurityScope) -> list[Stage]:
    """The tenant and agent clauses for ``compound.filter`` (token fields)."""
    return [
        {"equals": {"path": "tenant_id", "value": scope.tenant_id}},
        {"in": {"path": "agent_ids", "value": _agents(scope)}},
    ]


def _coarse_clause(coarse: LocationFilter) -> Stage:
    values = list(coarse.values)
    if len(values) == 1:
        return {"equals": {"path": coarse.field, "value": values[0]}}
    return {"in": {"path": coarse.field, "value": values}}


def lexical_pipeline(scope: SecurityScope, spec: LexicalQuery) -> list[Stage] | None:
    """The ``$search`` pipeline on ``contacts``, or ``None`` when nothing can match (A.6.6).

    ``coarse`` (zip or city equality) is a ``compound.filter`` clause next to the scope when any
    other ``should`` clause exists. A coarse place query with no name text, email, phone or
    ``near`` (the degraded place query, S04-AC-63, ADR-014) makes the equality its only match
    condition: the only ``should`` clause, with only the scope in ``compound.filter``. With no
    ``should`` clause and no ``coarse``, the result is ``None``.
    """
    should: list[Stage] = []
    if spec.name_text:
        should.append(
            {
                "text": {
                    "path": list(NAME_PATHS),
                    "query": spec.name_text,
                    "fuzzy": {"maxEdits": FUZZY_MAX_EDITS},
                }
            }
        )
    if spec.email:
        should.append({"equals": {"path": "email", "value": spec.email}})
    if spec.phone:
        should.append({"equals": {"path": "phone", "value": spec.phone}})
    if spec.near is not None:
        should.append(
            {
                "geoWithin": {
                    "path": GEO_PATH,
                    "circle": {
                        "center": {"type": "Point", "coordinates": [spec.near.lng, spec.near.lat]},
                        "radius": GEO_RADIUS_M,
                    },
                }
            }
        )
    coarse_only = not should
    if coarse_only:
        if spec.coarse is None:
            return None
        should.append(_coarse_clause(spec.coarse))
    filters = security_compound_filter(scope)
    if spec.coarse is not None and not coarse_only:
        filters.append(_coarse_clause(spec.coarse))
    return [
        {
            "$search": {
                "index": SEARCH_INDEX,
                "compound": {"should": should, "minimumShouldMatch": 1, "filter": filters},
            }
        },
        {"$limit": spec.limit},
        {
            "$project": {
                "_id": 0,
                "contact_id": 1,
                "first_name": 1,
                "last_name": 1,
                "score": {"$meta": "searchScore"},
            }
        },
    ]


# ---------------------------------------------------------------- semantic ($vectorSearch)


def _location_clause(location: LocationFilter) -> Stage:
    values = list(location.values)
    if location.field in ("geohash6", "geohash5"):
        return {location.field: {"$in": values}}
    if len(values) == 1:
        return {location.field: {"$eq": values[0]}}
    return {location.field: {"$in": values}}


def _date_clause(timeframe: DateRange) -> Stage:
    """Inclusive calendar range as UTC datetimes: ``[from 00:00, to + 1 day 00:00)``."""
    return {
        "event_date": {
            "$gte": _utc_midnight(timeframe.start),
            "$lt": _utc_midnight(timeframe.end + timedelta(days=1)),
        }
    }


def vector_filter(scope: SecurityScope, spec: VectorQuery) -> Stage:
    clauses: list[Stage] = [
        {"tenant_id": {"$eq": scope.tenant_id}},
        {"agent_ids": {"$in": _agents(scope)}},
    ]
    if spec.location is not None:
        clauses.append(_location_clause(spec.location))
    if spec.features:
        clauses.append({"features": {"$in": list(spec.features)}})
    if spec.timeframe is not None:
        clauses.append(_date_clause(spec.timeframe))
    return {"$and": clauses}


def vector_pipeline(scope: SecurityScope, spec: VectorQuery) -> list[Stage]:
    """One ``$vectorSearch`` stage on ``contact_chunks`` plus the ``ChunkView`` projection."""
    num_candidates = min(MAX_NUM_CANDIDATES, max(spec.num_candidates, 1))
    limit = max(1, min(spec.limit, num_candidates))
    return [
        {
            "$vectorSearch": {
                "index": VECTOR_INDEX,
                "path": VECTOR_PATH,
                "queryVector": list(spec.vector),
                "numCandidates": num_candidates,
                "limit": limit,
                "filter": vector_filter(scope, spec),
            }
        },
        {
            "$project": {
                **CHUNK_PROJECTION,
                "score": {"$meta": "vectorSearchScore"},
            }
        },
    ]


# ---------------------------------------------------------------- hydration and fetch (MQL)


def _ids(ids: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(i for i in ids if isinstance(i, str)))


def hydrate_filter(scope: SecurityScope, ids: Sequence[str]) -> Stage:
    """Re-hydrate contacts by id under the scope (D6); use with ``CONTACT_PROJECTION``."""
    return {
        "contact_id": {"$in": _ids(ids)},
        "tenant_id": scope.tenant_id,
        "agent_ids": {"$in": _agents(scope)},
    }


def chunk_fetch_filter(scope: SecurityScope, ids: Sequence[str]) -> Stage:
    """Re-fetch chunks by id under the scope (D6); use with ``CHUNK_PROJECTION``."""
    return {
        "chunk_id": {"$in": _ids(ids)},
        "tenant_id": scope.tenant_id,
        "agent_ids": {"$in": _agents(scope)},
    }


def place_chunk_filter(scope: SecurityScope, place: LocationFilter) -> Stage:
    """Every chunk in the scope at the place (S04-AC-71, S04-AC-78, S03-AC-27).

    Use with ``PLACE_CHUNK_PROJECTION``. Tenant equality, agent membership and the place
    condition (``$in`` on the geohash cells, ``$eq`` for one zip or city) sit in one filter
    document. The (``tenant_id``, place) secondary index serves it; the agent condition is
    applied on the fetched range.
    """
    return {
        "tenant_id": scope.tenant_id,
        "agent_ids": {"$in": _agents(scope)},
        **_location_clause(place),
    }
