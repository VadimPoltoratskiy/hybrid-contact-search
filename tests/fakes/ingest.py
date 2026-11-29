"""In-memory fakes, spies and Parquet row builders for the ingestion tests (P02a-T1).

Test code only. Fakes are plain classes that satisfy the PLAN-00 ports structurally (checked by
mypy-style assignments at the bottom). No OpenAI import anywhere (TEST-01), and never the
salted built-in hash (A.10).
"""

import copy
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

import pyarrow as pa
import pyarrow.parquet as pq

from contact_search.adapters.fake_models import HashingEmbedder, HeuristicChatModel
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain import geohash
from contact_search.domain.contracts import PlaceKind, Precision
from contact_search.domain.models import (
    ChunkDocument,
    ContactRef,
    DeadLetterRecord,
    DocState,
    DocumentChunks,
    DocWriteResult,
    EvidencePassage,
    GeoMatch,
    ModelError,
    RunRecord,
    SourceWindow,
    StoreUnavailable,
)
from contact_search.domain.normalize import normalize_email, normalize_phone, normalize_place
from contact_search.ports import ChatModel, ContactDirectory, Embedder, Geocoder, IngestStore

INGEST_STORE_METHODS: Final = frozenset(
    {
        "vector_index_dimensions",
        "find_foreign_embedding_model",
        "latest_run_id",
        "record_run",
        "get_run",
        "get_watermarks",
        "set_watermark",
        "get_doc_states",
        "commit_doc_states",
        "write_document_chunks",
        "append_dead_letters",
        "count_dead_letters",
        "iter_chunks",
    }
)
WRITE_METHODS: Final = frozenset(
    {
        "record_run",
        "set_watermark",
        "commit_doc_states",
        "write_document_chunks",
        "append_dead_letters",
    }
)


class SimulatedCrash(BaseException):
    """A process crash between the chunk write and the hash commit (never caught by AC-12)."""


# ---------------------------------------------------------------- IngestStore


