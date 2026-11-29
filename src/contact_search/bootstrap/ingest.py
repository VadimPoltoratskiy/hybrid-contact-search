"""``hcs ingest --all [--retry-window run-NNNNNN]``: composition root of the ingestion run.

The only module that wires ``config`` and the adapters into ``ingestion.pipeline`` (ARCH-06).
``pipeline.run_ingest`` owns the run (guards, run record, sources, report, exit code); this
module only builds the dependencies, prints the outcome and returns its exit code.

Order (SPEC-02 Contracts 10):

1. arguments first: a usage error exits 2 before any setting or client is built (S02-AC-33);
2. settings, models and the gazetteer: a ``ConfigError`` exits 2 before a client is built or a
   row is read; the message is the P00 one, which names the setting or file, never its value;
3. the Mongo client is created inside the coroutine that ``asyncio.run`` drives and closed in
   the same loop; a malformed ``HCS_MONGODB_URI`` is a configuration refusal (exit 2, the
   setting name only); a ``StoreError`` outside the run prints a code-only line and exits 1.

Nothing here prints the URI, a key, ``str()`` of a store error or a traceback.
"""

import asyncio
import functools
import sys
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, time
from typing import Final

from pymongo.errors import ConfigurationError

from contact_search.adapters.mongo.client import create_client
from contact_search.adapters.mongo.contact_directory import MongoContactDirectory
from contact_search.adapters.mongo.ingest_store import MongoIngestStore
from contact_search.bootstrap.common import ConfigError, Models, build_models, load_settings
from contact_search.config import Settings
from contact_search.domain.models import StoreError, StoreUnavailable
from contact_search.ingestion import extract, pipeline

SERVER_SELECTION_TIMEOUT_MS: Final = 5000
INVALID_URI_MESSAGE: Final = "invalid setting(s): HCS_MONGODB_URI"


def _write(stream_lines: Iterable[str], *, err: bool) -> None:
    stream = sys.stderr if err else sys.stdout
    for line in stream_lines:
        stream.write(line + "\n")
    stream.flush()


def _clock(settings: Settings) -> Callable[[], datetime]:
    """A fixed clock at ``HCS_TODAY`` 00:00Z when set, else the real UTC clock."""
    if settings.today is not None:
        fixed = datetime.combine(settings.today, time(0, 0), UTC)
        return lambda: fixed
    return lambda: datetime.now(UTC)


async def _run(argv: list[str], settings: Settings, models: Models) -> pipeline.RunOutcome:
    # pymongo parses the URI in the client constructor (``InvalidURI`` is a
    # ``ConfigurationError``; a bad port is a ``ValueError``; a ``mongodb+srv`` DNS failure is a
    # ``ConfigurationError`` whose text may carry the host). Refuse with the setting name only.
    try:
        client = create_client(
            settings.mongodb_uri.get_secret_value(),
            server_selection_timeout_ms=SERVER_SELECTION_TIMEOUT_MS,
        )
    except (ConfigurationError, ValueError):
        raise ConfigError(INVALID_URI_MESSAGE) from None
    try:
        db = client[settings.db]
        deps = pipeline.IngestDeps(
            store=MongoIngestStore(db, embed_dims=settings.embed_dims),
            directory=MongoContactDirectory(db),
            geocoder=models.geocoder,
            chat=models.chat,
            embedder=models.embedder,
            read_source=functools.partial(extract.read_window, settings.data_dir),
            clock=_clock(settings),
        )
        config = pipeline.IngestConfig(
            today=settings.today, embed_dims=settings.embed_dims, db_name=settings.db
        )
        return await pipeline.run_ingest(argv, deps, config)
    finally:
        await client.close()


def main(argv: list[str]) -> int:
    args = list(argv)
    try:
        pipeline.parse_args(args)
    except pipeline.UsageError as exc:
        _write([f"error: {exc}", pipeline.USAGE], err=True)
        return 2

    try:
        settings = load_settings()
        models = build_models(settings)
    except ConfigError as exc:
        _write([f"error: {exc}"], err=True)
        return 2

    try:
        outcome = asyncio.run(_run(args, settings, models))
    except ConfigError as exc:
        _write([f"error: {exc}"], err=True)
        return 2
    except StoreError as exc:
        if isinstance(exc, StoreUnavailable):
            _write(["error: reason=store_unavailable", pipeline.STORE_HINT], err=True)
        else:
            _write(["error: reason=store_error"], err=True)
        return 1

    _write(outcome.stdout, err=False)
    _write(outcome.stderr, err=True)
    return outcome.exit_code
