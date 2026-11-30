"""The seven async ports. They speak domain types only (ARCH-02).

Error contract: store adapters raise ``StoreError`` / ``StoreUnavailable``, model adapters raise
``ModelError``, the geocoder raises ``GeocoderError``. Timeouts are applied by the caller.

``Geocoder.find_places`` returns gazetteer entries only, never spans of the scanned text, so
warehouse text does not cross the port (S02-AC-37, ADR-004 amendment 2026-11-29).
"""

from collections.abc import AsyncIterator, Sequence
from datetime import date, datetime
from typing import Protocol

from contact_search.domain.models import (
    ChunkDocument,
    ChunkView,
    ContactRef,
    DeadLetterRecord,
    DocState,
    DocumentChunks,
    DocWriteResult,
    EvidencePassage,
    GeoMatch,
    LexicalHit,
    LexicalQuery,
    LocationFilter,
    PlaceChunk,
    RunRecord,
    SearchEvent,
    SearchRecord,
    SecurityScope,
    VectorHit,
    VectorQuery,
)


class ChatModel(Protocol):
    """Returns raw, untrusted output; it enters only through ``validate_*`` (SEC-P3)."""

    model_id: str

    async def parse_query(self, query: str, *, today: date) -> object: ...

    async def extract_signals(self, text: str, *, source: str) -> object: ...

    async def explain(self, query: str, passages: Sequence[EvidencePassage]) -> object: ...


class Embedder(Protocol):
    model_id: str  # "<model>@<dims>", stored on every chunk as embedding_model
    dims: int

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


class Geocoder(Protocol):
    async def geocode(self, text: str) -> GeoMatch | None: ...

    async def find_places(self, text: str) -> list[GeoMatch]:
        """Gazetteer place mentions (streets, neighbourhoods, cities, zips) in the first 4000
        characters of ``text``, longest non-overlapping match, left to right, in text order.
        Each item is the matched entry, never text-derived values. Raises ``GeocoderError``."""
        ...


class IngestStore(Protocol):
    async def vector_index_dimensions(self) -> int | None: ...

    async def find_foreign_embedding_model(self, expected: str) -> str | None: ...

    async def latest_run_id(self) -> str | None: ...

    async def record_run(self, run: RunRecord) -> None: ...

    async def get_run(self, run_id: str) -> RunRecord | None: ...

    async def get_watermarks(self) -> dict[str, datetime]: ...

    async def set_watermark(self, source: str, value: datetime, run_id: str) -> None: ...

    async def get_doc_states(self, doc_ids: Sequence[str]) -> dict[str, DocState]: ...

    async def commit_doc_states(self, states: Sequence[DocState]) -> None: ...

    async def write_document_chunks(
        self, docs: Sequence[DocumentChunks]
    ) -> list[DocWriteResult]: ...

    async def append_dead_letters(self, records: Sequence[DeadLetterRecord]) -> None: ...

    async def count_dead_letters(self, run_id: str) -> int: ...

    def iter_chunks(self) -> AsyncIterator[ChunkDocument]: ...


class ContactDirectory(Protocol):
    """Read-only; every call is scoped to one tenant."""

    async def find_by_contact_ids(
        self, tenant_id: str, contact_ids: Sequence[str]
    ) -> list[ContactRef]: ...

    async def find_by_emails(self, tenant_id: str, emails: Sequence[str]) -> list[ContactRef]: ...

    async def find_by_phones(self, tenant_id: str, phones: Sequence[str]) -> list[ContactRef]: ...

    async def find_by_geohash6(self, tenant_id: str, geohash6: str) -> list[ContactRef]: ...


class SearchStore(Protocol):
    """Every method takes a required ``scope`` first, with no default (SEC-P2, S04-AC-78)."""

    async def lexical_search(
        self, scope: SecurityScope, query: LexicalQuery
    ) -> list[LexicalHit]: ...

    async def vector_search(self, scope: SecurityScope, query: VectorQuery) -> list[VectorHit]: ...

    async def hydrate_contacts(
        self, scope: SecurityScope, contact_ids: Sequence[str]
    ) -> list[ContactRef]: ...

    async def fetch_chunks(
        self, scope: SecurityScope, chunk_ids: Sequence[str]
    ) -> list[ChunkView]: ...

    async def chunks_at_place(
        self, scope: SecurityScope, place: LocationFilter
    ) -> list[PlaceChunk]:
        """Every ``contact_chunks`` chunk in ``scope`` (tenant equality and agent membership
        applied inside the query) whose ``place.field`` value is one of ``place.values``.
        No search stage, no limit, any order (S04-AC-71, ADR-015). Raises ``StoreError``."""
        ...


class SearchLog(Protocol):
    async def write_search(self, record: SearchRecord) -> None: ...

    async def get_search(self, search_id: str) -> SearchRecord | None: ...

    async def append_event(self, search_id: str, event: SearchEvent) -> None: ...