class InMemoryIngestStore:
    """Implements ``IngestStore``. Deep-copies what it stores and records every call."""

    def __init__(
        self,
        *,
        vector_dims: int | None = 512,
        fail_write_doc_ids: Iterable[str] = (),
        raise_on: Mapping[str, BaseException] | None = None,
        crash_after_write_doc_ids: Iterable[str] = (),
        chunks: Iterable[ChunkDocument] = (),
    ) -> None:
        hooks = dict(raise_on or {})
        unknown = set(hooks) - INGEST_STORE_METHODS
        if unknown:
            raise KeyError(f"not an IngestStore method: {sorted(unknown)}")
        self.vector_dims = vector_dims
        self.fail_write_doc_ids: set[str] = set(fail_write_doc_ids)
        self.raise_on: dict[str, BaseException] = hooks
        self.crash_after_write_doc_ids: set[str] = set(crash_after_write_doc_ids)
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.chunks: dict[str, ChunkDocument] = {
            c.chunk_id: c.model_copy(deep=True) for c in chunks
        }
        self.doc_states: dict[str, DocState] = {}
        self.watermarks: dict[str, tuple[datetime, str]] = {}
        self.runs: dict[str, RunRecord] = {}
        self.dead_letters: list[DeadLetterRecord] = []

    def _enter(self, name: str, *args: Any) -> None:
        self.calls.append((name, copy.deepcopy(args)))
        exc = self.raise_on.get(name)
        if exc is not None:
            raise exc

    def call_names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def write_calls(self) -> list[str]:
        return [name for name in self.call_names() if name in WRITE_METHODS]

    # -------------------------------------------------------------- port methods

    async def vector_index_dimensions(self) -> int | None:
        self._enter("vector_index_dimensions")
        return self.vector_dims

    async def find_foreign_embedding_model(self, expected: str) -> str | None:
        self._enter("find_foreign_embedding_model", expected)
        for chunk_id in sorted(self.chunks):
            model = self.chunks[chunk_id].embedding_model
            if model != expected:
                return model or "<missing>"
        return None

    async def latest_run_id(self) -> str | None:
        self._enter("latest_run_id")
        return max(self.runs) if self.runs else None

    async def record_run(self, run: RunRecord) -> None:
        self._enter("record_run", run)
        self.runs[run.run_id] = run.model_copy(deep=True)

    async def get_run(self, run_id: str) -> RunRecord | None:
        self._enter("get_run", run_id)
        run = self.runs.get(run_id)
        return run.model_copy(deep=True) if run is not None else None

    async def get_watermarks(self) -> dict[str, datetime]:
        self._enter("get_watermarks")
        return {source: value for source, (value, _) in self.watermarks.items()}

    async def set_watermark(self, source: str, value: datetime, run_id: str) -> None:
        self._enter("set_watermark", source, value, run_id)
        self.watermarks[source] = (value, run_id)

    async def get_doc_states(self, doc_ids: Sequence[str]) -> dict[str, DocState]:
        self._enter("get_doc_states", list(doc_ids))
        return {d: self.doc_states[d].model_copy() for d in doc_ids if d in self.doc_states}

    async def commit_doc_states(self, states: Sequence[DocState]) -> None:
        self._enter("commit_doc_states", list(states))
        crashing = {s.doc_id for s in states} & self.crash_after_write_doc_ids
        if crashing:
            self.crash_after_write_doc_ids -= crashing  # one-shot, so the replay can finish
            raise SimulatedCrash(sorted(crashing))
        for state in states:
            self.doc_states[state.doc_id] = state.model_copy()

    async def write_document_chunks(self, docs: Sequence[DocumentChunks]) -> list[DocWriteResult]:
        self._enter("write_document_chunks", list(docs))
        results: list[DocWriteResult] = []
        for doc in docs:
            if doc.doc_id in self.fail_write_doc_ids:
                results.append(
                    DocWriteResult(
                        doc_id=doc.doc_id,
                        ok=False,
                        chunks_written=0,
                        chunks_deleted=0,
                        reason="write_error",
                    )
                )
                continue
            for chunk in doc.chunks:
                self.chunks[chunk.chunk_id] = chunk.model_copy(deep=True)
            stale = [
                cid
                for cid, c in self.chunks.items()
                if c.doc_id == doc.doc_id and c.ordinal >= len(doc.chunks)
            ]
            for cid in stale:
                del self.chunks[cid]
            results.append(
                DocWriteResult(
                    doc_id=doc.doc_id,
                    ok=True,
                    chunks_written=len(doc.chunks),
                    chunks_deleted=len(stale),
                    reason=None,
                )
            )
        return results

    async def append_dead_letters(self, records: Sequence[DeadLetterRecord]) -> None:
        self._enter("append_dead_letters", list(records))
        self.dead_letters.extend(r.model_copy() for r in records)

    async def count_dead_letters(self, run_id: str) -> int:
        self._enter("count_dead_letters", run_id)
        return sum(1 for r in self.dead_letters if r.run_id == run_id)

    async def iter_chunks(self) -> AsyncIterator[ChunkDocument]:
        self._enter("iter_chunks")
        for chunk_id in sorted(self.chunks):
            yield self.chunks[chunk_id].model_copy(deep=True)

    # -------------------------------------------------------------- test helpers

    def sorted_chunks(self) -> list[ChunkDocument]:
        return [self.chunks[cid].model_copy(deep=True) for cid in sorted(self.chunks)]

    def dlq(self) -> list[tuple[str, str | None, str]]:
        return [(r.stage, r.doc_id, r.reason) for r in self.dead_letters]


# ---------------------------------------------------------------- ContactDirectory


@dataclass(frozen=True)
class DirectoryContact:
    tenant_id: str
    contact_id: str
    first_name: str
    last_name: str
    email: str | None = None
    phone: str | None = None
    geohash6: str | None = None

    def ref(self) -> ContactRef:
        return ContactRef(
            contact_id=self.contact_id, first_name=self.first_name, last_name=self.last_name
        )


