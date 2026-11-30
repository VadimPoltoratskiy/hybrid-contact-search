"""``hcs eval``: composition root of the golden-set evaluation (ARCH-06, ARCH-08).

The only P05 module that imports ``config``, the adapters and clients. Flags are parsed before
any setting is read or any client is built, so a usage error never touches Atlas (S05-AC-16).
Callers are resolved through ``bootstrap.api.load_registry``, the same token-to-auth-context
path as ``hcs serve`` (S05-AC-11); tokens are dropped here and never reach the harness
(S05-AC-21). The query services come from ``bootstrap.api.build_query_services`` with
``semantic_enabled`` forced on, so eval measures what ``hcs serve`` builds; modes are chosen per
call, never by the environment flag.

Adapter symbols are looked up through their modules (``indexes.wait_ready(...)``) so the
hermetic tests can monkeypatch them. Messages never carry the URI, a token or the API key.
"""

import asyncio
import functools
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.gazetteer import Gazetteer
from contact_search.adapters.mongo import client as mongo_client_module
from contact_search.adapters.mongo import contact_directory, indexes, ingest_store
from contact_search.bootstrap import api as api_boot
from contact_search.bootstrap import common
from contact_search.config import Settings
from contact_search.eval import golden
from contact_search.eval.options import EvalOptions, UsageError, parse_args, usage_message
from contact_search.eval.report import exit_line
from contact_search.eval.runner import EvalContext, PreconditionFailure, Runtime, run_eval
from contact_search.ports import ChatModel, Embedder

REPORT_FILE: Final = "eval_report.json"
SERVER_SELECTION_TIMEOUT_MS: Final = 2000
_RESYNTH_FIX: Final = "hcs synth --seed <seed>"
_REINDEX_FIX: Final = "HCS_DB=hcs_<provider> hcs indexes apply --wait && hcs ingest --all"


def build_services(
    settings: Settings,
    *,
    db: AsyncDatabase[dict[str, Any]],
    today: date,
    now: Callable[[], datetime],
    geocoder: api_boot.PlaceNameGeocoder | None = None,
    chat: ChatModel | None = None,
    embedder: Embedder | None = None,
) -> api_boot.QueryServices:
    """The served wiring with the semantic flag on, whatever ``HCS_SEMANTIC_ENABLED`` says."""
    return api_boot.build_query_services(
        settings.model_copy(update={"semantic_enabled": True}),
        db=db,
        today=today,
        now=now,
        geocoder=geocoder,
        chat=chat,
        embedder=embedder,
    )


async def run_preflight(
    db: AsyncDatabase[dict[str, Any]], settings: Settings, embedder: Embedder
) -> PreconditionFailure | None:
    """S05-AC-26 preconditions through the P03 symbols only; reads, no direct pymongo call."""
    try:
        await indexes.wait_for_search_service(db)
    except indexes.SearchServiceUnavailable as exc:
        return PreconditionFailure("unreachable", exc.message(), "docker compose up -d --wait")

    dims = await indexes.read_vector_dims(db)
    if dims is None:
        detail = f"{indexes.VECTOR_INDEX} missing (HCS_DB={settings.db})"
        return PreconditionFailure("index_missing", detail, "hcs indexes apply --wait")
    if dims != settings.embed_dims:
        detail = (
            f"{indexes.VECTOR_INDEX} numDimensions={dims} but HCS_EMBED_DIMS="
            f"{settings.embed_dims} (HCS_DB={settings.db})"
        )
        return PreconditionFailure("dims_mismatch", detail, _REINDEX_FIX)

    for coll_name, index_name, _kind in indexes.MANAGED_SEARCH_INDEXES:
        try:
            await indexes.wait_ready(db[coll_name], index_name)
        except indexes.IndexNotReady as exc:
            if exc.status == "MISSING":
                return PreconditionFailure(
                    "index_missing", exc.message(), "hcs indexes apply --wait"
                )
            return PreconditionFailure("not_queryable", exc.message(), "hcs indexes wait")

    try:
        lines = await indexes.wait_searchable(db, dims=dims)
    except indexes.NotSearchable as exc:
        return PreconditionFailure("not_converged", exc.message(), "hcs indexes wait")
    if sum(line.expected for line in lines if line.collection == "contact_chunks") == 0:
        detail = f"contact_chunks is empty (HCS_DB={settings.db})"
        return PreconditionFailure("chunks_empty", detail, "hcs ingest --all")

    store = ingest_store.MongoIngestStore(db, embed_dims=settings.embed_dims)
    foreign = await store.find_foreign_embedding_model(embedder.model_id)
    if foreign is not None:
        detail = (
            f"stored embedding_model={foreign} but the configured embedder is "
            f"{embedder.model_id} (HCS_DB={settings.db})"
        )
        return PreconditionFailure("embedding_model_mismatch", detail, _REINDEX_FIX)
    return None


