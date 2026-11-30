"""In-memory ``SearchStore`` and ``SearchLog`` with call-recording spies (P04a, TEST-01).

``InMemorySearchStore`` applies the scope the way the Mongo pipelines do, on every method:
``tenant_id`` equality AND ``agent_ids`` intersecting ``visible_agent_ids``.
"""

import asyncio
import copy
import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from rapidfuzz.distance import Levenshtein

from contact_search.domain.filters import GEO_RADIUS_M
from contact_search.domain.models import (
    ChunkView,
    ContactLink,
    ContactRef,
    LexicalHit,
    LexicalQuery,
    LocationFilter,
    PlaceChunk,
    SearchEvent,
    SearchRecord,
    SecurityScope,
    VectorHit,
    VectorQuery,
)
from tests.fakes.search import scenario as scenario_module

_TOKEN_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?")
_MAX_EDITS = 2
_MIN_FUZZY_LEN = 3
_EARTH_RADIUS_M = 6_371_000.0

type LexicalScript = Callable[[SecurityScope, LexicalQuery], list[LexicalHit]]
type VectorScript = Callable[[SecurityScope, VectorQuery], list[VectorHit]]
type PlaceChunkScript = Callable[[SecurityScope, LocationFilter], list[PlaceChunk]]


@dataclass(frozen=True)
class Call:
    method: str
    scope: SecurityScope
    arg: Any


def _visible(doc: Mapping[str, Any], scope: SecurityScope) -> bool:
    return doc.get("tenant_id") == scope.tenant_id and bool(
        set(doc.get("agent_ids", ())) & set(scope.visible_agent_ids)
    )


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower().replace("-", " ")) if t]


def haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    )
    return 2 * _EARTH_RADIUS_M * math.asin(math.sqrt(h))


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _event_day(value: datetime) -> date:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).date()


def _links(doc: Mapping[str, Any]) -> tuple[ContactLink, ...]:
    return tuple(ContactLink.model_validate(link) for link in doc.get("links", ()))


