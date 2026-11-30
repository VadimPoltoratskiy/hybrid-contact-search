"""Search orchestration (DESIGN B1-B7, D9, ADR-011): routing, baseline, hybrid fusion, record.

``search`` is the HTTP path (hybrid plus one search-record write). ``run`` is the in-process
eval path (S04-AC-46): the same pipeline in ``lexical``, ``semantic`` or ``hybrid`` mode, with
an applied-filter trace and no record write.

The lexical baseline (D9, A.7) is one function, reused by the name, email and phone classes,
flag off, every degraded search and eval lexical mode. It never awaits ``ChatModel`` or
``Embedder`` (P1-LEX). Every store call carries the scope built from the auth context
(SEC-P2); nothing parsed from the query or the model output can change it (S04-AC-7).

A degraded hybrid search (AC-9, S04-AC-63..S04-AC-68, ADR-014) uses no parse output: it scans
the normalised query for a gazetteer place in a fresh ``search_timeout_ms`` window. With a place
and content derived from the query text by the vocabulary rules alone (S04-AC-69, S04-AC-70), it
runs the scoped place chunk lookup next to the unchanged baseline and fuses the two with
``fuse_degraded_chunks``; chunk contacts carry evidence and unlinked chunks become leads
(S04-AC-71..S04-AC-75, S04-AC-79, ADR-015). A failed lookup falls back to the place lexical query
(S04-AC-76). A place with no derived content runs one scoped place lexical query next to the
baseline and fuses the two with ``fuse_degraded_place``. No place, or a failed place query,
gives exactly the baseline. No model, embedding or vector call is made there, and nothing of this
runs off the degraded hybrid path (S04-AC-77).
"""

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, Literal

from contact_search.domain.contracts import QueryClass
from contact_search.domain.filters import LocationPlan, derive_rule_content
from contact_search.domain.fusion import (
    FusedEntry,
    LexicalFusion,
    choose_lexical_fusion,
    fuse_degraded_chunks,
    fuse_degraded_place,
    has_content_beyond_place,
    lexical_ranking,
    place_evidence,
    place_leads,
    possible_new_leads,
    rrf,
    semantic_ranking,
    top_evidence,
)
from contact_search.domain.models import (
    AuthContext,
    LexicalHit,
    LexicalQuery,
    LocationFilter,
    ParsedQuery,
    SearchRecord,
    SearchRecordResult,
    SearchResponse,
    SearchResult,
    SecurityScope,
)
from contact_search.domain.normalize import normalize_email, normalize_phone
from contact_search.domain.router import classify, normalize_query
from contact_search.domain.security import scope_as_dict, scope_from_auth, scope_is_empty
from contact_search.ports import ChatModel, Embedder, Geocoder, SearchLog, SearchStore
from contact_search.query.degraded import ChunkLookup, chunk_lookup
from contact_search.query.parse_cache import ParseCache
from contact_search.query.semantic import (
    LEXICAL_LIMIT,
    Degraded,
    LocationSource,
    SearchPlan,
    SemanticBranch,
    SemanticOutcome,
    call_until,
    log_event,
    place_lexical_query,
)
from contact_search.query.warmup import warm_up_models

type Mode = Literal["lexical", "semantic", "hybrid"]
MODES: Final[frozenset[str]] = frozenset({"lexical", "semantic", "hybrid"})


class InvalidQuery(Exception):
    """The query is too long, or empty after normalisation (S04-AC-11). Carries no text."""


@dataclass(frozen=True)
class QuerySettings:
    """The query-side settings, mapped from ``Settings`` by bootstrap (ARCH-06)."""

    semantic_enabled: bool = True
    parse_timeout_ms: int = 200
    search_timeout_ms: int = 1000
    rrf_k: int = 60
    link_confidence_min: float = 0.9
    query_max_len: int = 300
    embed_dims: int = 512


@dataclass(frozen=True)
class ModeRun:
    response: SearchResponse
    trace: dict[str, object]


@dataclass(frozen=True)
class _Run:
    response: SearchResponse
    scope: SecurityScope
    normalized: str
    filter: dict[str, object] | None
    location_source: LocationSource | None


def baseline_query(normalized: str) -> LexicalQuery:
    """The D9 baseline: fuzzy names plus email and phone equality when they normalise."""
    return LexicalQuery(
        name_text=normalized,
        email=normalize_email(normalized),
        phone=normalize_phone(normalized),
        limit=LEXICAL_LIMIT,
    )


def _full_name(first: str, last: str) -> str:
    return " ".join(part for part in (first, last) if part)


