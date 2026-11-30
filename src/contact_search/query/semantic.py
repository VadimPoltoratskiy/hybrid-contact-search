"""The semantic branch of a hybrid search (DESIGN B2-B5, AC-2, AC-5, AC-9). Domain and ports only.

``parse_and_plan`` parses (cache hit or one bounded model call), validates through
``validate_parsed_query`` (SEC-P3), geocodes on the server and derives the hybrid lexical query,
so the service can start the lexical retriever while ``retrieve`` embeds once, runs filtered
vector retrieval with relaxation (the same vector every time), groups chunks and hydrates the
semantic contacts under the scope (D6).

Relaxation keeps a tiered union (S04-AC-50, S04-Q24, ADR-013): every call's hits are tagged
with the call's tier (``len(relaxations)`` when the call is made), and the retrieved chunks are
``tiered_union`` of all calls, capped at ``VECTOR_LIMIT``. The stop test still reads the latest
call's hits only, so the steps, the call count and the single query vector are unchanged
(S04-AC-53).

Query-side gazetteer fallback (S04-AC-54..S04-AC-58, ADR-009 amendment 2026-11-29): when the
validated parse (cached or fresh) yields no location, because ``location_text`` is absent, did not
geocode or the parse was malformed, the normalised query is scanned with
``Geocoder.find_places`` and ``first_place_mention`` picks one place (fine first, then coarse,
each in text order). That place builds the same ``LocationPlan`` as a model location. A model
location that geocodes is never overridden, the scanned text only selects gazetteer entries
(never another plan field or the scope, SEC-P3), the cached parse stays as validated, and no
model, embed or vector call is added. ``location_source`` records which path supplied it.

Failures: a model or embedder failure, a bad vector or any vector-store error returns
``Degraded``; a hydration ``StoreError`` propagates (503). Both bounds (``parse_timeout_ms`` on
the parse call, ``search_timeout_ms`` on the whole branch) give ``Degraded(cause="timeout")``.

Parse-timeout resilience (S04-AC-63, S04-AC-66, ADR-014): the parse and the embedding calls run
through ``call_until``, which abandons a call at its bound without waiting for it to unwind, so
a slow or stubborn model never delays the degraded response; the abandoned result is never read,
validated or cached. ``scan_location`` is the S04-AC-54 scan shared with the degraded branch,
and ``place_lexical_query`` builds that branch's scoped place query (a 2000 m circle for a fine
place, the zip or city equality for a coarse one), never with a name, email or phone value.
"""

import asyncio
import logging
from collections.abc import Coroutine
from dataclasses import dataclass
from datetime import date
from typing import Any, Final, Literal

from contact_search.domain.contracts import RelaxationStep
from contact_search.domain.filters import (
    GEO_RADIUS_M,
    LocationPlan,
    embed_text,
    first_place_mention,
    location_filter,
    validate_parsed_query,
    validate_query_vector,
)
from contact_search.domain.fusion import Grouping, TieredHit, group_chunks, tiered_union
from contact_search.domain.models import (
    ContactRef,
    GeoCircle,
    GeoMatch,
    LexicalQuery,
    ParsedQuery,
    SecurityScope,
    VectorQuery,
)
from contact_search.domain.relaxation import RELAXATION_THRESHOLD, apply_step, plan_steps
from contact_search.ports import ChatModel, Embedder, Geocoder, SearchStore
from contact_search.query.parse_cache import ParseCache

LEXICAL_LIMIT: Final = 50
NUM_CANDIDATES: Final = 200
VECTOR_LIMIT: Final = 50

logger = logging.getLogger("contact_search.query")

type DegradeCause = Literal["timeout", "error"]
type LocationSource = Literal["model", "gazetteer_fallback"]


def log_event(level: int, event: str, **fields: object) -> None:
    """One structured record on ``contact_search.query``; fields never carry text or tokens."""
    logger.log(level, event, extra={"event": event, **fields})