class InMemorySearchStore:
    """Implements ``ports.SearchStore`` over scenario-shaped dicts."""

    def __init__(
        self,
        contacts: Iterable[Mapping[str, Any]],
        chunks: Iterable[Mapping[str, Any]],
        *,
        lexical_script: LexicalScript | None = None,
        vector_script: VectorScript | None = None,
        place_chunk_script: PlaceChunkScript | None = None,
        raise_on: Mapping[str, BaseException] | None = None,
        delay_s: Mapping[str, float] | None = None,
    ) -> None:
        self.contacts: dict[str, dict[str, Any]] = {
            c["contact_id"]: copy.deepcopy(dict(c)) for c in contacts
        }
        self.chunks: dict[str, dict[str, Any]] = {
            c["chunk_id"]: copy.deepcopy(dict(c)) for c in chunks
        }
        self.lexical_script = lexical_script
        self.vector_script = vector_script
        self.place_chunk_script = place_chunk_script
        self.raise_on: dict[str, BaseException] = dict(raise_on or {})
        self.delay_s: dict[str, float] = dict(delay_s or {})
        self.calls: list[Call] = []
        self.timeline: list[tuple[str, str]] = []

    @classmethod
    def from_scenario(
        cls, scn: "scenario_module.Scenario | None" = None, **kwargs: Any
    ) -> "InMemorySearchStore":
        scn = scn if scn is not None else scenario_module.build()
        return cls(scn.contacts, scn.chunks, **kwargs)

    def calls_to(self, method: str) -> list[Call]:
        return [c for c in self.calls if c.method == method]

    async def _enter(self, method: str, scope: SecurityScope, arg: Any) -> None:
        self.calls.append(Call(method, scope, arg))
        self.timeline.append(("start", method))
        delay = self.delay_s.get(method)
        if delay:
            await asyncio.sleep(delay)
        error = self.raise_on.get(method)
        if error is not None:
            self.timeline.append(("error", method))
            raise error

    def _exit(self, method: str) -> None:
        self.timeline.append(("end", method))

    # -------------------------------------------------------------- lexical

    def _lexical_score(self, doc: Mapping[str, Any], query: LexicalQuery) -> float | None:
        if query.coarse is not None:
            stored = doc.get(query.coarse.field)
            values = {v.lower() for v in query.coarse.values}
            if not isinstance(stored, str) or stored.lower() not in values:
                return None
            coarse_only = (
                not query.name_text
                and query.email is None
                and query.phone is None
                and query.near is None
            )
            if coarse_only:  # the equality is the only match condition (S04-AC-63)
                return 1.0
        score = 0.0
        matched = False
        if query.name_text:
            names = _tokens(f"{doc.get('first_name', '')} {doc.get('last_name', '')}")
            for tok in _tokens(query.name_text):
                if len(tok) < _MIN_FUZZY_LEN:
                    continue
                best = min((Levenshtein.distance(tok, n) for n in names), default=99)
                if best <= _MAX_EDITS:
                    score += 1.0 / (1 + best)
                    matched = True
        if query.email is not None and doc.get("email") == query.email:
            score += 2.0
            matched = True
        if query.phone is not None and doc.get("phone") == query.phone:
            score += 2.0
            matched = True
        if query.near is not None:
            location = (doc.get("address") or {}).get("location")
            if location is not None:
                lng, lat = location["coordinates"]
                distance = haversine_m((query.near.lat, query.near.lng), (lat, lng))
                if distance <= min(query.near.radius_m, GEO_RADIUS_M):
                    score += 1.0
                    matched = True
        return score if matched else None

    async def lexical_search(self, scope: SecurityScope, query: LexicalQuery) -> list[LexicalHit]:
        await self._enter("lexical_search", scope, query)
        if self.lexical_script is not None:
            hits = list(self.lexical_script(scope, query))
        else:
            scored: list[tuple[float, str, dict[str, Any]]] = []
            for doc in self.contacts.values():
                if not _visible(doc, scope):
                    continue
                score = self._lexical_score(doc, query)
                if score is not None:
                    scored.append((score, doc["contact_id"], doc))
            scored.sort(key=lambda t: (-t[0], t[1]))
            hits = [
                LexicalHit(
                    contact_id=cid,
                    first_name=doc["first_name"],
                    last_name=doc["last_name"],
                    score=score,
                )
                for score, cid, doc in scored[: query.limit]
            ]
        self._exit("lexical_search")
        return hits

    # -------------------------------------------------------------- vector

    @staticmethod
    def _passes(doc: Mapping[str, Any], query: VectorQuery) -> bool:
        if query.location is not None and doc.get(query.location.field) not in set(
            query.location.values
        ):
            return False
        if query.features and not set(doc.get("features", ())) & set(query.features):
            return False
        if query.timeframe is not None:
            day = _event_day(doc["event_date"])
            if not query.timeframe.start <= day <= query.timeframe.end:
                return False
        return True

    async def vector_search(self, scope: SecurityScope, query: VectorQuery) -> list[VectorHit]:
        await self._enter("vector_search", scope, query)
        if self.vector_script is not None:
            hits = list(self.vector_script(scope, query))
        else:
            scored: list[tuple[float, str, dict[str, Any]]] = []
            for doc in self.chunks.values():
                if not _visible(doc, scope) or not self._passes(doc, query):
                    continue
                score = (1.0 + _cosine(query.vector, doc["embedding"])) / 2.0
                scored.append((score, doc["chunk_id"], doc))
            scored.sort(key=lambda t: (-t[0], t[1]))
            hits = [
                VectorHit(
                    chunk_id=doc["chunk_id"],
                    doc_id=doc["doc_id"],
                    source=doc["source"],
                    event_date=_event_day(doc["event_date"]),
                    text=doc["text"],
                    links=_links(doc),
                    score=score,
                )
                for score, _, doc in scored[: query.limit]
            ]
        self._exit("vector_search")
        return hits

    # -------------------------------------------------------------- hydrate and fetch

    async def hydrate_contacts(
        self, scope: SecurityScope, contact_ids: Sequence[str]
    ) -> list[ContactRef]:
        await self._enter("hydrate_contacts", scope, tuple(contact_ids))
        wanted = set(contact_ids)
        refs = [
            ContactRef(
                contact_id=doc["contact_id"],
                first_name=doc["first_name"],
                last_name=doc["last_name"],
            )
            for cid, doc in sorted(self.contacts.items())
            if cid in wanted and _visible(doc, scope)
        ]
        self._exit("hydrate_contacts")
        return refs

    async def fetch_chunks(self, scope: SecurityScope, chunk_ids: Sequence[str]) -> list[ChunkView]:
        await self._enter("fetch_chunks", scope, tuple(chunk_ids))
        wanted = set(chunk_ids)
        views = [
            ChunkView(
                chunk_id=doc["chunk_id"],
                doc_id=doc["doc_id"],
                source=doc["source"],
                event_date=_event_day(doc["event_date"]),
                text=doc["text"],
                links=_links(doc),
            )
            for cid, doc in sorted(self.chunks.items())
            if cid in wanted and _visible(doc, scope)
        ]
        self._exit("fetch_chunks")
        return views

    # -------------------------------------------------------------- degraded place chunks

    async def chunks_at_place(
        self, scope: SecurityScope, place: LocationFilter
    ) -> list[PlaceChunk]:
        await self._enter("chunks_at_place", scope, place)
        if self.place_chunk_script is not None:
            found = list(self.place_chunk_script(scope, place))
        else:
            wanted = set(place.values)
            found = [
                PlaceChunk(
                    chunk_id=doc["chunk_id"],
                    doc_id=doc["doc_id"],
                    source=doc["source"],
                    event_date=_event_day(doc["event_date"]),
                    text=doc["text"],
                    links=_links(doc),
                    property_type=doc.get("property_type"),
                    features=tuple(doc.get("features") or ()),
                    intent=doc.get("intent"),
                )
                for _, doc in sorted(self.chunks.items())
                if _visible(doc, scope) and doc.get(place.field) in wanted
            ]
        self._exit("chunks_at_place")
        return found