class InMemoryContactDirectory:
    """Implements ``ContactDirectory``: read-only, every lookup filtered by ``tenant_id``."""

    def __init__(
        self,
        contacts: Iterable[DirectoryContact] = (),
        *,
        raise_for_tenants: Iterable[str] = (),
    ) -> None:
        self._contacts = tuple(contacts)
        self.raise_for_tenants: set[str] = set(raise_for_tenants)
        self.calls: list[tuple[str, str, tuple[str, ...]]] = []

    def _scan(self, name: str, tenant_id: str, values: Sequence[str]) -> list[DirectoryContact]:
        self.calls.append((name, tenant_id, tuple(values)))
        if tenant_id in self.raise_for_tenants:
            raise StoreUnavailable("directory down")
        return [c for c in self._contacts if c.tenant_id == tenant_id]

    async def find_by_contact_ids(
        self, tenant_id: str, contact_ids: Sequence[str]
    ) -> list[ContactRef]:
        wanted = set(contact_ids)
        hits = self._scan("find_by_contact_ids", tenant_id, contact_ids)
        return [c.ref() for c in hits if c.contact_id in wanted]

    async def find_by_emails(self, tenant_id: str, emails: Sequence[str]) -> list[ContactRef]:
        wanted = {normalize_email(e) for e in emails}
        hits = self._scan("find_by_emails", tenant_id, emails)
        return [c.ref() for c in hits if c.email is not None and normalize_email(c.email) in wanted]

    async def find_by_phones(self, tenant_id: str, phones: Sequence[str]) -> list[ContactRef]:
        wanted = {normalize_phone(p) for p in phones}
        hits = self._scan("find_by_phones", tenant_id, phones)
        return [c.ref() for c in hits if c.phone is not None and normalize_phone(c.phone) in wanted]

    async def find_by_geohash6(self, tenant_id: str, geohash6: str) -> list[ContactRef]:
        hits = self._scan("find_by_geohash6", tenant_id, (geohash6,))
        return [c.ref() for c in hits if c.geohash6 == geohash6]


# ---------------------------------------------------------------- Geocoder


def geo_match(
    name: str,
    lat: float,
    lng: float,
    *,
    kind: PlaceKind = "street",
    precision: Precision = "fine",
    zip: str | None = None,
    city: str | None = None,
    neighbourhood: str | None = None,
) -> GeoMatch:
    g6 = geohash.encode(lat, lng, 6)
    return GeoMatch(
        place_id=f"pl_{normalize_place(name).replace(' ', '_')}",
        kind=kind,
        name=name,
        precision=precision,
        lat=lat,
        lng=lng,
        zip=zip,
        city=city,
        neighbourhood=neighbourhood,
        geohash6=g6,
        geohash5=g6[:5],
    )


LAKEVIEW_DRIVE: Final = geo_match(
    "Lakeview Drive", 30.31456, -97.81234, zip="40712", city="Harrow Bay", neighbourhood="Lakeview"
)
MILL_ROAD: Final = geo_match(
    "Mill Road", 30.3315, -97.8270, zip="40713", city="Harrow Bay", neighbourhood="Old Mill"
)
ZIP_40712: Final = geo_match(
    "40712",
    30.3101,
    -97.8065,
    kind="zip",
    precision="coarse",
    zip="40712",
    city="Harrow Bay",
    neighbourhood=None,
)
HARROW_BAY: Final = geo_match(
    "Harrow Bay", 30.2950, -97.7900, kind="city", precision="coarse", city="Harrow Bay"
)


def default_places() -> dict[str, GeoMatch]:
    return {
        "lakeview drive": LAKEVIEW_DRIVE,
        "lakeview dr": LAKEVIEW_DRIVE,
        "mill road": MILL_ROAD,
        "mill rd": MILL_ROAD,
        "40712": ZIP_40712,
        "harrow bay": HARROW_BAY,
    }


# P02c places (S02-AC-37..39): each fine street sits in its own geohash6 cell.
SPARROW_WAY: Final = geo_match(
    "Sparrow Way", 30.3480, -97.8450, zip="40713", city="Harrow Bay", neighbourhood="Old Mill"
)
COPPER_WAY: Final = geo_match(
    "Copper Way", 30.3000, -97.8300, zip="40712", city="Harrow Bay", neighbourhood="Lakeview"
)
LAKEVIEW_NBHD: Final = geo_match(
    "Lakeview",
    30.3139,
    -97.8107,
    kind="neighbourhood",
    zip="40712",
    city="Harrow Bay",
    neighbourhood="Lakeview",
)


def street_places() -> dict[str, GeoMatch]:
    """``default_places()`` plus two bare-street test places and a neighbourhood."""
    return {
        **default_places(),
        "sparrow way": SPARROW_WAY,
        "sparrow wy": SPARROW_WAY,
        "copper way": COPPER_WAY,
        "copper wy": COPPER_WAY,
        "lakeview": LAKEVIEW_NBHD,
    }


SAMPLE_CONTACTS: Final = (
    DirectoryContact(
        tenant_id="brk_001",
        contact_id="c_10042",
        first_name="Dana",
        last_name="Whitlock",
        email="dana.whitlock@example.com",
        phone="+15125550142",
        geohash6=LAKEVIEW_DRIVE.geohash6,
    ),
    DirectoryContact(
        tenant_id="brk_001",
        contact_id="c_10043",
        first_name="Maria",
        last_name="Lopez",
        email="maria.lopez@example.com",
        phone="+15125550199",
        geohash6=MILL_ROAD.geohash6,
    ),
    DirectoryContact(
        tenant_id="brk_002",
        contact_id="c_20001",
        first_name="Ravi",
        last_name="Okafor",
        email="ravi.okafor@example.com",
        phone="+15125550177",
        geohash6=LAKEVIEW_DRIVE.geohash6,
    ),
)


