"""Mongo implementation of the ``IngestStore`` port (SPEC-03 T3).

Adapter layer (ARCH-04). Speaks domain types only. No pymongo exception escapes: every method
runs inside ``store_errors()``, which maps network errors to ``StoreUnavailable`` and every
other ``PyMongoError`` to ``StoreError``, with fixed messages raised ``from None`` (the pymongo
text names ``host:port``). Per-document bulk failures are handled before that mapping.

Every filter is an equality on a fixed field, or ``$in`` of validated strings on a fixed
field; no value is ever used as a key, path or operator (security skill A05).
"""

import logging
import math
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Final

from pymongo import InsertOne, ReplaceOne, UpdateOne
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import (
    AutoReconnect,
    BulkWriteError,
    ConnectionFailure,
    PyMongoError,
    ServerSelectionTimeoutError,
)

from contact_search.adapters.mongo.indexes import read_vector_dims
from contact_search.domain.models import (
    ChunkDocument,
    DeadLetterRecord,
    DocState,
    DocumentChunks,
    DocWriteResult,
    RunRecord,
    StoreError,
    StoreUnavailable,
)

logger = logging.getLogger(__name__)

Doc = dict[str, Any]

NETWORK_ERRORS: Final = (ConnectionFailure, ServerSelectionTimeoutError, AutoReconnect)
_DUPLICATE_KEY: Final = 11000
_IN_BATCH: Final = 1000
_MODEL_MAX_LEN: Final = 120
_MISSING_MODEL: Final = "<missing>"
_INVALID_CHUNK: Final = "invalid_chunk"
_WRITE_ERROR: Final = "write_error"


@asynccontextmanager
async def store_errors() -> AsyncIterator[None]:
    """Map pymongo errors to the domain store errors; only the type name is logged."""
    try:
        yield
    except NETWORK_ERRORS as exc:
        logger.warning(
            "mongo_store_unavailable",
            extra={"event": "mongo_store_unavailable", "error_type": type(exc).__name__},
        )
        raise StoreUnavailable("mongo store unavailable") from None
    except PyMongoError as exc:
        name = type(exc).__name__
        logger.warning(
            "mongo_store_error", extra={"event": "mongo_store_error", "error_type": name}
        )
        raise StoreError(f"mongo store error: {name}") from None