def wants_warm_up(modes: Sequence[str]) -> bool:
    """The model warm-up runs only when a mode that calls the models is selected (S04-AC-62)."""
    return "semantic" in modes or "hybrid" in modes


async def run_preflight_and_warm_up(
    db: AsyncDatabase[dict[str, Any]],
    settings: Settings,
    embedder: Embedder,
    *,
    warm: Callable[[], Awaitable[None]] | None,
) -> PreconditionFailure | None:
    """The preflight, then the warm-up only when it passed (S04-AC-59, PLAN OQ #9).

    The warm-up runs before the presence check and the first query; it is never fatal.
    """
    failure = await run_preflight(db, settings, embedder)
    if failure is None and warm is not None:
        await warm()
    return failure


def _config_failure(exc: common.ConfigError) -> PreconditionFailure:
    """``config_invalid``; the runner fills ``<seed>`` from the manifest or the golden meta."""
    message = str(exc)
    fix = _RESYNTH_FIX if "gazetteer.json" in message else "set the named setting in `.env`"
    return PreconditionFailure("config_invalid", message, fix)


@dataclass(frozen=True)
class _Models:
    """The chat model, embedder and gazetteer, or the config error that prevented them."""

    gazetteer: Gazetteer | None
    chat: ChatModel | None
    embedder: Embedder | None
    error: common.ConfigError | None


def _build_models(settings: Settings) -> _Models:
    try:
        gazetteer = common.build_geocoder(settings)
        chat = common.build_chat_model(settings, gazetteer=gazetteer)
        embedder = common.build_embedder(settings)
    except common.ConfigError as exc:
        return _Models(None, None, None, exc)
    return _Models(gazetteer, chat, embedder, None)


async def _amain(
    settings: Settings, ctx: EvalContext, models: _Models, today: date, opts: EvalOptions
) -> int:
    clients: list[AsyncMongoClient[dict[str, Any]]] = []

    async def open_runtime() -> Runtime | PreconditionFailure:
        if models.error is not None:
            return _config_failure(models.error)
        gazetteer, chat, embedder = models.gazetteer, models.chat, models.embedder
        if gazetteer is None or chat is None or embedder is None:
            raise RuntimeError("models were not built")
        client = mongo_client_module.create_client(
            settings.mongodb_uri.get_secret_value(),
            server_selection_timeout_ms=SERVER_SELECTION_TIMEOUT_MS,
        )
        clients.append(client)
        db = client[settings.db]
        try:
            services = build_services(
                settings,
                db=db,
                today=today,
                now=api_boot.resolve_now(settings),
                geocoder=gazetteer,
                chat=chat,
                embedder=embedder,
            )
        except common.ConfigError as exc:
            return _config_failure(exc)
        return Runtime(
            search=services.search,
            explain=services.explain,
            directory=contact_directory.MongoContactDirectory(db),
            preflight=functools.partial(
                run_preflight_and_warm_up,
                db,
                settings,
                embedder,
                warm=services.search.warm_up if wants_warm_up(opts.modes) else None,
            ),
        )

    try:
        return await run_eval(opts, ctx, open_runtime, print)
    finally:
        for client in clients:
            await client.close()


def main(argv: list[str]) -> int:
    try:
        opts = parse_args(argv)
    except UsageError as exc:
        print(f"hcs eval: {exc}")
        print(usage_message())
        print(exit_line(2))
        return 2
    try:
        settings = common.load_settings()
    except common.ConfigError as exc:
        print(f"hcs eval: {exc}")
        print(exit_line(3))
        return 3
    today = common.resolve_today(settings)
    registry_problem: str | None = None
    try:
        registry = api_boot.load_registry(settings.data_dir / api_boot.REGISTRY_FILE)
    except api_boot.RegistryLoadError:
        registry, registry_problem = {}, "missing_or_malformed"
    users = tuple(sorted(registry.values(), key=lambda auth: auth.user_id))
    del registry  # tokens stop here (S05-AC-21)
    models = _build_models(settings)
    ctx = EvalContext(
        provider=settings.model_provider,
        chat_model=models.chat.model_id if models.chat is not None else "unavailable",
        embedding_model=models.embedder.model_id if models.embedder is not None else "unavailable",
        embed_dims=settings.embed_dims,
        db=settings.db,
        evaluation_date=today,
        data_dir=settings.data_dir,
        golden_path=golden.default_golden_path(),
        out=opts.out if opts.out is not None else settings.data_dir / REPORT_FILE,
        query_max_len=settings.query_max_len,
        users=users,
        registry_problem=registry_problem,
    )
    return asyncio.run(_amain(settings, ctx, models, today, opts))
