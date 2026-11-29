"""``hcs indexes apply [--wait]``, ``hcs indexes wait`` and ``hcs seed contacts`` (SPEC-03 T6).

Composition root (ARCH-06): builds ``Settings`` inside ``amain``, creates the client through the
P00 factory and closes it in the same loop. The wait constants are read at call time as
``indexes.<NAME>`` so tests can shorten them. Messages never carry the URI, a token or a
contact field value; unexpected errors are logged by type name only.
"""

import argparse
import asyncio
import logging
import sys
import time
from pathlib import Path
from typing import Any, Final, NoReturn

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import ConnectionFailure, OperationFailure

from contact_search.adapters.mongo import indexes
from contact_search.adapters.mongo.client import create_client
from contact_search.adapters.mongo.seed import (
    SeedNoValidRows,
    SeedReport,
    SeedSourceMissing,
    seed_contacts,
)
from contact_search.bootstrap.common import ConfigError, load_settings
from contact_search.config import Settings

logger = logging.getLogger(__name__)

Database = AsyncDatabase[dict[str, Any]]

INDEX_DIR: Final = Path(__file__).resolve().parents[3] / "indexes"
SERVER_SELECTION_TIMEOUT_MS: Final = 2000
_INDEX_CONFLICT_CODES: Final = frozenset({85, 86})
_DOCKER_HINT: Final = "run `docker compose up -d --wait`"


class _UsageError(Exception):
    def __init__(self, code: int) -> None:
        self.code = code


class _Parser(argparse.ArgumentParser):
    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        if message:
            sys.stderr.write(message)
        raise _UsageError(status)


def _parser() -> _Parser:
    parser = _Parser(prog="hcs", description="Atlas indexes and contact seeding")
    sub = parser.add_subparsers(dest="command", required=True)
    apply = sub.add_parser("apply", help="create or update the managed indexes")
    apply.add_argument("--wait", action="store_true", help="wait until both are READY")
    sub.add_parser("wait", help="wait until both indexes are READY and searchable")
    sub.add_parser("contacts", help="seed contacts from HCS_DATA_DIR/contacts.jsonl")
    return parser


_COMMANDS: Final = {"indexes": frozenset({"apply", "wait"}), "seed": frozenset({"contacts"})}


def _normalise_argv(argv: list[str]) -> list[str]:
    """Strip a leading ``indexes`` or ``seed`` command word (cli.py passes it first).

    ``hcs seed apply`` and ``hcs indexes contacts`` are usage errors.
    """
    if argv and argv[0] in _COMMANDS:
        group, rest = argv[0], argv[1:]
        if rest and not rest[0].startswith("-") and rest[0] not in _COMMANDS[group]:
            sys.stderr.write(f"hcs {group}: unknown command {rest[0]!r}\n")
            raise _UsageError(2)
        return rest
    return argv


def _error(text: str) -> int:
    sys.stderr.write(f"error: {text}\n")
    return 1


def _ready_line(coll: str, name: str, elapsed: float) -> str:
    return f"{coll}.{name}: queryable (READY) after {elapsed:.1f}s"


async def _wait_ready_all(db: Database, *, desired: dict[str, dict[str, Any]] | None) -> None:
    for coll, name, _kind in indexes.MANAGED_SEARCH_INDEXES:
        elapsed = await indexes.wait_ready(
            db[coll],
            name,
            desired=desired[name] if desired is not None else None,
            timeout_s=indexes.APPLY_WAIT_S,
        )
        print(_ready_line(coll, name, elapsed))


async def _ensure_collections(db: Database) -> str | None:
    """Ensure each managed collection; return the collection of an index conflict."""
    for coll in indexes.MANAGED_COLLECTIONS:
        try:
            await indexes.ensure_collections(db, collections=(coll,))
        except OperationFailure as exc:
            if exc.code in _INDEX_CONFLICT_CODES:
                return coll
            raise
    return None


