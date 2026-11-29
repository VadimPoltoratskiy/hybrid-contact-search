"""The ingestion run, A2-A10, orchestrated through ports (ARCH-03; SPEC-02).

``run_ingest`` owns the whole run: arguments, the dimension and embedding-model guards, the run
record, the per-source loop, the per-document steps, reconciliation, watermarks, the digest,
the report lines and the exit code. ``bootstrap/ingest.py`` only builds the dependencies and
prints the outcome.

Per document (file order): doc state (A4: tenant conflict, hash skip), rules plus the gazetteer
place scan (A6 step 1), at most one chat-model call for leftovers (A6), merge, gazetteer geo (A7:
structured and model addresses, then rule place mentions, fine first and then coarse, each in
text order, then zips; S02-AC-37, S02-AC-41),
tenant-scoped entity resolution (A8), chunking with the embed header (A5, A9), batched embedding
(A9), write then shrink-delete then hash commit (A10). Place mentions only select a gazetteer
entry for the geo fields; they never set keys, links or scope (S02-AC-18, S02-AC-37).

Failure handling (AC-12): each document runs inside one ``except Exception`` boundary that
dead-letters it with the stage being run and continues. ``StoreUnavailable`` is re-raised past
that boundary (except inside entity resolution, where it is ``directory_error``) and stops the
run with exit 1. Logs and outputs carry codes, ids and exception type names only, never row
text, model text, key values or exception messages (S02-AC-32).
"""

import argparse
import asyncio
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from typing import Final, NoReturn

from contact_search.domain import extraction, geohash, rules
from contact_search.domain.contracts import (
    CHUNK_SIZE,
    EMBED_BATCH_SIZE,
    DeadLetterReason,
    DeadLetterStage,
    SourceName,
)
from contact_search.domain.entity_resolution import deterministic_links, finalise, fuzzy_links
from contact_search.domain.hashing import chunk_set_digest, content_hash
from contact_search.domain.models import (
    CanonicalDocument,
    ChunkDocument,
    ContactKeys,
    ContactLink,
    DeadLetterRecord,
    DocState,
    DocumentChunks,
    DocWriteResult,
    GeocoderError,
    GeoMatch,
    RunRecord,
    SourceWindow,
    StoreError,
    StoreUnavailable,
)
from contact_search.ingestion import chunking
from contact_search.ingestion.extract import SOURCES, Row, SourceReader, SourceUnavailable
from contact_search.ingestion.normalise import NormalisedRow, Rejected, normalise
from contact_search.ports import ChatModel, ContactDirectory, Embedder, Geocoder, IngestStore

logger = logging.getLogger(__name__)

EMBED_BATCH: Final = EMBED_BATCH_SIZE
EXTRACT_TIMEOUT_S: Final = 30.0
MODEL_INPUT_MAX_CHARS: Final = CHUNK_SIZE
RUN_ID_RE: Final = re.compile(r"^run-\d{6}$")
USAGE: Final = "usage: hcs ingest --all [--retry-window run-NNNNNN]"
STORE_HINT: Final = "hint: start Atlas with `docker compose up -d --wait`, then retry"

# The reason recorded when an unexpected exception escapes a stage (Contracts 9 codes only).
_FALLBACK_REASON: Final[Mapping[DeadLetterStage, DeadLetterReason]] = {
    "normalise": "invalid_structured_value",
    "extract": "llm_error",
    "resolve": "directory_error",
    "embed": "embed_error",
    "upsert": "write_error",
}


# ---------------------------------------------------------------- inputs and outputs


@dataclass(frozen=True)
class IngestDeps:
    store: IngestStore
    directory: ContactDirectory
    geocoder: Geocoder
    chat: ChatModel
    embedder: Embedder
    read_source: SourceReader
    clock: Callable[[], datetime]


@dataclass(frozen=True)
class IngestConfig:
    today: date | None
    embed_dims: int
    db_name: str
    extract_timeout_s: float = EXTRACT_TIMEOUT_S