def _entry(match: GeoMatch, aliases: Sequence[str]) -> dict[str, Any]:
    return {
        "place_id": match.place_id,
        "kind": match.kind,
        "name": match.name,
        "aliases": list(aliases),
        "lat": match.lat,
        "lng": match.lng,
        "zip": match.zip,
        "city": match.city,
        "neighbourhood": match.neighbourhood,
        "precision": match.precision,
    }


def sample_gazetteer() -> Gazetteer:
    """A tiny gazetteer for ``HeuristicChatModel`` outside pytest fixtures."""
    return Gazetteer.from_entries(
        [
            _entry(LAKEVIEW_DRIVE, ["lakeview drive", "lakeview dr"]),
            _entry(MILL_ROAD, ["mill road", "mill rd"]),
            _entry(ZIP_40712, ["40712"]),
            _entry(HARROW_BAY, ["harrow bay"]),
        ]
    )


class StaticGeocoder:
    """Implements ``Geocoder`` with an exact normalised-text table (one retry without a house
    number, like the gazetteer adapter). Records every call.

    ``calls`` holds ``geocode`` inputs only; ``find_places`` inputs go to ``place_calls`` and,
    when an ``events`` list is given, as ``("find_places", text)`` to it. ``find_places`` scans
    with a ``Gazetteer`` built from the same table, so it equals the adapter's scan."""

    def __init__(
        self,
        table: Mapping[str, GeoMatch] | None = None,
        *,
        events: list[tuple[str, str]] | None = None,
    ) -> None:
        source = default_places() if table is None else table
        self._table = {normalize_place(k): v for k, v in source.items()}
        self._gazetteer = Gazetteer(list(dict.fromkeys(self._table.values())), self._table)
        self.calls: list[str] = []
        self.place_calls: list[str] = []
        self.events = events

    async def geocode(self, text: str) -> GeoMatch | None:
        self.calls.append(text)
        key = normalize_place(text)
        hit = self._table.get(key)
        if hit is None:
            head, _, rest = key.partition(" ")
            if head.isdigit() and rest:
                hit = self._table.get(rest)
        return hit

    async def find_places(self, text: str) -> list[GeoMatch]:
        self.place_calls.append(text)
        if self.events is not None:
            self.events.append(("find_places", text))
        return [m for _, _, m in self._gazetteer.scan(text)]


# ---------------------------------------------------------------- model spies


class RecordingEmbedder:
    """Implements ``Embedder``: wraps ``HashingEmbedder``, records batches, injects failures."""

    def __init__(
        self,
        inner: HashingEmbedder | None = None,
        *,
        model_id: str | None = None,
        fail_when_text_contains: str | None = None,
        wrong_length_for: str | None = None,
    ) -> None:
        self._inner = inner or HashingEmbedder(512)
        self.dims = self._inner.dims
        self.model_id = model_id or self._inner.model_id
        self.fail_when_text_contains = fail_when_text_contains
        self.wrong_length_for = wrong_length_for
        self.batches: list[list[str]] = []
        self.queries: list[str] = []

    @property
    def inputs(self) -> list[str]:
        return [t for batch in self.batches for t in batch]

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        batch = list(texts)
        self.batches.append(batch)
        if self.fail_when_text_contains is not None and any(
            self.fail_when_text_contains in t for t in batch
        ):
            raise ModelError("embedding batch failed")
        vectors = await self._inner.embed_documents(batch)
        if self.wrong_length_for is not None:
            vectors = [
                v[:-1] if self.wrong_length_for in t else v
                for t, v in zip(batch, vectors, strict=True)
            ]
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        self.queries.append(text)
        return await self._inner.embed_query(text)


