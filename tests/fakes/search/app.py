"""Test harness: ``create_app`` wired with the scenario fakes (PLAN-SPEC-06 OQ-2 uses it)."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from contact_search.adapters.fake_models import HashingEmbedder, HeuristicChatModel, Scripted
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.api.app import create_app
from contact_search.domain.models import AuthContext, SearchResponse
from contact_search.domain.router import build_exclusion_terms
from contact_search.query.explain import ExplainService
from contact_search.query.feedback import FeedbackService
from contact_search.query.parse_cache import ParseCache
from contact_search.query.service import QuerySettings, SearchService
from tests.fakes.search import scenario as scn
from tests.fakes.search.geocoder import FakeGeocoder
from tests.fakes.search.models import EmbedMode, FaultyEmbedder, RecordingChatModel
from tests.fakes.search.stores import InMemorySearchLog, InMemorySearchStore

_SETTING_NAMES = frozenset(f.name for f in fields(QuerySettings))


@dataclass
class Harness:
    app: FastAPI
    store: InMemorySearchStore
    log: InMemorySearchLog
    chat: RecordingChatModel
    embedder: FaultyEmbedder
    geocoder: FakeGeocoder
    tokens: dict[str, AuthContext]
    search: SearchService
    explain: ExplainService
    feedback: FeedbackService
    settings: QuerySettings
    scenario: scn.Scenario
    cache: ParseCache

    def model_calls(self) -> int:
        return len(self.chat.calls) + len(self.embedder.calls)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def build_harness(
    *,
    parse_script: Mapping[str, Scripted] | None = None,
    explain_script: Mapping[str, Scripted] | None = None,
    embedder_mode: EmbedMode = "ok",
    embed_delay_s: float = 0.0,
    embed_error: BaseException | None = None,
    store: InMemorySearchStore | None = None,
    store_kwargs: Mapping[str, Any] | None = None,
    log: InMemorySearchLog | None = None,
    geocoder: FakeGeocoder | None = None,
    static_dir: Path | None = None,
    today: date = scn.TODAY,
    now: Callable[[], datetime] | None = None,
    cache: ParseCache | None = None,
    **settings_overrides: Any,
) -> Harness:
    unknown = set(settings_overrides) - _SETTING_NAMES
    if unknown:
        raise TypeError(f"unknown QuerySettings override(s): {sorted(unknown)}")
    settings = QuerySettings(**settings_overrides)
    scenario = scn.build()
    store = store or InMemorySearchStore.from_scenario(scenario, **dict(store_kwargs or {}))
    log = log or InMemorySearchLog()
    geocoder = geocoder or FakeGeocoder(scn.gazetteer_entries())
    chat = RecordingChatModel(
        HeuristicChatModel(
            Gazetteer.from_entries(scn.gazetteer_entries()),
            parse_script=parse_script,
            explain_script=explain_script,
        )
    )
    embedder = FaultyEmbedder(
        HashingEmbedder(settings.embed_dims),
        embedder_mode,
        delay_s=embed_delay_s,
        error=embed_error,
    )
    clock = now or (lambda: scn.NOW)
    cache = cache if cache is not None else ParseCache()
    search = SearchService(
        store,
        log,
        chat,
        embedder,
        geocoder,
        settings=settings,
        today=today,
        now=clock,
        exclusion_terms=build_exclusion_terms(geocoder.place_names()),
        cache=cache,
    )
    explain = ExplainService(
        store,
        log,
        chat,
        semantic_enabled=settings.semantic_enabled,
        search_timeout_ms=settings.search_timeout_ms,
        link_confidence_min=settings.link_confidence_min,
    )
    feedback = FeedbackService(log, now=clock)
    app = create_app(
        search=search,
        explain=explain,
        feedback=feedback,
        registry=scenario.tokens,
        static_dir=static_dir,
    )
    return Harness(
        app=app,
        store=store,
        log=log,
        chat=chat,
        embedder=embedder,
        geocoder=geocoder,
        tokens=dict(scenario.tokens),
        search=search,
        explain=explain,
        feedback=feedback,
        settings=settings,
        scenario=scenario,
        cache=cache,
    )


def comparable(response: SearchResponse) -> dict[str, Any]:
    """A response as a dict without ``search_id``, the only non-deterministic member."""
    return response.model_dump(exclude={"search_id"})