@dataclass(frozen=True)
class RunOutcome:
    exit_code: int
    stdout: list[str]
    stderr: list[str]


@dataclass
class SourceCounts:
    read: int = 0
    upserted: int = 0
    skipped: int = 0
    dlq: int = 0
    chunks_written: int = 0
    chunks_deleted: int = 0
    llm_calls: int = 0

    def reconciles(self) -> bool:
        return self.read == self.upserted + self.skipped + self.dlq

    def add(self, other: "SourceCounts") -> None:
        self.read += other.read
        self.upserted += other.upserted
        self.skipped += other.skipped
        self.dlq += other.dlq
        self.chunks_written += other.chunks_written
        self.chunks_deleted += other.chunks_deleted
        self.llm_calls += other.llm_calls

    def fields(self) -> str:
        return (
            f"read={self.read} upserted={self.upserted} skipped={self.skipped} dlq={self.dlq}"
            f" chunks_written={self.chunks_written} chunks_deleted={self.chunks_deleted}"
            f" llm_calls={self.llm_calls}"
        )


# ---------------------------------------------------------------- arguments


class UsageError(Exception):
    """A bad ``hcs ingest`` invocation (exit 2). The message never echoes argument values."""


@dataclass(frozen=True)
class IngestArgs:
    all: bool
    retry_window: str | None


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        if message.startswith("unrecognized arguments"):
            message = "unrecognized arguments"
        raise UsageError(message)

    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        raise UsageError("usage")


def parse_args(argv: Sequence[str]) -> IngestArgs:
    """``--all`` is required; ``--retry-window`` must match ``run-NNNNNN`` (S02-AC-33)."""
    parser = _ArgumentParser(prog="hcs ingest", add_help=False)
    parser.add_argument("--all", action="store_true", required=True)
    parser.add_argument("--retry-window", dest="retry_window", default=None)
    namespace = parser.parse_args(list(argv))
    retry_window = namespace.retry_window
    if retry_window is not None and not RUN_ID_RE.match(retry_window):
        raise UsageError("--retry-window must be a run id of the form run-NNNNNN")
    return IngestArgs(all=bool(namespace.all), retry_window=retry_window)


# ---------------------------------------------------------------- report


def _iso(value: datetime) -> str:
    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return aware.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def report_lines(
    *,
    run_id: str,
    retry_of: str | None,
    upper_bound: datetime,
    db_name: str,
    embedding_model: str,
    per_source: Mapping[str, SourceCounts],
    digest: str | None,
) -> list[str]:
    """The Contracts 10 lines: header, one line per source in order, total, digest."""
    lines = [
        f"ingest run={run_id} retry_of={retry_of or 'none'} upper_bound={_iso(upper_bound)}"
        f" db={db_name} embedding_model={embedding_model}"
    ]
    total = SourceCounts()
    for source in SOURCES:
        counts = per_source.get(source)
        if counts is None:
            continue
        total.add(counts)
        lines.append(f"source={source} {counts.fields()}")
    lines.append(f"total {total.fields()}")
    if digest is not None:
        lines.append(f"digest={digest}")
    return lines


def next_run_id(latest: str | None) -> str:
    sequence = int(latest[4:]) + 1 if latest else 1
    return f"run-{sequence:06d}"


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


# ---------------------------------------------------------------- per-document work


class _DocFailed(Exception):  # internal control flow inside one document
    def __init__(self, stage: DeadLetterStage, reason: DeadLetterReason) -> None:
        self.stage: DeadLetterStage = stage
        self.reason: DeadLetterReason = reason
        super().__init__(f"{stage}/{reason}")


@dataclass(frozen=True)
class _Geo:
    zip: str | None = None
    city: str | None = None
    neighbourhood: str | None = None
    geohash5: str | None = None
    geohash6: str | None = None