def _require_str(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{what} must be a str")
    return value


def _to_bson(value: Any) -> Any:
    """Tuples become lists, recursively; everything else is kept as is."""
    if isinstance(value, tuple | list):
        return [_to_bson(v) for v in value]
    if isinstance(value, dict):
        return {k: _to_bson(v) for k, v in value.items()}
    return value


def _sanitise_model(value: object) -> str:
    if not isinstance(value, str):
        return _MISSING_MODEL
    cleaned = "".join(ch for ch in value if ch.isprintable())
    return cleaned[:_MODEL_MAX_LEN]


def _is_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    return math.isfinite(value)


def _chunk_valid(chunk: object, doc_id: str, tenant_id: str, ordinal: int, dims: int) -> bool:
    """Defensive re-check: callers can bypass pydantic with ``model_construct``."""
    if not isinstance(chunk, ChunkDocument):
        return False
    chunk_doc_id: object = chunk.doc_id
    chunk_ordinal: object = chunk.ordinal
    chunk_id: object = chunk.chunk_id
    tenant: object = chunk.tenant_id
    event_date: object = chunk.event_date
    agents: object = chunk.agent_ids
    embedding: object = chunk.embedding
    if chunk_doc_id != doc_id or tenant != tenant_id:
        return False
    if not isinstance(chunk_ordinal, int) or isinstance(chunk_ordinal, bool):
        return False
    if chunk_ordinal != ordinal:
        return False
    if chunk_id != f"{doc_id}:{ordinal}":
        return False
    if not isinstance(event_date, datetime) or event_date.utcoffset() is None:
        return False
    if not isinstance(agents, tuple | list) or not agents:
        return False
    if not all(isinstance(a, str) and a for a in agents):
        return False
    if not isinstance(embedding, tuple | list) or len(embedding) != dims:
        return False
    return all(_is_number(x) for x in embedding)


def _doc_valid(doc: object, dims: int) -> bool:
    if not isinstance(doc, DocumentChunks):
        return False
    doc_id: object = doc.doc_id
    tenant_id: object = doc.tenant_id
    chunks: object = doc.chunks
    if not isinstance(doc_id, str) or not doc_id or not isinstance(tenant_id, str):
        return False
    if not isinstance(chunks, tuple | list):
        return False
    return all(_chunk_valid(chunk, doc_id, tenant_id, i, dims) for i, chunk in enumerate(chunks))


def _serialise(chunk: ChunkDocument) -> Doc:
    body: Doc = _to_bson(chunk.model_dump(by_alias=True))
    body.pop("_id", None)
    return body


class MongoIngestStore:
    """Implements ``ports.IngestStore`` on ``contact_chunks``, ``ingest_state``, ``dead_letter``."""

    def __init__(self, db: AsyncDatabase[Doc], *, embed_dims: int) -> None:
        self._db = db
        self._embed_dims = embed_dims
        self._chunks = db["contact_chunks"]
        self._state = db["ingest_state"]
        self._dlq = db["dead_letter"]

    # ------------------------------------------------------------ guard reads

    async def vector_index_dimensions(self) -> int | None:
        async with store_errors():
            return await read_vector_dims(self._db)

    async def find_foreign_embedding_model(self, expected: str) -> str | None:
        wanted = _require_str(expected, "expected")
        async with store_errors():
            doc = await self._chunks.find_one(
                {"embedding_model": {"$ne": wanted}},
                projection={"_id": 0, "embedding_model": 1},
            )
        if doc is None:
            return None
        return _sanitise_model(doc.get("embedding_model"))

    # ------------------------------------------------------------ runs

    async def latest_run_id(self) -> str | None:
        async with store_errors():
            doc = await self._state.find_one(
                {"kind": "run"}, projection={"_id": 0, "run_id": 1}, sort=[("run_id", -1)]
            )
        if doc is None or not isinstance(doc.get("run_id"), str):
            return None
        run_id: str = doc["run_id"]
        return run_id

    async def record_run(self, run: RunRecord) -> None:
        body: Doc = {
            "_id": f"run:{run.run_id}",
            "kind": "run",
            "run_id": run.run_id,
            "retry_of": run.retry_of,
            "run_upper_bound": run.run_upper_bound,
            "windows": {
                source: {"from": window.from_, "to": window.to}
                for source, window in run.windows.items()
            },
        }
        async with store_errors():
            await self._state.insert_one(body)

    async def get_run(self, run_id: str) -> RunRecord | None:
        wanted = _require_str(run_id, "run_id")
        async with store_errors():
            doc = await self._state.find_one({"_id": f"run:{wanted}", "kind": "run"})
        if doc is None:
            return None
        return RunRecord.model_validate(
            {
                "run_id": doc.get("run_id"),
                "retry_of": doc.get("retry_of"),
                "run_upper_bound": doc.get("run_upper_bound"),
                "windows": doc.get("windows") or {},
            }
        )

    # ------------------------------------------------------------ watermarks

    async def get_watermarks(self) -> dict[str, datetime]:
        out: dict[str, datetime] = {}
        async with store_errors():
            cursor = self._state.find(
                {"kind": "watermark"}, projection={"_id": 0, "source": 1, "watermark": 1}
            )
            async for doc in cursor:
                source, value = doc.get("source"), doc.get("watermark")
                if isinstance(source, str) and isinstance(value, datetime):
                    out[source] = value
        return out

    async def set_watermark(self, source: str, value: datetime, run_id: str) -> None:
        name = _require_str(source, "source")
        run = _require_str(run_id, "run_id")
        if not isinstance(value, datetime):
            raise TypeError("value must be a datetime")
        async with store_errors():
            await self._state.update_one(
                {"_id": f"watermark:{name}"},
                {
                    "$set": {
                        "kind": "watermark",
                        "source": name,
                        "watermark": value,
                        "last_run_id": run,
                    }
                },
                upsert=True,
            )

    # ------------------------------------------------------------ document state

    async def get_doc_states(self, doc_ids: Sequence[str]) -> dict[str, DocState]:
        ids = sorted({d for d in doc_ids if isinstance(d, str)})
        out: dict[str, DocState] = {}
        async with store_errors():
            for start in range(0, len(ids), _IN_BATCH):
                keys = [f"doc:{d}" for d in ids[start : start + _IN_BATCH]]
                cursor = self._state.find({"_id": {"$in": keys}, "kind": "doc"})
                async for doc in cursor:
                    state = DocState.model_validate(
                        {
                            "doc_id": doc.get("doc_id"),
                            "tenant_id": doc.get("tenant_id"),
                            "content_hash": doc.get("content_hash"),
                            "last_run_id": doc.get("last_run_id"),
                        }
                    )
                    out[state.doc_id] = state
        return out

    async def commit_doc_states(self, states: Sequence[DocState]) -> None:
        ops = [
            UpdateOne(
                {"_id": f"doc:{s.doc_id}"},
                {
                    "$set": {
                        "kind": "doc",
                        "doc_id": s.doc_id,
                        "tenant_id": s.tenant_id,
                        "content_hash": s.content_hash,
                        "last_run_id": s.last_run_id,
                    }
                },
                upsert=True,
            )
            for s in states
        ]
        if not ops:
            return
        async with store_errors():
            await self._state.bulk_write(ops, ordered=False)

    # ------------------------------------------------------------ chunks

    async def write_document_chunks(self, docs: Sequence[DocumentChunks]) -> list[DocWriteResult]:
        """Replace each document's chunks, then delete its shrunk ordinals (S03-AC-17..19)."""
        valid = [_doc_valid(doc, self._embed_dims) for doc in docs]
        ops: list[ReplaceOne[Doc]] = []
        op_doc: list[int] = []
        for i, doc in enumerate(docs):
            if not valid[i]:
                continue
            for chunk in doc.chunks:
                ops.append(ReplaceOne({"chunk_id": chunk.chunk_id}, _serialise(chunk), upsert=True))
                op_doc.append(i)
        failed_ops: set[int] = set()
        async with store_errors():
            if ops:
                failed_ops = await self._bulk_replace(ops)
            written = [0] * len(docs)
            failed_doc = [False] * len(docs)
            for j, i in enumerate(op_doc):
                if j in failed_ops:
                    failed_doc[i] = True
                else:
                    written[i] += 1
            results: list[DocWriteResult] = []
            for i, doc in enumerate(docs):
                if not valid[i]:
                    results.append(self._result(doc, ok=False, reason=_INVALID_CHUNK))
                    continue
                if failed_doc[i]:
                    results.append(
                        self._result(doc, ok=False, reason=_WRITE_ERROR, written=written[i])
                    )
                    continue
                deleted = await self._shrink_delete(doc.doc_id, len(doc.chunks))
                if deleted is None:
                    results.append(
                        self._result(doc, ok=False, reason=_WRITE_ERROR, written=written[i])
                    )
                else:
                    results.append(
                        self._result(doc, ok=True, reason=None, written=written[i], deleted=deleted)
                    )
        return results

    @staticmethod
    def _result(
        doc: DocumentChunks,
        *,
        ok: bool,
        reason: str | None,
        written: int = 0,
        deleted: int = 0,
    ) -> DocWriteResult:
        doc_id: object = doc.doc_id
        return DocWriteResult(
            doc_id=doc_id if isinstance(doc_id, str) else "",
            ok=ok,
            chunks_written=written,
            chunks_deleted=deleted,
            reason=reason,
        )

    async def _bulk_replace(self, ops: list[ReplaceOne[Doc]]) -> set[int]:
        """Run the replacements unordered; return the indexes of ops that finally failed."""
        try:
            await self._chunks.bulk_write(ops, ordered=False)
            return set()
        except BulkWriteError as exc:
            errors = exc.details.get("writeErrors") or []
            if not errors:
                return set(range(len(ops)))  # e.g. only a write-concern error: trust nothing
            failed: set[int] = set()
            for err in errors:
                index = err.get("index")
                if not isinstance(index, int) or not 0 <= index < len(ops):
                    return set(range(len(ops)))
                if err.get("code") == _DUPLICATE_KEY and await self._retry_one(ops[index]):
                    continue
                failed.add(index)
            return failed

    async def _retry_one(self, op: ReplaceOne[Doc]) -> bool:
        """Retry one replacement after a concurrent-upsert E11000; ``False`` if it fails again."""
        try:
            await self._chunks.bulk_write([op], ordered=False)
            return True
        except NETWORK_ERRORS:
            raise
        except PyMongoError:
            return False

    async def _shrink_delete(self, doc_id: str, n: int) -> int | None:
        try:
            res = await self._chunks.delete_many({"doc_id": doc_id, "ordinal": {"$gte": n}})
        except NETWORK_ERRORS:
            raise
        except PyMongoError:
            return None
        return int(res.deleted_count)

    def iter_chunks(self) -> AsyncIterator[ChunkDocument]:
        """Every chunk sorted by ``chunk_id``, without ``_id`` (SPEC-02 digest)."""
        return self._iter_chunks()

    async def _iter_chunks(self) -> AsyncIterator[ChunkDocument]:
        async with store_errors():
            cursor = self._chunks.find({}, projection={"_id": 0}).sort("chunk_id", 1)
            async for doc in cursor:
                yield ChunkDocument.model_validate(doc)

    # ------------------------------------------------------------ dead letters

    async def append_dead_letters(self, records: Sequence[DeadLetterRecord]) -> None:
        ops: list[InsertOne[Doc] | ReplaceOne[Doc]] = []
        for r in records:
            body: Doc = {
                "run_id": r.run_id,
                "stage": r.stage,
                "doc_id": r.doc_id,
                "reason": r.reason,
                "at": r.at,
            }
            if r.doc_id is None:
                ops.append(InsertOne(body))
            else:
                key = {"run_id": r.run_id, "stage": r.stage, "doc_id": r.doc_id}
                ops.append(ReplaceOne(key, body, upsert=True))
        if not ops:
            return
        async with store_errors():
            await self._dlq.bulk_write(ops, ordered=False)

    async def count_dead_letters(self, run_id: str) -> int:
        wanted = _require_str(run_id, "run_id")
        async with store_errors():
            return int(await self._dlq.count_documents({"run_id": wanted}))
