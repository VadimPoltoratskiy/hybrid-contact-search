"""Shared fixtures for the hermetic ingestion tests (fakes only, TEST-01)."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

import pytest

from contact_search.adapters.fake_models import HashingEmbedder, HeuristicChatModel
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.ingestion.pipeline import IngestConfig, IngestDeps, RunOutcome, run_ingest
from tests.fakes.ingest import (
    SAMPLE_CONTACTS,
    InMemoryContactDirectory,
    InMemoryIngestStore,
    MemoryReader,
    RecordingChat,
    RecordingEmbedder,
    SourceReaderSpy,
    StaticGeocoder,
)

FIXED_NOW = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
TODAY = date(2026, 6, 1)

CONTACTS = SAMPLE_CONTACTS


@pytest.fixture
def store() -> InMemoryIngestStore:
    return InMemoryIngestStore()


@pytest.fixture
def directory() -> InMemoryContactDirectory:
    return InMemoryContactDirectory(CONTACTS)


@pytest.fixture
def geocoder() -> StaticGeocoder:
    return StaticGeocoder()


@pytest.fixture
def embedder() -> RecordingEmbedder:
    return RecordingEmbedder(HashingEmbedder(512))


@pytest.fixture
def events() -> list[tuple[str, str]]:
    return []


@pytest.fixture
def chat(mini_gazetteer: Gazetteer, events: list[tuple[str, str]]) -> RecordingChat:
    return RecordingChat(HeuristicChatModel(mini_gazetteer), events)


@pytest.fixture
def config() -> IngestConfig:
    return IngestConfig(today=TODAY, embed_dims=512, db_name="hcs_test_unit")


type RunFn = Callable[..., Awaitable[RunOutcome]]


@pytest.fixture
def run(
    store: InMemoryIngestStore,
    directory: InMemoryContactDirectory,
    geocoder: StaticGeocoder,
    chat: RecordingChat,
    embedder: RecordingEmbedder,
    config: IngestConfig,
) -> RunFn:
    """``await run(rows_by_source, argv=..., **dep_overrides)`` with the shared fakes."""

    async def _run(
        rows: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
        *,
        argv: Sequence[str] = ("--all",),
        reader: Any = None,
        cfg: IngestConfig | None = None,
        **overrides: Any,
    ) -> RunOutcome:
        deps = IngestDeps(
            store=overrides.pop("store", store),
            directory=overrides.pop("directory", directory),
            geocoder=overrides.pop("geocoder", geocoder),
            chat=overrides.pop("chat", chat),
            embedder=overrides.pop("embedder", embedder),
            read_source=reader if reader is not None else SourceReaderSpy(MemoryReader(rows)),
            clock=overrides.pop("clock", lambda: FIXED_NOW),
        )
        assert not overrides, f"unknown overrides: {sorted(overrides)}"
        return await run_ingest(list(argv), deps, cfg or config)

    return _run