@dataclass(frozen=True)
class _Prepared:
    doc: CanonicalDocument
    content_hash: str
    pieces: list[tuple[int, str, str]]
    header: str
    signals: extraction.DocumentSignals
    geo: _Geo
    links: tuple[ContactLink, ...]
    contact_ids: tuple[str, ...]


@dataclass
class _Batch:
    docs: list[_Prepared] = field(default_factory=list)
    doc_ids: set[str] = field(default_factory=set)
    chunk_count: int = 0

    def add(self, prepared: _Prepared) -> None:
        self.docs.append(prepared)
        self.doc_ids.add(prepared.doc.doc_id)
        self.chunk_count += len(prepared.pieces)


def _geo_fields(match: GeoMatch | None) -> _Geo:
    if match is None:
        return _Geo()
    if match.precision == "fine":
        g6 = geohash.encode(match.lat, match.lng, 6)
        return _Geo(match.zip, match.city, match.neighbourhood, g6[:5], g6)
    return _Geo(match.zip, match.city, match.neighbourhood)


def _first_mention(mentions: Sequence[GeoMatch]) -> GeoMatch | None:
    """The rule place mention A7 tries: fine first, then coarse (Contracts 5, S02-Q17, S02-AC-41).

    ``mentions`` is the scan result in text order. The first mention whose gazetteer precision is
    ``"fine"`` (street or neighbourhood) wins; with none, the first coarse mention (city or zip)
    wins; with no mentions, ``None``. Precision is read only from the ``GeoMatch`` the gazetteer
    gave, never re-derived from ``kind`` or from text, and no mention is geocoded again.
    """
    for mention in mentions:
        if mention.precision == "fine":
            return mention
    return mentions[0] if mentions else None


