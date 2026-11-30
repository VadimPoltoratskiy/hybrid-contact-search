"""Shared domain types and domain-neutral exceptions (stdlib + pydantic only, ARCH-01).

Every model is frozen and rejects extra fields. Sequence fields are tuples and accept any
sequence on input. Datetimes must be timezone-aware.

``SecurityScope`` is only defined here. It is constructed only in ``domain/security.py``
(SEC-P2).
"""

from datetime import UTC, date, time, timedelta
from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from contact_search.domain import geohash
from contact_search.domain.contracts import (
    DeadLetterReason,
    DeadLetterStage,
    EventType,
    Intent,
    LinkMethod,
    PlaceKind,
    Precision,
    PropertyType,
    QueryClass,
    RelaxationStep,
    Role,
    SourceName,
)


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# ---------------------------------------------------------------- access


class AuthContext(_Frozen):
    user_id: str
    tenant_id: str
    visible_agent_ids: tuple[str, ...]
    role: Role


class SecurityScope(_Frozen):
    tenant_id: str
    visible_agent_ids: tuple[str, ...]


# ---------------------------------------------------------------- geo


class DateRange(_Frozen):
    start: date
    end: date

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.start > self.end:
            raise ValueError("start must be on or before end")
        return self


class GeoMatch(_Frozen):
    place_id: str
    kind: PlaceKind
    name: str
    precision: Precision
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
    zip: str | None
    city: str | None
    neighbourhood: str | None
    geohash6: str
    geohash5: str

    @model_validator(mode="after")
    def _geohashes_from_point(self) -> Self:
        if self.geohash6 != geohash.encode(self.lat, self.lng, 6):
            raise ValueError("geohash6 must be computed from lat and lng")
        if self.geohash5 != self.geohash6[:5]:
            raise ValueError("geohash5 must be the first 5 characters of geohash6")
        return self


# ---------------------------------------------------------------- ingestion


class DocAttrs(_Frozen):
    agent_id: str
    listing_id: str | None = None
    event_type: str | None = None


class ContactKeys(_Frozen):
    contact_id: str | None = None
    emails: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()


class StructuredFields(_Frozen):
    person_names: tuple[str, ...] = ()
    addresses: tuple[str, ...] = ()
    zip: str | None = None
    city: str | None = None
    property_type: str | None = None
    beds: int | None = None
    baths: int | None = None
    price: int | None = None
    features: tuple[str, ...] = ()


class CanonicalDocument(_Frozen):
    doc_id: str
    tenant_id: str
    source: SourceName
    text: str
    attrs: DocAttrs
    contact_keys: ContactKeys
    structured: StructuredFields = StructuredFields()
    event_date: date
    updated_at: AwareDatetime


class ContactLink(_Frozen):
    contact_id: str
    confidence: float = Field(ge=0.0, le=1.0)
    method: LinkMethod


class ChunkDocument(_Frozen):
    chunk_id: str
    doc_id: str
    ordinal: int = Field(ge=0)
    tenant_id: str
    agent_ids: tuple[str, ...] = Field(min_length=1)
    links: tuple[ContactLink, ...] = ()
    contact_ids: tuple[str, ...] = ()
    source: SourceName
    event_date: AwareDatetime
    text: str
    zip: str | None = None
    city: str | None = None
    neighbourhood: str | None = None
    geohash5: str | None = None
    geohash6: str | None = None
    property_type: PropertyType | None = None
    beds: int | None = None
    features: tuple[str, ...] = ()
    intent: Intent | None = None
    embedding: tuple[float, ...]
    embedding_model: str

    @model_validator(mode="after")
    def _event_date_utc_midnight(self) -> Self:
        as_utc = self.event_date.astimezone(UTC)
        if self.event_date.utcoffset() != timedelta(0) or as_utc.time() != time(0):
            raise ValueError("event_date must be a UTC midnight datetime")
        return self


class ContactRef(_Frozen):
    contact_id: str
    first_name: str
    last_name: str


class DocState(_Frozen):
    doc_id: str
    tenant_id: str
    content_hash: str
    last_run_id: str


class SourceWindow(_Frozen):
    model_config = ConfigDict(
        frozen=True, extra="forbid", populate_by_name=True, serialize_by_alias=True
    )

    from_: AwareDatetime | None = Field(alias="from")
    to: AwareDatetime


class RunRecord(_Frozen):
    run_id: str
    retry_of: str | None
    run_upper_bound: AwareDatetime
    windows: dict[str, SourceWindow]