def _filter_trace(parsed: ParsedQuery, location: LocationFilter | None) -> dict[str, object]:
    timeframe = parsed.timeframe
    return {
        "name_fragment": parsed.name_fragment,
        "location": {location.field: list(location.values)} if location is not None else None,
        "property": {
            "type": parsed.property.type,
            "beds": parsed.property.beds,
            "features": list(parsed.property.features),
        },
        "intent": parsed.intent,
        "timeframe": (
            {"from": timeframe.start.isoformat(), "to": timeframe.end.isoformat()}
            if timeframe is not None
            else None
        ),
        "semantic_text": parsed.semantic_text,
    }


def _plan_trace(plan: SearchPlan | None) -> dict[str, object] | None:
    if plan is None:
        return None
    return _filter_trace(plan.parsed, plan.location.vector if plan.location is not None else None)


def _plan_source(plan: SearchPlan | None) -> LocationSource | None:
    return plan.location_source if plan is not None else None


def _lexical_response(
    fused: list[FusedEntry],
    hits: list[LexicalHit],
    search_id: str,
    query_class: QueryClass,
    *,
    degraded: bool,
) -> SearchResponse:
    """A response from lexical hits only: no semantic rank, evidence, leads or relaxations."""
    names: dict[str, str] = {}
    for hit in hits:
        names.setdefault(hit.contact_id, _full_name(hit.first_name, hit.last_name))
    results = tuple(
        SearchResult(
            contact_id=e.contact_id,
            name=names[e.contact_id],
            score=e.score,
            lexical_rank=e.lexical_rank,
            semantic_rank=None,
            evidence=(),
        )
        for e in fused
    )
    return SearchResponse(
        search_id=search_id,
        query_class=query_class,
        degraded=degraded,
        relaxations=(),
        results=results,
        possible_new_leads=(),
    )


