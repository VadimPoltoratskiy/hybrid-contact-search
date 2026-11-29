"""Search orchestration (DESIGN B1-B7, D9, ADR-011): routing, baseline, hybrid fusion, record.

``search`` is the HTTP path (hybrid plus one search-record write). ``run`` is the in-process
eval path (S04-AC-46): the same pipeline in ``lexical``, ``semantic`` or ``hybrid`` mode, with
an applied-filter trace and no record write.

The lexical baseline (D9, A.7) is one function, reused by the name, email and phone classes,
flag off, every degraded search and eval lexical mode. It never awaits ``ChatModel`` or
``Embedder`` (P1-LEX). Every store call carries the scope built from the auth context
(SEC-P2); nothing parsed from the query or the model output can change it (S04-AC-7).
"""

import asyncio
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, Literal

from contact_search.domain.contracts import QueryClass
from contact_search.domain.fusion import (
    LexicalFusion,
    choose_lexical_fusion,
    lexical_ranking,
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
from contact_search.query.parse_cache import ParseCache
from contact_search.query.semantic import (
    LEXICAL_LIMIT,
    Degraded,
    LocationSource,
    SearchPlan,
    SemanticBranch,
    SemanticOutcome,
    log_event,
)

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
        names: dict[str, str] = {}
        for hit in hits:
            names.setdefault(hit.contact_id, _full_name(hit.first_name, hit.last_name))
        fused = rrf(lexical_ranking(hits), [], k=self._settings.rrf_k)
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

    async def _hybrid(
        self, scope: SecurityScope, normalized: str, search_id: str, query_class: QueryClass
    ) -> _Run:
        deadline = self._branch.deadline()
        plan = await self._branch.parse_and_plan(normalized, search_id=search_id, deadline=deadline)
        if isinstance(plan, Degraded):
            return await self._degraded(scope, normalized, search_id, plan)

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
            return await self._degraded(scope, normalized, search_id, outcome)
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

    async def _degraded(
        self, scope: SecurityScope, normalized: str, search_id: str, degraded: Degraded
    ) -> _Run:
        """The baseline with ``degraded`` true and ``query_class`` descriptive (S04-AC-34)."""
        response = await self._baseline(scope, normalized, search_id, "descriptive", degraded=True)
        return _Run(
            response=response,
            scope=scope,
            normalized=normalized,
            filter=_plan_trace(degraded.plan),
            location_source=_plan_source(degraded.plan),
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