def _distinct(values: Sequence[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        if value and value not in out:
            out.append(value)
    return out


class _Run:
    def __init__(self, deps: IngestDeps, config: IngestConfig, run_id: str) -> None:
        self.deps = deps
        self.config = config
        self.run_id = run_id
        self._stage: DeadLetterStage = "normalise"

    # -------------------------------------------------------------- dead letters

    async def _dead_letter(
        self,
        counts: SourceCounts,
        stage: DeadLetterStage,
        doc_id: str | None,
        reason: DeadLetterReason,
    ) -> None:
        record = DeadLetterRecord(
            run_id=self.run_id, stage=stage, doc_id=doc_id, reason=reason, at=self.deps.clock()
        )
        await self.deps.store.append_dead_letters([record])
        counts.dlq += 1
        logger.info(
            "dead_letter run_id=%s stage=%s doc_id=%s reason=%s",
            self.run_id,
            stage,
            doc_id,
            reason,
        )

    # -------------------------------------------------------------- source loop

    async def process_source(self, source: SourceName, rows: Sequence[Row]) -> SourceCounts:
        counts = SourceCounts()
        batch = _Batch()
        for row in rows:
            counts.read += 1
            normalised = await self._normalise(source, row, counts)
            if normalised is None:
                continue
            if normalised.doc.doc_id in batch.doc_ids:
                await self._flush(batch, counts)
                batch = _Batch()
            prepared = await self._guarded_prepare(normalised, counts)
            if prepared is None:
                continue
            if batch.docs and batch.chunk_count + len(prepared.pieces) > EMBED_BATCH:
                await self._flush(batch, counts)
                batch = _Batch()
            batch.add(prepared)
        await self._flush(batch, counts)
        return counts

    async def _normalise(
        self, source: SourceName, row: Row, counts: SourceCounts
    ) -> NormalisedRow | None:
        try:
            result = normalise(source, row)
        except Exception as exc:
            logger.warning("normalise error source=%s error=%s", source, type(exc).__name__)
            await self._dead_letter(counts, "normalise", None, _FALLBACK_REASON["normalise"])
            return None
        if isinstance(result, Rejected):
            await self._dead_letter(counts, "normalise", result.doc_id, result.reason)
            return None
        return result

    async def _guarded_prepare(
        self, normalised: NormalisedRow, counts: SourceCounts
    ) -> _Prepared | None:
        doc_id = normalised.doc.doc_id
        self._stage = "upsert"
        try:
            return await self._prepare(normalised, counts)
        except StoreUnavailable:
            raise
        except _DocFailed as failed:
            stage, reason = failed.stage, failed.reason
        except Exception as exc:
            stage, reason = self._stage, _FALLBACK_REASON[self._stage]
            logger.warning(
                "document error doc_id=%s stage=%s error=%s", doc_id, stage, type(exc).__name__
            )
        await self._dead_letter(counts, stage, doc_id, reason)
        return None

    async def _prepare(self, normalised: NormalisedRow, counts: SourceCounts) -> _Prepared | None:
        doc = normalised.doc
        store = self.deps.store

        # A4: doc state. A tenant conflict is caught before any model call (S02-AC-35).
        self._stage = "upsert"
        states = await store.get_doc_states([doc.doc_id])
        state = states.get(doc.doc_id)
        digest = content_hash(doc)
        if state is not None:
            if state.tenant_id != doc.tenant_id:
                raise _DocFailed("upsert", "tenant_conflict")
            if state.content_hash == digest:
                counts.skipped += 1
                return None

        # A6: rules first, then at most one model call for leftovers (S02-AC-13..15).
        self._stage = "extract"
        found = rules.extract(doc.text)
        keys = ContactKeys(
            contact_id=doc.contact_keys.contact_id,
            emails=tuple(sorted({*doc.contact_keys.emails, *found.emails})),
            phones=tuple(sorted({*doc.contact_keys.phones, *found.phones})),
        )
        zips = _distinct([doc.structured.zip or "", *found.zips])
        mentions = await self._place_mentions(doc)
        validated: extraction.ValidatedSignals | None = None
        if extraction.needs_model(
            has_free_text=normalised.has_free_text,
            contact_keys=keys,
            structured_names=doc.structured.person_names,
            structured_addresses=doc.structured.addresses,
            zips=zips,
            has_place_mention=bool(mentions),
        ):
            validated = await self._extract(doc, counts)
        signals = extraction.merge_signals(found, doc.structured, validated)

        # A7: geo from the gazetteer only (ADR-009); first match in Contracts 5 order:
        # structured then model addresses, rule place mentions (fine first and then coarse,
        # each in text order), zips (S02-AC-37, S02-AC-41).
        self._stage = "resolve"
        match = await self._geocode(doc.doc_id, signals.addresses)
        if match is None:
            match = _first_mention(mentions)
        if match is None:
            match = await self._geocode(doc.doc_id, zips)
        geo = _geo_fields(match)

        # A8: links, always inside the document's tenant (S02-AC-22..24).
        links, contact_ids = await self._links(doc, keys, signals.person_names, geo.geohash6)

        # A5 and the A9 header.
        self._stage = "embed"
        pieces = chunking.split(doc.doc_id, doc.text)
        header = chunking.embed_header(doc.source, doc.event_date, geo.neighbourhood, geo.city)
        return _Prepared(doc, digest, pieces, header, signals, geo, links, contact_ids)

    async def _extract(
        self, doc: CanonicalDocument, counts: SourceCounts
    ) -> extraction.ValidatedSignals:
        counts.llm_calls += 1
        try:
            raw = await asyncio.wait_for(
                self.deps.chat.extract_signals(doc.text[:MODEL_INPUT_MAX_CHARS], source=doc.source),
                self.config.extract_timeout_s,
            )
        except Exception as exc:
            logger.warning("extract error doc_id=%s error=%s", doc.doc_id, type(exc).__name__)
            raise _DocFailed("extract", "llm_error") from None
        try:
            validated, drops = extraction.validate_signals(raw, doc_id=doc.doc_id)
        except extraction.MalformedOutput:
            raise _DocFailed("extract", "llm_malformed_output") from None
        for drop in drops:
            logger.info(
                "extraction drop doc_id=%s field=%s reason=%s", drop.doc_id, drop.field, drop.reason
            )
        return validated

    async def _place_mentions(self, doc: CanonicalDocument) -> list[GeoMatch]:
        """The rule place scan (S02-AC-37); a geocoder error means no mentions (S02-AC-21)."""
        try:
            return await self.deps.geocoder.find_places(doc.text)
        except GeocoderError as exc:
            logger.info("geocoder error doc_id=%s error=%s", doc.doc_id, type(exc).__name__)
            return []

    async def _geocode(self, doc_id: str, candidates: Sequence[str]) -> GeoMatch | None:
        for text in _distinct(candidates):
            try:
                match = await self.deps.geocoder.geocode(text)
            except GeocoderError as exc:
                logger.info("geocoder error doc_id=%s error=%s", doc_id, type(exc).__name__)
                continue
            if match is not None:
                return match
        return None

    async def _links(
        self,
        doc: CanonicalDocument,
        keys: ContactKeys,
        person_names: Sequence[str],
        geohash6: str | None,
    ) -> tuple[tuple[ContactLink, ...], tuple[str, ...]]:
        directory = self.deps.directory
        tenant_id = doc.tenant_id
        try:
            by_id = (
                await directory.find_by_contact_ids(tenant_id, [keys.contact_id])
                if keys.contact_id
                else []
            )
            by_email = (
                await directory.find_by_emails(tenant_id, list(keys.emails)) if keys.emails else []
            )
            by_phone = (
                await directory.find_by_phones(tenant_id, list(keys.phones)) if keys.phones else []
            )
            links = deterministic_links(by_id, by_email, by_phone)
            if not links and geohash6 and person_names:
                candidates = await directory.find_by_geohash6(tenant_id, geohash6)
                links = fuzzy_links(person_names, candidates)
        except Exception as exc:
            logger.warning("directory error doc_id=%s error=%s", doc.doc_id, type(exc).__name__)
            raise _DocFailed("resolve", "directory_error") from None
        return finalise(links)

    # -------------------------------------------------------------- batch: embed, write, commit

    def _chunks(self, prepared: _Prepared, vectors: Sequence[Sequence[float]]) -> DocumentChunks:
        doc, geo, signals = prepared.doc, prepared.geo, prepared.signals
        event_date = datetime.combine(doc.event_date, time(0, 0), UTC)
        chunks = tuple(
            ChunkDocument(
                chunk_id=chunk_id,
                doc_id=doc.doc_id,
                ordinal=ordinal,
                tenant_id=doc.tenant_id,
                agent_ids=(doc.attrs.agent_id,),
                links=prepared.links,
                contact_ids=prepared.contact_ids,
                source=doc.source,
                event_date=event_date,
                text=text,
                zip=geo.zip,
                city=geo.city,
                neighbourhood=geo.neighbourhood,
                geohash5=geo.geohash5,
                geohash6=geo.geohash6,
                property_type=signals.property_type,
                beds=signals.beds,
                features=signals.features,
                intent=signals.intent,
                embedding=tuple(float(x) for x in vector),
                embedding_model=self.deps.embedder.model_id,
            )
            for (ordinal, chunk_id, text), vector in zip(prepared.pieces, vectors, strict=True)
        )
        return DocumentChunks(doc_id=doc.doc_id, tenant_id=doc.tenant_id, chunks=chunks)

    async def _flush(self, batch: _Batch, counts: SourceCounts) -> None:
        if not batch.docs:
            return
        failures: dict[str, tuple[DeadLetterStage, DeadLetterReason]] = {}
        await self._embed_and_write(batch, counts, failures)
        for prepared in batch.docs:
            failure = failures.get(prepared.doc.doc_id)
            if failure is not None:
                await self._dead_letter(counts, failure[0], prepared.doc.doc_id, failure[1])

    async def _embed_and_write(
        self,
        batch: _Batch,
        counts: SourceCounts,
        failures: dict[str, tuple[DeadLetterStage, DeadLetterReason]],
    ) -> None:
        texts = [chunking.embed_text(p.header, text) for p in batch.docs for _, _, text in p.pieces]
        try:
            vectors = await self.deps.embedder.embed_documents(texts)
            if len(vectors) != len(texts):
                raise ValueError("vector count differs from input count")
        except Exception as exc:
            logger.warning(
                "embed error batch_docs=%d error=%s", len(batch.docs), type(exc).__name__
            )
            for prepared in batch.docs:
                failures[prepared.doc.doc_id] = ("embed", "embed_error")
            return

        ready: list[tuple[_Prepared, DocumentChunks]] = []
        offset = 0
        for prepared in batch.docs:
            own = vectors[offset : offset + len(prepared.pieces)]
            offset += len(prepared.pieces)
            if any(len(v) != self.config.embed_dims for v in own):
                failures[prepared.doc.doc_id] = ("embed", "dimension_mismatch")
                continue
            try:
                ready.append((prepared, self._chunks(prepared, own)))
            except Exception as exc:
                logger.warning(
                    "chunk build error doc_id=%s error=%s",
                    prepared.doc.doc_id,
                    type(exc).__name__,
                )
                failures[prepared.doc.doc_id] = ("upsert", "write_error")
        if not ready:
            return

        # A10: replace by chunk_id and shrink-delete, then (only then) commit hashes.
        store = self.deps.store
        try:
            results = await store.write_document_chunks([chunks for _, chunks in ready])
        except StoreUnavailable:
            raise
        except Exception as exc:
            logger.warning("write error batch_docs=%d error=%s", len(ready), type(exc).__name__)
            for prepared, _ in ready:
                failures[prepared.doc.doc_id] = ("upsert", "write_error")
            return
        by_id: dict[str, DocWriteResult] = {r.doc_id: r for r in results}
        written: list[tuple[_Prepared, DocWriteResult]] = []
        for prepared, _ in ready:
            result = by_id.get(prepared.doc.doc_id)
            if result is None or not result.ok:
                failures[prepared.doc.doc_id] = ("upsert", "write_error")
            else:
                written.append((prepared, result))
        if not written:
            return
        states = [
            DocState(
                doc_id=p.doc.doc_id,
                tenant_id=p.doc.tenant_id,
                content_hash=p.content_hash,
                last_run_id=self.run_id,
            )
            for p, _ in written
        ]
        try:
            await store.commit_doc_states(states)
        except StoreUnavailable:
            raise
        except Exception as exc:
            logger.warning("commit error batch_docs=%d error=%s", len(written), type(exc).__name__)
            for prepared, _ in written:
                failures[prepared.doc.doc_id] = ("upsert", "write_error")
            return
        counts.upserted += len(written)
        counts.chunks_written += sum(r.chunks_written for _, r in written)
        counts.chunks_deleted += sum(r.chunks_deleted for _, r in written)


# ---------------------------------------------------------------- run


def _refuse(message: str) -> RunOutcome:
    logger.warning("ingest refused")
    return RunOutcome(exit_code=2, stdout=[], stderr=[message])


async def run_ingest(argv: Sequence[str], deps: IngestDeps, config: IngestConfig) -> RunOutcome:
    """One ``hcs ingest`` run. Exit codes: 0 ok, 1 source or store failure, 2 refused."""
    try:
        args = parse_args(argv)
    except UsageError as exc:
        return RunOutcome(exit_code=2, stdout=[], stderr=[f"error: {exc}", USAGE])

    store = deps.store
    model_id = deps.embedder.model_id
    db = config.db_name
    stderr: list[str] = []
    per_source: dict[str, SourceCounts] = {}
    current_source: str | None = None
    exit_code = 0
    run_id: str | None = None
    upper_bound: datetime | None = None
    try:
        # Guards: before any run record or row read (S02-AC-29, S02-AC-36).
        dims = await store.vector_index_dimensions()
        if dims is None:
            return _refuse(
                f"error: vector index contact_chunks_vec is missing (numDimensions=missing,"
                f" HCS_EMBED_DIMS={config.embed_dims}) in HCS_DB={db};"
                " run `hcs indexes apply --wait` first"
            )
        if dims != config.embed_dims:
            return _refuse(
                f"error: contact_chunks_vec numDimensions={dims} differs from"
                f" HCS_EMBED_DIMS={config.embed_dims} in HCS_DB={db}; set HCS_EMBED_DIMS to"
                " the index value, or use another HCS_DB and run `hcs indexes apply --wait`"
            )
        foreign = await store.find_foreign_embedding_model(model_id)
        if foreign is not None:
            return _refuse(
                f"error: stored chunks have embedding_model={foreign} but the configured"
                f" embedder is embedding_model={model_id} in HCS_DB={db}; use another HCS_DB"
                " for this provider (D14)"
            )
        retried: RunRecord | None = None
        if args.retry_window is not None:
            retried = await store.get_run(args.retry_window)
            if retried is None:
                return _refuse(
                    f"error: --retry-window {args.retry_window} is not a recorded run in"
                    f" HCS_DB={db}"
                )

        # Run record, stored before any row is read (S02-AC-2, S02-AC-3).
        run_id = next_run_id(await store.latest_run_id())
        if config.today is not None:
            upper_bound = datetime.combine(config.today, time(23, 59, 59), UTC)
        else:
            upper_bound = _utc(deps.clock())
        watermarks = await store.get_watermarks()
        if retried is not None:
            windows = dict(retried.windows)
        else:
            windows = {
                source: SourceWindow(from_=watermarks.get(source), to=upper_bound)
                for source in SOURCES
            }
        await store.record_run(
            RunRecord(
                run_id=run_id,
                retry_of=retried.run_id if retried is not None else None,
                run_upper_bound=upper_bound,
                windows=windows,
            )
        )

        run = _Run(deps, config, run_id)
        for source in SOURCES:
            current_source = source
            per_source[source] = SourceCounts()
            window = windows.get(source)
            if window is None:
                exit_code = 1
                stderr.append(f"error: source={source} reason=no_window")
                continue
            try:
                rows = deps.read_source(source, window)
            except SourceUnavailable as exc:
                exit_code = 1
                logger.warning("source failed source=%s reason=%s", source, exc.reason)
                stderr.append(f"error: source={source} reason={exc.reason}")
                continue
            counts = await run.process_source(source, rows)
            per_source[source] = counts
            if counts.reconciles():
                current = watermarks.get(source)
                value = window.to if current is None else max(_utc(current), window.to)
                await store.set_watermark(source, value, run_id)
            else:
                exit_code = 1
                stderr.append(f"error: source={source} reason=reconciliation_failed")
        current_source = None
        digest = chunk_set_digest([chunk async for chunk in store.iter_chunks()])
    except StoreError as exc:
        unavailable = isinstance(exc, StoreUnavailable)
        reason = "store_unavailable" if unavailable else "store_error"
        where = f"source={current_source} " if current_source else ""
        logger.warning("ingest stopped %sreason=%s", where, reason)
        stderr.append(f"error: {where}reason={reason}")
        if unavailable:
            stderr.append(STORE_HINT)
        stdout: list[str] = []
        if run_id is not None and upper_bound is not None:
            stdout = report_lines(
                run_id=run_id,
                retry_of=args.retry_window,
                upper_bound=upper_bound,
                db_name=db,
                embedding_model=model_id,
                per_source=per_source,
                digest=None,
            )
        return RunOutcome(exit_code=1, stdout=stdout, stderr=stderr)

    stdout = report_lines(
        run_id=run_id,
        retry_of=args.retry_window,
        upper_bound=upper_bound,
        db_name=db,
        embedding_model=model_id,
        per_source=per_source,
        digest=digest,
    )
    return RunOutcome(exit_code=exit_code, stdout=stdout, stderr=stderr)