class SearchService:
    def __init__(
        self,
        store: SearchStore,
        log: SearchLog,
        chat: ChatModel,
        embedder: Embedder,
        geocoder: Geocoder,
        *,
        settings: QuerySettings,
        today: date,
        now: Callable[[], datetime],
        exclusion_terms: frozenset[str],
        cache: ParseCache | None = None,
    ) -> None:
        self._store = store
        self._log = log
        self._chat = chat
        self._embedder = embedder
        self._today = today
        self._settings = settings
        self._now = now
        self._exclusion_terms = exclusion_terms
        self._branch = SemanticBranch(
            store,
            chat,
            embedder,
            geocoder,
            parse_timeout_ms=settings.parse_timeout_ms,
            search_timeout_ms=settings.search_timeout_ms,
            embed_dims=settings.embed_dims,
            link_confidence_min=settings.link_confidence_min,
            today=today,
            cache=cache,
        )

    # -------------------------------------------------------------- entry points

    async def search(self, auth: AuthContext, raw_query: str) -> SearchResponse:
        run = await self._execute(auth, raw_query, "hybrid")
        await self._record(auth, run)
        return run.response

    async def run(self, auth: AuthContext, raw_query: str, mode: Mode) -> ModeRun:
        result = await self._execute(auth, raw_query, mode)
        trace: dict[str, object] = {
            "scope": scope_as_dict(result.scope),
            "filter": result.filter,
            "location_source": result.location_source,
            "relaxations": list(result.response.relaxations),
        }
        return ModeRun(response=result.response, trace=trace)

    async def warm_up(self) -> None:
        """The startup warm-up (S04-AC-59..S04-AC-62): one bounded parse and embedding call.

        A no-op with the semantic flag off (S04-AC-62). Never touches the store, the search log
        or the parse cache, and never raises for a model timeout or error (S04-AC-60, S04-AC-61).
        """
        if not self._settings.semantic_enabled:
            return
        await warm_up_models(self._chat, self._embedder, today=self._today)

    # -------------------------------------------------------------- pipeline

    async def _execute(self, auth: AuthContext, raw_query: str, mode: Mode) -> _Run:
        if mode not in MODES:
            raise ValueError("unknown mode")
        if len(raw_query) > self._settings.query_max_len:
            raise InvalidQuery("invalid query")
        normalized = normalize_query(raw_query)
        if not normalized:
            raise InvalidQuery("invalid query")
        search_id = secrets.token_hex(16)
        scope = scope_from_auth(auth)
        query_class = classify(normalized, self._exclusion_terms)

        if scope_is_empty(scope):  # fail closed: no store call, no model call (S04-AC-4)
            empty = SearchResponse(
                search_id=search_id,
                query_class=query_class,
                degraded=False,
                relaxations=(),
                results=(),
                possible_new_leads=(),
            )
            return _Run(
                response=empty,
                scope=scope,
                normalized=normalized,
                filter=None,
                location_source=None,
            )

        if mode == "semantic":
            return await self._semantic_only(scope, normalized, search_id, query_class)
        use_baseline = (
            mode == "lexical" or not self._settings.semantic_enabled or query_class != "descriptive"
        )
        if use_baseline:
            response = await self._baseline(
                scope, normalized, search_id, query_class, degraded=False
            )
            return _Run(
                response=response,
                scope=scope,
                normalized=normalized,
                filter=None,
                location_source=None,
            )
        return await self._hybrid(scope, normalized, search_id, query_class)

    async def _baseline(
        self,
        scope: SecurityScope,
        normalized: str,
        search_id: str,
        query_class: QueryClass,
        *,
        degraded: bool,
    ) -> SearchResponse:
        hits = await self._store.lexical_search(scope, baseline_query(normalized))
        fused = rrf(lexical_ranking(hits), [], k=self._settings.rrf_k)
        return _lexical_response(fused, hits, search_id, query_class, degraded=degraded)

    async def _hybrid(
        self, scope: SecurityScope, normalized: str, search_id: str, query_class: QueryClass
    ) -> _Run:
        deadline = self._branch.deadline()
        plan = await self._branch.parse_and_plan(normalized, search_id=search_id, deadline=deadline)
        if isinstance(plan, Degraded):
            return await self._degraded(scope, normalized, search_id)

        lex_task: asyncio.Task[list[LexicalHit]] | None = None
        if plan.lexical is not None:  # skipped when `should` would be empty (S04-AC-10)
            lex_task = asyncio.create_task(self._store.lexical_search(scope, plan.lexical))
        sem_task = asyncio.create_task(
            self._branch.retrieve(scope, plan, search_id=search_id, deadline=deadline)
        )
        tasks: list[asyncio.Task[Any]] = [sem_task] if lex_task is None else [lex_task, sem_task]
        try:
            lex_hits = await lex_task if lex_task is not None else []
            outcome = await sem_task
        finally:  # a lexical StoreError cancels the semantic task, then propagates (S04-AC-37)
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        if isinstance(outcome, Degraded):
            return await self._degraded(scope, normalized, search_id)
        # The validated, unrelaxed parse and the built lexical clauses (S04-AC-49).
        response = self._fuse(
            outcome,
            lex_hits,
            search_id,
            query_class,
            lexical_fusion=choose_lexical_fusion(outcome.parsed, outcome.lexical_spec),
        )
        trace = _filter_trace(outcome.parsed, outcome.vector_spec.location)
        return _Run(
            response=response,
            scope=scope,
            normalized=normalized,
            filter=trace,
            location_source=outcome.location_source,
        )

    async def _degraded(self, scope: SecurityScope, normalized: str, search_id: str) -> _Run:
        """The degraded hybrid response (AC-9, S04-AC-34, S04-AC-63..S04-AC-79, ADR-014, ADR-015).

        Reached only from ``_hybrid`` after the cause was logged; no field of the parse output,
        the abandoned plan or the parse cache is read (SEC-P3). The content comes from the
        normalised text by the vocabulary rules alone. The scan and the side query (chunk lookup
        or place query) share one fresh ``search_timeout_ms`` window; the baseline call stays
        unbounded as on every other path.
        """
        loop = asyncio.get_running_loop()
        window = loop.time() + self._settings.search_timeout_ms / 1000
        location = None
        try:
            async with asyncio.timeout_at(window):
                location = await self._branch.scan_location(normalized, search_id=search_id)
        except TimeoutError as exc:
            self._place_unavailable(search_id, "scan", exc)
        if location is None:
            return await self._degraded_baseline(scope, normalized, search_id)

        content = derive_rule_content(normalized, today=self._today)
        if not has_content_beyond_place(content):  # S04-AC-63 unchanged (S04-AC-70)
            place_task = asyncio.create_task(self._place_hits(scope, location, deadline=window))
            base_hits = await self._degraded_base_hits(scope, normalized, place_task)
            return await self._place_response(
                scope, normalized, search_id, location, base_hits, place_task
            )

        lookup_task = asyncio.create_task(
            self._chunk_lookup(scope, location, content, deadline=window)
        )
        base_hits = await self._degraded_base_hits(scope, normalized, lookup_task)
        try:
            lookup = await lookup_task
        except Exception as exc:  # store error, unmappable document or the bound (S04-AC-76)
            log_event(
                logging.WARNING,
                "degraded_chunk_lookup_failed",
                search_id=search_id,
                cause="timeout" if isinstance(exc, TimeoutError) else "error",
                error_type=type(exc).__name__,
            )
            fallback = loop.time() + self._settings.search_timeout_ms / 1000
            return await self._place_response(
                scope,
                normalized,
                search_id,
                location,
                base_hits,
                self._place_hits(scope, location, deadline=fallback),
            )
        response = self._chunk_response(lookup, base_hits, search_id)
        return _Run(
            response=response,
            scope=scope,
            normalized=normalized,
            filter=_filter_trace(content, lookup.place),
            location_source="gazetteer_fallback",
        )

    async def _degraded_base_hits(
        self, scope: SecurityScope, normalized: str, side: asyncio.Task[Any]
    ) -> list[LexicalHit]:
        """The unchanged baseline call next to ``side``.

        A baseline exception cancels and gathers ``side`` and propagates (S04-AC-37: a 503).
        """
        try:
            return await self._store.lexical_search(scope, baseline_query(normalized))
        except BaseException:
            side.cancel()
            await asyncio.gather(side, return_exceptions=True)
            raise

    async def _place_response(
        self,
        scope: SecurityScope,
        normalized: str,
        search_id: str,
        location: LocationPlan,
        base_hits: list[LexicalHit],
        place_call: Awaitable[list[LexicalHit]],
    ) -> _Run:
        """Baseline plus the place set (S04-AC-64), or the baseline alone when the place query
        fails (S04-AC-65). Shared by the no-content path and the S04-AC-76 fallback."""
        try:
            place_hits = await place_call
        except Exception as exc:  # a store error or the bound: baseline only (S04-AC-65)
            self._place_unavailable(search_id, "place_query", exc)
            fused = rrf(lexical_ranking(base_hits), [], k=self._settings.rrf_k)
            response = _lexical_response(fused, base_hits, search_id, "descriptive", degraded=True)
            return _Run(
                response=response,
                scope=scope,
                normalized=normalized,
                filter=None,
                location_source=None,
            )
        fused = fuse_degraded_place(
            lexical_ranking(base_hits),
            [h.contact_id for h in place_hits],
            k=self._settings.rrf_k,
        )
        response = _lexical_response(
            fused, [*base_hits, *place_hits], search_id, "descriptive", degraded=True
        )
        return _Run(
            response=response,
            scope=scope,
            normalized=normalized,
            filter=_filter_trace(ParsedQuery(), location.vector),
            location_source="gazetteer_fallback",
        )

    async def _chunk_lookup(
        self,
        scope: SecurityScope,
        location: LocationPlan,
        content: ParsedQuery,
        *,
        deadline: float,
    ) -> ChunkLookup:
        """The place chunk lookup (S04-AC-71..S04-AC-74), abandoned at ``deadline``.

        Created only when this task runs, so a task cancelled before it starts leaves no
        un-awaited coroutine behind.
        """
        lookup = chunk_lookup(
            self._store,
            scope,
            location,
            content,
            link_min=self._settings.link_confidence_min,
        )
        return await call_until(lookup, deadline=deadline)

    def _chunk_response(
        self, lookup: ChunkLookup, base_hits: list[LexicalHit], search_id: str
    ) -> SearchResponse:
        """Baseline fused with the chunk-contact list (S04-AC-74, S04-AC-75, S04-Q31)."""
        names: dict[str, str] = {}
        for hit in base_hits:
            names.setdefault(hit.contact_id, _full_name(hit.first_name, hit.last_name))
        for ref in lookup.hydrated:
            names.setdefault(ref.contact_id, _full_name(ref.first_name, ref.last_name))
        chunk_contacts = set(lookup.ranking)
        fused = fuse_degraded_chunks(
            lexical_ranking(base_hits), lookup.ranking, k=self._settings.rrf_k
        )
        results = tuple(
            SearchResult(
                contact_id=e.contact_id,
                name=names[e.contact_id],
                score=e.score,
                lexical_rank=e.lexical_rank,
                semantic_rank=None,
                evidence=(
                    place_evidence(lookup.grouping.contacts[e.contact_id])
                    if e.contact_id in chunk_contacts
                    else ()
                ),
            )
            for e in fused
        )
        return SearchResponse(
            search_id=search_id,
            query_class="descriptive",
            degraded=True,
            relaxations=(),
            results=results,
            possible_new_leads=place_leads(lookup.grouping),
        )

    async def _place_hits(
        self, scope: SecurityScope, location: LocationPlan, *, deadline: float
    ) -> list[LexicalHit]:
        """The scoped place query (S04-AC-63), abandoned at ``deadline``.

        The store call is created only when this task runs, so a task cancelled before it
        starts leaves no un-awaited coroutine behind.
        """
        query = place_lexical_query(location)
        return await call_until(self._store.lexical_search(scope, query), deadline=deadline)

    async def _degraded_baseline(
        self, scope: SecurityScope, normalized: str, search_id: str
    ) -> _Run:
        """The baseline with ``degraded`` true and ``query_class`` descriptive (S04-AC-65)."""
        response = await self._baseline(scope, normalized, search_id, "descriptive", degraded=True)
        return _Run(
            response=response,
            scope=scope,
            normalized=normalized,
            filter=None,
            location_source=None,
        )

    @staticmethod
    def _place_unavailable(search_id: str, stage: str, exc: Exception) -> None:
        log_event(
            logging.WARNING,
            "degraded_place_unavailable",
            search_id=search_id,
            stage=stage,
            cause="timeout" if isinstance(exc, TimeoutError) else "error",
            error_type=type(exc).__name__,
        )

    async def _semantic_only(
        self, scope: SecurityScope, normalized: str, search_id: str, query_class: QueryClass
    ) -> _Run:
        """Eval ``semantic`` mode: router bypassed, no lexical list, no lexical fallback."""
        outcome = await self._branch.run(scope, normalized, search_id=search_id)
        if isinstance(outcome, Degraded):
            empty = SearchResponse(
                search_id=search_id,
                query_class=query_class,
                degraded=True,
                relaxations=(),
                results=(),
                possible_new_leads=(),
            )
            return _Run(
                response=empty,
                scope=scope,
                normalized=normalized,
                filter=_plan_trace(outcome.plan),
                location_source=_plan_source(outcome.plan),
            )
        response = self._fuse(outcome, [], search_id, query_class)
        trace = _filter_trace(outcome.parsed, outcome.vector_spec.location)
        return _Run(
            response=response,
            scope=scope,
            normalized=normalized,
            filter=trace,
            location_source=outcome.location_source,
        )

    def _fuse(
        self,
        outcome: SemanticOutcome,
        lex_hits: list[LexicalHit],
        search_id: str,
        query_class: QueryClass,
        *,
        lexical_fusion: LexicalFusion = "positional",
    ) -> SearchResponse:
        hydrated = {ref.contact_id: ref for ref in outcome.hydrated}
        names: dict[str, str] = {}
        for hit in lex_hits:
            names.setdefault(hit.contact_id, _full_name(hit.first_name, hit.last_name))
        for cid, ref in hydrated.items():
            names.setdefault(cid, _full_name(ref.first_name, ref.last_name))
        fused = rrf(
            lexical_ranking(lex_hits),
            semantic_ranking(outcome.grouping, hydrated),
            k=self._settings.rrf_k,
            lexical_fusion=lexical_fusion,
        )
        results = tuple(
            SearchResult(
                contact_id=e.contact_id,
                name=names[e.contact_id],
                score=e.score,
                lexical_rank=e.lexical_rank,
                semantic_rank=e.semantic_rank,
                evidence=(
                    top_evidence(outcome.grouping.contacts[e.contact_id].chunks)
                    if e.semantic_rank is not None
                    else ()
                ),
            )
            for e in fused
        )
        return SearchResponse(
            search_id=search_id,
            query_class=query_class,
            degraded=False,
            relaxations=outcome.relaxations,
            results=results,
            possible_new_leads=possible_new_leads(outcome.grouping),
        )

    # -------------------------------------------------------------- search record (B7, D12)

    async def _record(self, auth: AuthContext, run: _Run) -> None:
        response = run.response
        record = SearchRecord(
            search_id=response.search_id,
            user_id=auth.user_id,
            tenant_id=auth.tenant_id,
            created_at=self._now(),
            query_class=response.query_class,
            degraded=response.degraded,
            relaxations=response.relaxations,
            query_text=run.normalized if response.query_class == "descriptive" else None,
            results=tuple(
                SearchRecordResult(
                    contact_id=r.contact_id,
                    evidence_chunk_ids=tuple(p.chunk_id for p in r.evidence),
                )
                for r in response.results
            ),
            possible_new_lead_chunk_ids=tuple(p.chunk_id for p in response.possible_new_leads),
        )
        try:
            await self._log.write_search(record)
        except Exception as exc:  # the response is still returned (S04-AC-40)
            log_event(
                logging.WARNING,
                "search_log_write_failed",
                search_id=response.search_id,
                error_type=type(exc).__name__,
            )