# Abandoned calls: asyncio keeps tasks only weakly, so each is held here until it finishes.
_ABANDONED: set[asyncio.Task[Any]] = set()


def _forget(task: asyncio.Task[Any]) -> None:
    _ABANDONED.discard(task)
    if not task.cancelled():
        task.exception()  # consumed, never read: no "exception was never retrieved"


def _abandon(task: asyncio.Task[Any]) -> None:
    task.cancel()
    _ABANDONED.add(task)
    task.add_done_callback(_forget)


async def call_until[T](call: Coroutine[Any, Any, T], *, deadline: float) -> T:
    """Await ``call`` until the loop time ``deadline``; past it, abandon it (S04-AC-66).

    The call runs as a task. Done in time: its result is returned, or its exception re-raised.
    Not done: it is cancelled without being awaited, kept referenced until it finishes, its late
    result or exception is discarded, and ``TimeoutError`` is raised. A cancelled waiter abandons
    the call the same way and re-raises.
    """
    loop = asyncio.get_running_loop()
    task = loop.create_task(call)
    try:
        done, _ = await asyncio.wait({task}, timeout=max(0.0, deadline - loop.time()))
    except BaseException:
        _abandon(task)
        raise
    if task not in done:
        _abandon(task)
        raise TimeoutError
    return task.result()


@dataclass(frozen=True)
class SearchPlan:
    parsed: ParsedQuery
    malformed: bool
    location: LocationPlan | None
    lexical: LexicalQuery | None
    text: str  # the text to embed
    location_source: LocationSource | None  # None exactly when ``location`` is None


@dataclass(frozen=True)
class Degraded:
    cause: DegradeCause
    stage: str
    plan: SearchPlan | None = None


@dataclass(frozen=True)
class SemanticOutcome:
    parsed: ParsedQuery
    location_plan: LocationPlan | None
    lexical_spec: LexicalQuery | None
    vector_spec: VectorQuery
    hits: tuple[TieredHit, ...]  # the tiered union of every call (S04-AC-50)
    relaxations: tuple[RelaxationStep, ...]
    grouping: Grouping
    hydrated: tuple[ContactRef, ...]
    embed_calls: int
    vector_calls: int
    location_source: LocationSource | None