class InMemorySearchLog:
    """Implements ``ports.SearchLog``. Events are kept per ``search_id``."""

    def __init__(
        self,
        *,
        raise_on_write: BaseException | None = None,
        raise_on_event: BaseException | None = None,
        raise_on_get: BaseException | None = None,
    ) -> None:
        self.raise_on_write = raise_on_write
        self.raise_on_event = raise_on_event
        self.raise_on_get = raise_on_get
        self.records: dict[str, SearchRecord] = {}
        self.events: dict[str, list[SearchEvent]] = {}
        self.calls: list[tuple[str, str]] = []

    async def write_search(self, record: SearchRecord) -> None:
        self.calls.append(("write_search", record.search_id))
        if self.raise_on_write is not None:
            raise self.raise_on_write
        self.records[record.search_id] = record
        self.events.setdefault(record.search_id, [])

    async def get_search(self, search_id: str) -> SearchRecord | None:
        self.calls.append(("get_search", search_id))
        if self.raise_on_get is not None:
            raise self.raise_on_get
        record = self.records.get(search_id)
        if record is None:
            return None
        return record.model_copy(update={"events": tuple(self.events.get(search_id, ()))})

    async def append_event(self, search_id: str, event: SearchEvent) -> None:
        self.calls.append(("append_event", search_id))
        if self.raise_on_event is not None:
            raise self.raise_on_event
        if search_id in self.records:  # update_one on a missing id is a no-op in Mongo
            self.events.setdefault(search_id, []).append(event)