class DeadLetterRecord(_Frozen):
    run_id: str
    stage: DeadLetterStage
    doc_id: str | None
    reason: DeadLetterReason
    at: AwareDatetime


class DocumentChunks(_Frozen):
    doc_id: str
    tenant_id: str
    chunks: tuple[ChunkDocument, ...]


class DocWriteResult(_Frozen):
    doc_id: str
    ok: bool
    chunks_written: int
    chunks_deleted: int
    reason: str | None  # a short code, never content


# ---------------------------------------------------------------- query


class ParsedProperty(_Frozen):
    type: PropertyType | None = None
    beds: int | None = None
    features: tuple[str, ...] = ()


class ParsedQuery(_Frozen):
    """Validated parse output. The raw form is the untrusted ``object`` from ``ChatModel``."""

    name_fragment: str | None = None
    location_text: str | None = None
    property: ParsedProperty = ParsedProperty()
    intent: Intent | None = None
    timeframe: DateRange | None = None
    semantic_text: str | None = None


class GeoCircle(_Frozen):
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
    radius_m: int = Field(gt=0)


class LocationFilter(_Frozen):
    field: Literal["geohash6", "geohash5", "zip", "city"]
    values: tuple[str, ...] = Field(min_length=1, max_length=9)


class LexicalQuery(_Frozen):
    name_text: str | None = None
    email: str | None = None
    phone: str | None = None
    near: GeoCircle | None = None
    coarse: LocationFilter | None = None
    limit: int = Field(default=50, ge=1, le=50)

    @model_validator(mode="after")
    def _coarse_is_zip_or_city(self) -> Self:
        if self.coarse is not None and self.coarse.field not in ("zip", "city"):
            raise ValueError("coarse.field must be zip or city")
        return self


class VectorQuery(_Frozen):
    vector: tuple[float, ...]
    location: LocationFilter | None = None
    features: tuple[str, ...] = ()
    timeframe: DateRange | None = None
    num_candidates: int = 200
    limit: int = Field(default=50, ge=1)

    @model_validator(mode="after")
    def _candidate_bounds(self) -> Self:
        if not self.limit <= self.num_candidates <= 10000:
            raise ValueError("require limit <= num_candidates <= 10000")
        return self


class LexicalHit(_Frozen):
    contact_id: str
    first_name: str
    last_name: str
    score: float


class ChunkView(_Frozen):
    chunk_id: str
    doc_id: str
    source: SourceName
    event_date: date
    text: str
    links: tuple[ContactLink, ...] = ()


class VectorHit(ChunkView):
    score: float


class PlaceChunk(ChunkView):
    """A chunk returned by the degraded place lookup (S04-AC-71, ADR-015): the ``ChunkView``
    fields plus the fields the S04-AC-73 match count reads."""

    property_type: PropertyType | None = None
    features: tuple[str, ...] = ()
    intent: Intent | None = None


class EvidencePassage(_Frozen):
    chunk_id: str
    text: str
    source: SourceName
    event_date: date


class SearchResult(_Frozen):
    contact_id: str
    name: str
    score: float
    lexical_rank: int | None = None
    semantic_rank: int | None = None
    evidence: tuple[EvidencePassage, ...] = ()


class SearchResponse(_Frozen):
    search_id: str
    query_class: QueryClass
    degraded: bool
    relaxations: tuple[RelaxationStep, ...]
    results: tuple[SearchResult, ...]
    possible_new_leads: tuple[EvidencePassage, ...]


class Explanation(_Frozen):
    text: str
    citations: tuple[str, ...]


class SearchRecordResult(_Frozen):
    contact_id: str
    evidence_chunk_ids: tuple[str, ...]


class SearchEvent(_Frozen):
    type: EventType
    contact_id: str
    at: AwareDatetime


class SearchRecord(_Frozen):
    search_id: str
    user_id: str
    tenant_id: str
    created_at: AwareDatetime
    query_class: QueryClass
    degraded: bool
    relaxations: tuple[RelaxationStep, ...]
    query_text: str | None
    results: tuple[SearchRecordResult, ...]
    possible_new_lead_chunk_ids: tuple[str, ...]
    events: tuple[SearchEvent, ...] = ()


# ---------------------------------------------------------------- exceptions


class ModelError(Exception):
    """A chat or embedding model call failed (domain-neutral)."""


class StoreError(Exception):
    """A store operation failed (domain-neutral)."""


class StoreUnavailable(StoreError):
    """The store cannot be reached."""


class GeocoderError(Exception):
    """The geocoder failed (not the same as "no match", which is ``None``)."""
