"""Degraded place chunk lookup (S04-AC-71..S04-AC-74, S04-AC-78, ADR-015).

When a degraded hybrid search has a gazetteer place and rule-derived content, the service runs
this lookup instead of the S04-AC-63 place lexical query. It is one plain scoped filtered query
on ``contact_chunks`` (``SearchStore.chunks_at_place``), widened once from the 9 ``geohash6``
cells to the 9 ``geohash5`` cells when a fine place returns fewer than ``RELAXATION_THRESHOLD``
chunks, then ordered, grouped with the D5 link rule and hydrated under the same scope.

No chat, embedding, geocoder or vector call: the function receives no such dependency. Every
store error propagates; the service owns the S04-AC-76 fallback and the time bound.
"""

from dataclasses import dataclass

from contact_search.domain.filters import LocationPlan
from contact_search.domain.fusion import (
    PlaceGrouping,
    group_place_chunks,
    order_place_chunks,
    place_contact_ranking,
)
from contact_search.domain.models import (
    ContactRef,
    LocationFilter,
    ParsedQuery,
    PlaceChunk,
    SecurityScope,
)
from contact_search.domain.relaxation import RELAXATION_THRESHOLD
from contact_search.ports import SearchStore
from contact_search.query.semantic import VECTOR_LIMIT


@dataclass(frozen=True)
class ChunkLookup:
    place: LocationFilter  # the condition of the last chunk query
    chunks: tuple[PlaceChunk, ...]  # S04-AC-73 order, cut to the limit
    grouping: PlaceGrouping
    hydrated: tuple[ContactRef, ...]  # sorted by contact_id
    ranking: tuple[str, ...]  # hydrated chunk contacts, by first qualifying chunk
    calls: int  # chunk queries sent: 1, or 2 after the geohash5 widening


async def chunk_lookup(
    store: SearchStore,
    scope: SecurityScope,
    location: LocationPlan,
    content: ParsedQuery,
    *,
    link_min: float,
    limit: int = VECTOR_LIMIT,
) -> ChunkLookup:
    """The chunk-contact list of a degraded place (S04-AC-71..S04-AC-74).

    The place is the plan's 9 ``geohash6`` cells for a fine place, or its zip or city equality
    for a coarse one. A fine place with fewer than ``RELAXATION_THRESHOLD`` chunks is queried
    once more on its 9 ``geohash5`` cells, whose chunks replace the first call's (S04-AC-72).
    Contacts are hydrated under ``scope`` and only hydrated contacts are ranked (S04-AC-6).
    """
    place = location.vector
    chunks = await store.chunks_at_place(scope, place)
    calls = 1
    if location.is_fine and location.geohash5_cells and len(chunks) < RELAXATION_THRESHOLD:
        place = LocationFilter(field="geohash5", values=location.geohash5_cells)
        chunks = await store.chunks_at_place(scope, place)
        calls = 2
    ordered = order_place_chunks(chunks, content, limit=limit)
    grouping = group_place_chunks(ordered, link_min=link_min)
    ids = sorted(grouping.contacts)
    refs = await store.hydrate_contacts(scope, ids) if ids else []
    hydrated = tuple(
        sorted(
            {r.contact_id: r for r in refs if r.contact_id in grouping.contacts}.values(),
            key=lambda r: r.contact_id,
        )
    )
    ranking = place_contact_ranking(grouping, (r.contact_id for r in hydrated))
    return ChunkLookup(
        place=place,
        chunks=ordered,
        grouping=grouping,
        hydrated=hydrated,
        ranking=tuple(ranking),
        calls=calls,
    )
