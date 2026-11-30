"""``hcs serve`` and the query-service builder (composition root, ARCH-06, S04-AC-42/43).

This is the only module of the query area that imports ``config`` and the adapters. Settings
are built inside ``main``; the Mongo client is created inside the running loop (``_serve``) and
closed there. The fake/openai switch lives in ``bootstrap.common``, which imports the OpenAI
adapters only in the openai branch, so the fake provider never loads ``langchain_openai``.

``build_query_services`` is also used by ``bootstrap.eval`` (PLAN-SPEC-05 X-2) and by the
integration tests. Messages never carry the URI, a token or the API key.
"""

import asyncio
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final, Protocol

import uvicorn
from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.mongo.search_log import MongoSearchLog
from contact_search.adapters.mongo.search_store import MongoSearchStore
from contact_search.api.app import create_app
from contact_search.bootstrap.common import (
    ConfigError,
    TokenRegistryError,
    build_chat_model,
    build_embedder,
    build_geocoder,
    configure_logging,
    load_settings,
    load_token_registry,
    mongo_client,
    resolve_today,
)
from contact_search.config import Settings
from contact_search.domain.models import AuthContext
from contact_search.domain.router import build_exclusion_terms
from contact_search.ports import ChatModel, Embedder, Geocoder
from contact_search.query.explain import ExplainService
from contact_search.query.feedback import FeedbackService
from contact_search.query.parse_cache import ParseCache
from contact_search.query.service import QuerySettings, SearchService

logger = logging.getLogger(__name__)

SERVE_HOST: Final = "127.0.0.1"
SERVE_PORT: Final = 8000
REGISTRY_FILE: Final = "users.json"


class RegistryLoadError(TokenRegistryError):
    """The token registry is missing or malformed. Names the file, never a token."""

    def __init__(self, path: Path) -> None:
        self.path = path
        super().__init__(f"token registry {path} missing or malformed")


class PlaceNameGeocoder(Geocoder, Protocol):
    """``ports.Geocoder`` plus the place names the router excludes from the name class."""

    def place_names(self) -> list[str]: ...


@dataclass(frozen=True)
class QueryServices:
    search: SearchService
    explain: ExplainService
    feedback: FeedbackService


def load_registry(path: Path) -> dict[str, AuthContext]:
    """Thin wrapper over the single registry parser, ``bootstrap.common.load_token_registry``."""
    try:
        return load_token_registry(path)
    except TokenRegistryError:
        raise RegistryLoadError(path) from None


def query_settings(settings: Settings) -> QuerySettings:
    """Map ``Settings`` onto the query layer's plain settings (``query`` cannot import config)."""
    return QuerySettings(
        semantic_enabled=settings.semantic_enabled,
        parse_timeout_ms=settings.parse_timeout_ms,
        search_timeout_ms=settings.search_timeout_ms,
        rrf_k=settings.rrf_k,
        link_confidence_min=settings.link_confidence_min,
        query_max_len=settings.query_max_len,
        embed_dims=settings.embed_dims,
    )


def resolve_now(settings: Settings) -> Callable[[], datetime]:
    """The injected clock: ``HCS_TODAY`` plus the current UTC time, else ``now(UTC)`` (OQ-7)."""
    pinned = settings.today
    if pinned is None:
        return lambda: datetime.now(UTC)
    return lambda: datetime.combine(pinned, datetime.now(UTC).time(), UTC)


def build_query_services(
    settings: Settings,
    *,
    db: AsyncDatabase[dict[str, Any]],
    today: date,
    now: Callable[[], datetime],
    geocoder: PlaceNameGeocoder | None = None,
    chat: ChatModel | None = None,
    embedder: Embedder | None = None,
) -> QueryServices:
    """Wire the search, explain and feedback services on ``db``.

    Each model is defaulted only when it is ``None``. The chat model is built from the
    gazetteer file, never from a passed geocoder (which may be a fake). When all three are
    passed, nothing is read from ``settings.data_dir``.
    """
    qs = query_settings(settings)
    effective_geocoder: PlaceNameGeocoder
    if geocoder is None or chat is None:
        gazetteer = build_geocoder(settings)
        effective_geocoder = geocoder if geocoder is not None else gazetteer
        effective_chat = (
            chat if chat is not None else build_chat_model(settings, gazetteer=gazetteer)
        )
    else:
        effective_geocoder, effective_chat = geocoder, chat
    effective_embedder = embedder if embedder is not None else build_embedder(settings)

    store = MongoSearchStore(db)
    log = MongoSearchLog(db)
    search = SearchService(
        store,
        log,
        effective_chat,
        effective_embedder,
        effective_geocoder,
        settings=qs,
        today=today,
        now=now,
        exclusion_terms=build_exclusion_terms(effective_geocoder.place_names()),
        cache=ParseCache(),
    )
    explain = ExplainService(
        store,
        log,
        effective_chat,
        semantic_enabled=qs.semantic_enabled,
        search_timeout_ms=qs.search_timeout_ms,
        link_confidence_min=qs.link_confidence_min,
    )
    feedback = FeedbackService(log, now=now)
    return QueryServices(search=search, explain=explain, feedback=feedback)


def _error(text: str) -> int:
    sys.stderr.write(f"error: {text}\n")
    return 2


async def _serve(settings: Settings, registry: dict[str, AuthContext], today: date) -> int:
    client = mongo_client(settings)  # created inside the running loop
    try:
        services = build_query_services(
            settings, db=client[settings.db], today=today, now=resolve_now(settings)
        )
        app = create_app(
            search=services.search,
            explain=services.explain,
            feedback=services.feedback,
            registry=registry,
            # the model warm-up runs in the lifespan only with the flag on (S04-AC-59, S04-AC-62)
            startup=services.search.warm_up if settings.semantic_enabled else None,
        )
        server = uvicorn.Server(uvicorn.Config(app, host=SERVE_HOST, port=SERVE_PORT))
        await server.serve()
        return 0
    finally:
        await client.close()


def main(argv: list[str]) -> int:
    if argv:
        return _error("hcs serve takes no arguments")
    try:
        settings = load_settings()
    except ConfigError as exc:
        return _error(str(exc))
    today = resolve_today(settings)
    path = settings.data_dir / REGISTRY_FILE
    try:
        registry = load_registry(path)
    except RegistryLoadError:
        return _error(f"token registry {path} missing or malformed")
    configure_logging()
    try:
        return asyncio.run(_serve(settings, registry, today))
    except ConfigError as exc:
        return _error(str(exc))