class RecordingChat:
    """Implements ``ChatModel``: wraps ``HeuristicChatModel`` and logs extraction calls."""

    def __init__(self, inner: HeuristicChatModel, events: list[tuple[str, str]] | None = None):
        self._inner = inner
        self.model_id = inner.model_id
        self.events: list[tuple[str, str]] = events if events is not None else []
        self.extract_inputs: list[tuple[str, str]] = []

    async def parse_query(self, query: str, *, today: date) -> object:
        return await self._inner.parse_query(query, today=today)

    async def extract_signals(self, text: str, *, source: str) -> object:
        self.events.append(("extract", text))
        self.extract_inputs.append((source, text))
        return await self._inner.extract_signals(text, source=source)

    async def explain(self, query: str, passages: Sequence[EvidencePassage]) -> object:
        return await self._inner.explain(query, passages)


class SourceReaderSpy:
    """Wraps a source reader and records ``(source, window)`` per call."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[tuple[str, SourceWindow]] = []

    def __call__(self, source: str, window: SourceWindow) -> list[dict[str, Any]]:
        self.calls.append((source, window))
        rows: list[dict[str, Any]] = self._inner(source, window)
        return rows


class MemoryReader:
    """A source reader over in-memory rows (no window filtering; the extract tests cover it)."""

    def __init__(self, rows: Mapping[str, Sequence[Mapping[str, Any]]] | None = None) -> None:
        self.rows: dict[str, list[dict[str, Any]]] = {
            s: [dict(r) for r in rs] for s, rs in (rows or {}).items()
        }

    def __call__(self, source: str, window: SourceWindow) -> list[dict[str, Any]]:
        return [copy.deepcopy(r) for r in self.rows.get(source, [])]


# ---------------------------------------------------------------- row builders

DEFAULT_UPDATED_AT: Final = datetime(2026, 4, 18, 16, 2, 11, tzinfo=UTC)
DEFAULT_EVENT_DATE: Final = date(2026, 4, 18)
CANARY: Final = "SYNTH-CANARY-0001"


def _row(base: dict[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    unknown = set(over) - set(base)
    if unknown:
        raise KeyError(f"unknown columns: {sorted(unknown)}")
    return {**base, **over}


def showing_note(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "note_id": 84213,
        "tenant_id": "brk_001",
        "agent_id": "agt_101",
        "listing_id": None,
        "contact_id": None,
        "note": "Met the couple at the open house; they want a quiet street.",
        "event_date": DEFAULT_EVENT_DATE,
        "updated_at": DEFAULT_UPDATED_AT,
        "internal_memo": CANARY,
    }
    return _row(base, over)


def call_summary(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "call_id": 5501,
        "tenant_id": "brk_001",
        "agent_id": "agt_101",
        "phone": "(512) 555-0142",
        "summary": "Called about the listing; wants a viewing next week.",
        "event_date": DEFAULT_EVENT_DATE,
        "updated_at": DEFAULT_UPDATED_AT,
        "internal_memo": CANARY,
    }
    return _row(base, over)


def email(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "email_id": 7001,
        "tenant_id": "brk_001",
        "agent_id": "agt_101",
        "from": '"Dana Whitlock" <Dana.Whitlock@Example.com>',
        "to": "agent101@brokerage.example, team@brokerage.example",
        "subject": "Viewing request",
        "body_snippet": "Could we see the townhouse on Saturday?",
        "event_date": DEFAULT_EVENT_DATE,
        "updated_at": DEFAULT_UPDATED_AT,
        "internal_memo": CANARY,
    }
    return _row(base, over)


def signin(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "signin_id": "S-0001",
        "tenant_id": "brk_001",
        "agent_id": "agt_101",
        "listing_id": "L-0412",
        "name": "Maria Lopez",
        "email": "maria.lopez@example.com",
        "phone": "512.555.0199",
        "comment": "Loved the garden.",
        "address_free": "22 Mill Road",
        "signin_date": "2026-04-18",
        "updated_at": DEFAULT_UPDATED_AT,
        "internal_memo": CANARY,
    }
    return _row(base, over)


def listing(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "listing_id": "L-0412",
        "tenant_id": "brk_001",
        "agent_id": "agt_101",
        "seller_contact_id": "c_10042",
        "street_address": "14 Lakeview Drive",
        "zip": "40712",
        "city": "Harrow Bay",
        "property_type": "townhouse",
        "beds": 3,
        "baths": 2,
        "price": 450000,
        "features": ["garage", "garden"],
        "description": "Bright end-of-terrace townhouse close to the lake.",
        "event_date": DEFAULT_EVENT_DATE,
        "updated_at": DEFAULT_UPDATED_AT,
        "internal_memo": CANARY,
    }
    return _row(base, over)


def crm_event(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "event_id": 55102,
        "tenant_id": "brk_001",
        "agent_id": "agt_101",
        "contact_id": "c_10042",
        "event_type": "note_added",
        "payload": (
            '{"note": "Asked about the garage.", "channel": "phone", "listing_id": "L-0412",'
            ' "address": "22 Mill Road", "preferences": {"beds_min": 3}, "stage": "touring",'
            ' "internal": {"memo": "' + CANARY + '", "score": 0.82}}'
        ),
        "event_date": DEFAULT_EVENT_DATE,
        "updated_at": DEFAULT_UPDATED_AT,
        "internal_memo": CANARY,
    }
    return _row(base, over)


ROW_BUILDERS: Final = {
    "showing_notes": showing_note,
    "call_summaries": call_summary,
    "email_log": email,
    "open_house_signins": signin,
    "listing_descriptions": listing,
    "crm_activity": crm_event,
}

_TS: Final = pa.timestamp("us", tz="UTC")
_S: Final = pa.string()
SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    "showing_notes": pa.schema(
        [
            ("note_id", pa.int64()),
            ("tenant_id", _S),
            ("agent_id", _S),
            ("listing_id", _S),
            ("contact_id", _S),
            ("note", _S),
            ("event_date", pa.date32()),
            ("updated_at", _TS),
            ("internal_memo", _S),
        ]
    ),
    "call_summaries": pa.schema(
        [
            ("call_id", pa.int64()),
            ("tenant_id", _S),
            ("agent_id", _S),
            ("phone", _S),
            ("summary", _S),
            ("event_date", pa.date32()),
            ("updated_at", _TS),
            ("internal_memo", _S),
        ]
    ),
    "email_log": pa.schema(
        [
            ("email_id", pa.int64()),
            ("tenant_id", _S),
            ("agent_id", _S),
            ("from", _S),
            ("to", _S),
            ("subject", _S),
            ("body_snippet", _S),
            ("event_date", pa.date32()),
            ("updated_at", _TS),
            ("internal_memo", _S),
        ]
    ),
    "open_house_signins": pa.schema(
        [
            ("signin_id", _S),
            ("tenant_id", _S),
            ("agent_id", _S),
            ("listing_id", _S),
            ("name", _S),
            ("email", _S),
            ("phone", _S),
            ("comment", _S),
            ("address_free", _S),
            ("signin_date", _S),
            ("updated_at", _TS),
            ("internal_memo", _S),
        ]
    ),
    "listing_descriptions": pa.schema(
        [
            ("listing_id", _S),
            ("tenant_id", _S),
            ("agent_id", _S),
            ("seller_contact_id", _S),
            ("street_address", _S),
            ("zip", _S),
            ("city", _S),
            ("property_type", _S),
            ("beds", pa.int32()),
            ("baths", pa.int32()),
            ("price", pa.int64()),
            ("features", pa.list_(_S)),
            ("description", _S),
            ("event_date", pa.date32()),
            ("updated_at", _TS),
            ("internal_memo", _S),
        ]
    ),
    "crm_activity": pa.schema(
        [
            ("event_id", pa.int64()),
            ("tenant_id", _S),
            ("agent_id", _S),
            ("contact_id", _S),
            ("event_type", _S),
            ("payload", _S),
            ("event_date", pa.date32()),
            ("updated_at", _TS),
            ("internal_memo", _S),
        ]
    ),
}


def write_source(
    data_dir: Path,
    source: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    drop_columns: Sequence[str] = (),
) -> Path:
    """Write ``data_dir/warehouse/<source>.parquet`` with SPEC-01 physical types."""
    schema = SCHEMAS[source]
    for name in drop_columns:
        schema = schema.remove(schema.get_field_index(name))
    columns = {f.name: [r.get(f.name) for r in rows] for f in schema}
    table = pa.table(columns, schema=schema)
    path = data_dir / "warehouse" / f"{source}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path)
    return path


def write_all_sources(
    data_dir: Path, rows: Mapping[str, Sequence[Mapping[str, Any]]] | None = None
) -> None:
    """Write every source file; a source absent from ``rows`` gets an empty table."""
    for source in SCHEMAS:
        write_source(data_dir, source, (rows or {}).get(source, []))


# ---------------------------------------------------------------- port conformance (mypy)

_store: IngestStore = InMemoryIngestStore()
_directory: ContactDirectory = InMemoryContactDirectory()
_geocoder: Geocoder = StaticGeocoder()
_embedder: Embedder = RecordingEmbedder()


def _chat_conformance(inner: HeuristicChatModel) -> ChatModel:
    return RecordingChat(inner)