class SemanticBranch:
    def __init__(
        self,
        store: SearchStore,
        chat: ChatModel,
        embedder: Embedder,
        geocoder: Geocoder,
        *,
        parse_timeout_ms: int,
        search_timeout_ms: int,
        embed_dims: int,
        link_confidence_min: float,
        today: date,
        cache: ParseCache | None = None,
    ) -> None:
        self._store = store
        self._chat = chat
        self._embedder = embedder
        self._geocoder = geocoder
        self._parse_timeout_ms = parse_timeout_ms
        self._search_timeout_ms = search_timeout_ms
        self._embed_dims = embed_dims
        self._link_min = link_confidence_min
        self._today = today
        self._cache = cache if cache is not None else ParseCache()

    def deadline(self) -> float:
        """The loop time by which the whole semantic path must finish (S04-AC-35)."""
        return asyncio.get_running_loop().time() + self._search_timeout_ms / 1000

    def _degrade(
        self, cause: DegradeCause, stage: str, search_id: str, plan: SearchPlan | None = None
    ) -> Degraded:
        log_event(logging.WARNING, "search_degraded", search_id=search_id, cause=cause, stage=stage)
        return Degraded(cause=cause, stage=stage, plan=plan)

    # -------------------------------------------------------------- parse and plan

    async def parse_and_plan(
        self, normalized: str, *, search_id: str, deadline: float
    ) -> SearchPlan | Degraded:
        if self._parse_timeout_ms <= 0:  # asyncio.timeout(0) would let a fast call finish
            return self._degrade("timeout", "parse", search_id)
        parsed = self._cache.get(normalized, self._today)
        malformed = False
        if parsed is None:
            loop = asyncio.get_running_loop()
            parse_deadline = min(deadline, loop.time() + self._parse_timeout_ms / 1000)
            try:
                raw = await call_until(
                    self._chat.parse_query(normalized, today=self._today),
                    deadline=parse_deadline,
                )
            except TimeoutError:
                return self._degrade("timeout", "parse", search_id)
            except Exception:  # ModelError or any provider failure: degrade, never 500
                return self._degrade("error", "parse", search_id)
            result = validate_parsed_query(raw, today=self._today)
            for drop in result.drops:
                log_event(
                    logging.INFO,
                    "parse_field_dropped",
                    search_id=search_id,
                    field=drop.field,
                    reason=drop.reason,
                )
            if result.malformed:
                log_event(logging.INFO, "parse_malformed", search_id=search_id, reason="malformed")
            else:
                self._cache.put(normalized, self._today, result.parsed)
            parsed = result.parsed
            malformed = result.malformed

        location: LocationPlan | None = None
        source: LocationSource | None = None
        if parsed.location_text is not None:
            try:
                async with asyncio.timeout_at(deadline):
                    location = await self._locate(parsed.location_text)
            except TimeoutError:
                return self._degrade("timeout", "geocode", search_id)
            if location is None:
                log_event(
                    logging.INFO,
                    "parse_field_dropped",
                    search_id=search_id,
                    field="location_text",
                    reason="not_geocodable",
                )
            else:
                source = "model"
        if location is None:  # S04-AC-54: scan the same normalised text the parse saw
            try:
                async with asyncio.timeout_at(deadline):
                    location = await self.scan_location(normalized, search_id=search_id)
            except TimeoutError:
                return self._degrade("timeout", "geocode", search_id)
            if location is not None:
                source = "gazetteer_fallback"
        return SearchPlan(
            parsed=parsed,
            malformed=malformed,
            location=location,
            lexical=_hybrid_lexical(parsed, location),
            text=embed_text(parsed, normalized),
            location_source=source,
        )

    async def scan_location(self, normalized: str, *, search_id: str) -> LocationPlan | None:
        """The place of the normalised text, fine first (S04-AC-54), or ``None``.

        The text only selects gazetteer entries (SEC-P3). Shared by the S04-AC-54 fallback and
        the degraded branch (S04-AC-63). A scan error is "no mentions"; ``TimeoutError``
        propagates to the caller's bound.
        """
        match = first_place_mention(await self._scan(normalized, search_id))
        return location_filter(match) if match is not None else None

    async def _scan(self, normalized: str, search_id: str) -> list[GeoMatch]:
        """The gazetteer mentions in text order; none when the scan fails (S04-AC-54)."""
        try:
            return list(await self._geocoder.find_places(normalized))
        except TimeoutError:
            raise
        except Exception:  # GeocoderError or any failure: no fallback location, never degraded
            log_event(
                logging.INFO,
                "location_fallback_unavailable",
                search_id=search_id,
                reason="geocoder_error",
            )
            return []

    async def _locate(self, text: str) -> LocationPlan | None:
        match: GeoMatch | None
        try:
            match = await self._geocoder.geocode(text)
        except TimeoutError:
            raise
        except Exception:  # GeocoderError or any failure drops the location (S04-AC-21)
            match = None
        return location_filter(match) if match is not None else None

    # -------------------------------------------------------------- retrieve

    async def retrieve(
        self, scope: SecurityScope, plan: SearchPlan, *, search_id: str, deadline: float
    ) -> SemanticOutcome | Degraded:
        stage = "embed"
        embed_calls = 0
        vector_calls = 0
        try:
            async with asyncio.timeout_at(deadline):
                try:
                    embed_calls += 1
                    raw_vector = await call_until(
                        self._embedder.embed_query(plan.text), deadline=deadline
                    )
                except TimeoutError:
                    raise
                except Exception:
                    return self._degrade("error", "embed", search_id, plan)
                vector = validate_query_vector(raw_vector, dims=self._embed_dims)
                if vector is None:
                    return self._degrade("error", "embed", search_id, plan)

                stage = "vector"
                spec = VectorQuery(
                    vector=vector,
                    location=plan.location.vector if plan.location is not None else None,
                    features=plan.parsed.property.features,
                    timeframe=plan.parsed.timeframe,
                    num_candidates=NUM_CANDIDATES,
                    limit=VECTOR_LIMIT,
                )
                relaxations: list[RelaxationStep] = []
                tagged: list[TieredHit] = []
                try:
                    vector_calls += 1
                    hits = await self._store.vector_search(scope, spec)
                    tagged.extend(TieredHit(tier=len(relaxations), hit=h) for h in hits)
                    for step in plan_steps(spec, plan.location):
                        if len(hits) >= RELAXATION_THRESHOLD:  # the latest call, never the union
                            break
                        spec = apply_step(spec, step, plan.location)
                        relaxations.append(step)
                        vector_calls += 1
                        hits = await self._store.vector_search(scope, spec)
                        tagged.extend(TieredHit(tier=len(relaxations), hit=h) for h in hits)
                except TimeoutError:
                    raise
                except Exception:  # StoreError, an index not queryable, any driver failure
                    return self._degrade("error", "vector", search_id, plan)

                union = tiered_union(tagged, limit=VECTOR_LIMIT)
                stage = "hydrate"
                grouping = group_chunks(union, link_min=self._link_min)
                ids = sorted(grouping.contacts)
                refs = await self._store.hydrate_contacts(scope, ids) if ids else []
        except TimeoutError:
            return self._degrade("timeout", stage, search_id, plan)

        hydrated: dict[str, ContactRef] = {}
        for ref in refs:
            if ref.contact_id in grouping.contacts:
                hydrated.setdefault(ref.contact_id, ref)
        return SemanticOutcome(
            parsed=plan.parsed,
            location_plan=plan.location,
            lexical_spec=plan.lexical,
            vector_spec=spec,
            hits=union,
            relaxations=tuple(relaxations),
            grouping=grouping,
            hydrated=tuple(hydrated[cid] for cid in sorted(hydrated)),
            embed_calls=embed_calls,
            vector_calls=vector_calls,
            location_source=plan.location_source,
        )

    async def run(
        self, scope: SecurityScope, normalized: str, *, search_id: str
    ) -> SemanticOutcome | Degraded:
        deadline = self.deadline()
        plan = await self.parse_and_plan(normalized, search_id=search_id, deadline=deadline)
        if isinstance(plan, Degraded):
            return plan
        return await self.retrieve(scope, plan, search_id=search_id, deadline=deadline)