async def _apply(db: Database, settings: Settings, *, wait: bool) -> int:
    deadline = time.monotonic() + indexes.STARTUP_RETRY_S
    await indexes.wait_for_search_service(db, retry_s=indexes.STARTUP_RETRY_S)
    conflict = await _ensure_collections(db)
    if conflict is not None:
        return _error(
            f"secondary index conflict on `{conflict}`: an index with the same name or keys "
            "exists with other options; it was not dropped"
        )
    await indexes.wait_for_search_service(db, retry_s=max(0.0, deadline - time.monotonic()))
    base = indexes.load_definitions(INDEX_DIR)
    results = await indexes.apply_indexes(
        db, base, dims=settings.embed_dims, db_name=settings.db, timeout_s=indexes.APPLY_WAIT_S
    )
    for coll, name, status in results:
        print(f"{coll}.{name}: {status}")
    if wait:
        desired = {
            name: indexes.desired_definition(name, base[name], dims=settings.embed_dims)
            for _c, name, _k in indexes.MANAGED_SEARCH_INDEXES
        }
        await _wait_ready_all(db, desired=desired)
    return 0


async def _wait(db: Database, settings: Settings) -> int:
    await indexes.wait_for_search_service(db, retry_s=indexes.STARTUP_RETRY_S)
    await _wait_ready_all(db, desired=None)
    lines = await indexes.wait_searchable(
        db, dims=settings.embed_dims, timeout_s=indexes.SEARCHABLE_WAIT_S
    )
    for line in lines:
        print(
            f"{line.collection}.{line.index}: tenant={line.tenant} "
            f"searchable {line.observed}/{line.expected}"
        )
    return 0


def _print_seed(report: SeedReport) -> None:
    print(
        f"seed contacts: read={report.read} upserted={report.upserted} "
        f"rejected={report.rejected} deleted={report.deleted}"
    )
    for tenant, c in report.per_tenant.items():
        print(
            f"  tenant={tenant} read={c.read} upserted={c.upserted} "
            f"rejected={c.rejected} deleted={c.deleted}"
        )
    reasons = " ".join(f"{reason}={n}" for reason, n in report.rejected_by_reason)
    print(f"  rejected: {reasons}" if reasons else "  rejected: none")


async def _seed(db: Database, settings: Settings) -> int:
    report = await seed_contacts(db, settings.data_dir / "contacts.jsonl")
    _print_seed(report)
    return 0


async def _run(command: str, wait: bool, db: Database, settings: Settings) -> int:
    try:
        if command == "apply":
            return await _apply(db, settings, wait=wait)
        if command == "wait":
            return await _wait(db, settings)
        return await _seed(db, settings)
    except indexes.DimensionMismatch as exc:
        return _error(exc.message())
    except indexes.SearchServiceUnavailable:
        return _error(
            f"search service not reachable after {indexes.STARTUP_RETRY_S}s; {_DOCKER_HINT}"
        )
    except indexes.IndexNotReady as exc:
        return _error(exc.message())
    except indexes.NotSearchable as exc:
        return _error(exc.message())
    except (SeedSourceMissing, SeedNoValidRows) as exc:
        return _error(str(exc))
    except ConnectionFailure:
        return _error(f"search service not reachable; {_DOCKER_HINT}")
    except Exception as exc:
        logger.error(
            "hcs_indexes_failed",
            extra={"event": "hcs_indexes_failed", "error_type": type(exc).__name__},
        )
        return _error(f"hcs {command} failed ({type(exc).__name__}); see the log")


async def amain(argv: list[str], *, settings: Settings | None = None) -> int:
    try:
        args = _parser().parse_args(_normalise_argv(list(argv)))
    except _UsageError as exc:
        return 2 if exc.code else 0
    try:
        resolved = settings if settings is not None else load_settings()
    except ConfigError as exc:
        return _error(str(exc))
    client = create_client(
        resolved.mongodb_uri.get_secret_value(),
        server_selection_timeout_ms=SERVER_SELECTION_TIMEOUT_MS,
    )
    try:
        return await _run(
            args.command, bool(getattr(args, "wait", False)), client[resolved.db], resolved
        )
    finally:
        await client.close()


def main(argv: list[str]) -> int:
    return asyncio.run(amain(argv))