def place_lexical_query(location: LocationPlan) -> LexicalQuery:
    """The degraded branch's place query (S04-AC-63, S04-AC-67, ADR-014).

    A fine place gives the 2000 m ``geoWithin`` circle, a coarse place its zip or city equality
    as the only condition. Never a name, email or phone value.
    """
    if location.lexical_point is not None:
        lat, lng = location.lexical_point
        return LexicalQuery(
            near=GeoCircle(lat=lat, lng=lng, radius_m=GEO_RADIUS_M), limit=LEXICAL_LIMIT
        )
    return LexicalQuery(coarse=location.lexical_equality, limit=LEXICAL_LIMIT)


def _hybrid_lexical(parsed: ParsedQuery, location: LocationPlan | None) -> LexicalQuery | None:
    """The hybrid lexical query, or ``None`` when ``should`` would be empty (S04-AC-10)."""
    near: GeoCircle | None = None
    if location is not None and location.lexical_point is not None:
        lat, lng = location.lexical_point
        near = GeoCircle(lat=lat, lng=lng, radius_m=GEO_RADIUS_M)
    if parsed.name_fragment is None and near is None:
        return None
    return LexicalQuery(
        name_text=parsed.name_fragment,
        near=near,
        coarse=location.lexical_equality if location is not None else None,
        limit=LEXICAL_LIMIT,
    )
