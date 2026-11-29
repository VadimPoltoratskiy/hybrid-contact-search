"""P02a-T10: run lifecycle, guards, arguments and the report (Contracts 9-10)."""

import functools
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from contact_search.domain.models import (
    ChunkDocument,
    SourceWindow,
    StoreError,
    StoreUnavailable,
)
from contact_search.ingestion.extract import SOURCES, read_window
from contact_search.ingestion.pipeline import (
    IngestArgs,
    IngestConfig,
    UsageError,
    next_run_id,
    parse_args,
)
from tests.fakes.ingest import (
    InMemoryIngestStore,
    RecordingEmbedder,
    SourceReaderSpy,
    call_summary,
    crm_event,
    showing_note,
    write_all_sources,
    write_source,
)
from tests.unit.ingestion.conftest import FIXED_NOW, RunFn

UPPER = datetime(2026, 6, 1, 23, 59, 59, tzinfo=UTC)

HEADER_RE = re.compile(
    r"^ingest run=run-\d{6} retry_of=(none|run-\d{6})"
    r" upper_bound=\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"
    r" db=\S+ embedding_model=\S+@\d+$"
)
COUNTS = (
    r"read=(\d+) upserted=(\d+) skipped=(\d+) dlq=(\d+) chunks_written=\d+ chunks_deleted=\d+"
    r" llm_calls=\d+"
)
SOURCE_RE = re.compile(r"^source=([a-z_]+) " + COUNTS + "$")
TOTAL_RE = re.compile(r"^total " + COUNTS + "$")
DIGEST_RE = re.compile(r"^digest=sha256:[0-9a-f]{64}$")


def _file_reader(data_dir: Path) -> SourceReaderSpy:
    return SourceReaderSpy(functools.partial(read_window, data_dir))


def _stored_chunk(model: str) -> ChunkDocument:
    return ChunkDocument(
        chunk_id="showing_notes:1:0",
        doc_id="showing_notes:1",
        ordinal=0,
        tenant_id="brk_001",
        agent_ids=("agt_101",),
        source="showing_notes",
        event_date=datetime(2026, 4, 18, tzinfo=UTC),
        text="stored",
        embedding=tuple([0.0] * 511 + [1.0]),
        embedding_model=model,
    )


def _assert_nothing_written(store: InMemoryIngestStore, reader: SourceReaderSpy) -> None:
    assert reader.calls == []
    assert store.write_calls() == []
    assert store.runs == {}
    assert store.watermarks == {}


# ---------------------------------------------------------------- arguments


def test_parse_args_accepts_all_and_retry_window() -> None:
    assert parse_args(["--all"]) == IngestArgs(all=True, retry_window=None)
    assert parse_args(["--all", "--retry-window", "run-000001"]) == IngestArgs(
        all=True, retry_window="run-000001"
    )


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--retry-window", "run-000001"],
        ["--all", "--retry-window", '{"$ne":null}'],
        ["--all", "--retry-window", "run-12"],
        ["--all", "--retry-window"],
        ["--all", "--help"],
        ["--all", "extra"],
    ],
)
def test_s02_ac33_parse_args_raises_usage_error_not_system_exit(argv: list[str]) -> None:
    with pytest.raises(UsageError):
        parse_args(argv)


def test_next_run_id_sequence() -> None:
    assert next_run_id(None) == "run-000001"
    assert next_run_id("run-000041") == "run-000042"


# ---------------------------------------------------------------- S02-AC-2, -3, -4


async def test_s02_ac2_run_record_before_reads_and_window_start(
    run: RunFn, store: InMemoryIngestStore, tmp_path: Path
) -> None:
    watermark = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    store.watermarks["showing_notes"] = (watermark, "run-000000")
    write_all_sources(
        tmp_path,
        {
            "showing_notes": [
                showing_note(note_id=1, updated_at=watermark),
                showing_note(note_id=2, updated_at=UPPER),
                showing_note(note_id=3, updated_at=UPPER + timedelta(seconds=1)),
            ]
        },
    )
    seen_record: list[bool] = []
    inner = functools.partial(read_window, tmp_path)

    def reader(source: str, window: SourceWindow) -> list[dict[str, Any]]:
        seen_record.append("record_run" in store.call_names())
        return inner(source, window)

    spy = SourceReaderSpy(reader)
    out = await run(reader=spy)
    assert out.exit_code == 0
    assert seen_record == [True] * len(SOURCES)
    record = store.runs["run-000001"]
    assert record.run_upper_bound == UPPER
    assert record.retry_of is None
    assert record.windows["showing_notes"] == SourceWindow(from_=watermark, to=UPPER)
    assert record.windows["email_log"] == SourceWindow(from_=None, to=UPPER)
    assert spy.calls[0] == ("showing_notes", SourceWindow(from_=watermark, to=UPPER))
    assert [s for s, _ in spy.calls] == list(SOURCES)
    assert "source=showing_notes read=1 upserted=1" in out.stdout[1]
    assert "upper_bound=2026-06-01T23:59:59Z" in out.stdout[0]


async def test_s02_ac2_without_today_uses_clock(
    run: RunFn, store: InMemoryIngestStore, tmp_path: Path
) -> None:
    write_all_sources(tmp_path)
    cfg = IngestConfig(today=None, embed_dims=512, db_name="hcs_test_unit")
    await run(reader=_file_reader(tmp_path), cfg=cfg)
    assert store.runs["run-000001"].run_upper_bound == FIXED_NOW


async def test_s02_ac3_retry_reads_stored_windows_and_never_lowers_watermark(
    run: RunFn, store: InMemoryIngestStore, tmp_path: Path, config: IngestConfig
) -> None:
    write_all_sources(tmp_path, {"call_summaries": [call_summary()]})
    await run(reader=_file_reader(tmp_path))
    first_windows = store.runs["run-000001"].windows

    later = IngestConfig(today=date(2026, 6, 10), embed_dims=512, db_name=config.db_name)
    await run(reader=_file_reader(tmp_path), cfg=later)
    later_upper = datetime(2026, 6, 10, 23, 59, 59, tzinfo=UTC)
    assert store.watermarks["call_summaries"][0] == later_upper

    spy = _file_reader(tmp_path)
    out = await run(reader=spy, argv=["--all", "--retry-window", "run-000001"])
    assert out.exit_code == 0
    record = store.runs["run-000003"]
    assert record.retry_of == "run-000001"
    assert record.windows == first_windows
    assert [w for _, w in spy.calls] == [first_windows[s] for s in SOURCES]
    assert "ingest run=run-000003 retry_of=run-000001" in out.stdout[0]
    for source in SOURCES:
        assert store.watermarks[source][0] == later_upper
        assert store.watermarks[source][1] == "run-000003"
    assert "source=call_summaries read=1 upserted=0 skipped=1" in out.stdout[2]


async def test_s02_ac4_reconciled_source_with_dlq_advances(
    run: RunFn, store: InMemoryIngestStore, tmp_path: Path
) -> None:
    write_all_sources(
        tmp_path,
        {
            "crm_activity": [
                crm_event(event_id=1, payload='{"note": "trunc'),
                crm_event(event_id=2),
            ]
        },
    )
    out = await run(reader=_file_reader(tmp_path))
    assert out.exit_code == 0
    assert "source=crm_activity read=2 upserted=1 skipped=0 dlq=1" in out.stdout[6]
    assert store.watermarks["crm_activity"] == (UPPER, "run-000001")


async def test_s02_ac4_empty_window_advances_and_exits_0(
    run: RunFn, store: InMemoryIngestStore, tmp_path: Path
) -> None:
    write_all_sources(tmp_path)
    out = await run(reader=_file_reader(tmp_path))
    assert out.exit_code == 0
    assert out.stderr == []
    for source in SOURCES:
        assert store.watermarks[source] == (UPPER, "run-000001")
    assert all("read=0 upserted=0 skipped=0 dlq=0" in line for line in out.stdout[1:7])


# ---------------------------------------------------------------- S02-AC-5


async def test_s02_ac5_missing_file_or_column_fails_that_source(
    run: RunFn, store: InMemoryIngestStore, tmp_path: Path
) -> None:
    old = datetime(2026, 1, 1, tzinfo=UTC)
    store.watermarks["email_log"] = (old, "run-000000")
    write_all_sources(tmp_path, {"call_summaries": [call_summary()]})
    (tmp_path / "warehouse" / "email_log.parquet").unlink()
    write_source(tmp_path, "crm_activity", [crm_event()], drop_columns=["payload"])
    out = await run(reader=_file_reader(tmp_path))
    assert out.exit_code == 1
    assert "error: source=email_log reason=source_unreadable" in out.stderr
    assert "error: source=crm_activity reason=missing_column" in out.stderr
    assert store.watermarks["email_log"] == (old, "run-000000")
    assert "crm_activity" not in store.watermarks
    for source in ("showing_notes", "call_summaries", "open_house_signins", "listing_descriptions"):
        assert store.watermarks[source] == (UPPER, "run-000001")
    assert "source=call_summaries read=1 upserted=1" in out.stdout[2]
    assert DIGEST_RE.match(out.stdout[-1])
    assert str(tmp_path) not in "\n".join(out.stderr)


async def test_s02_ac5_store_unreachable_exit_1(run: RunFn, tmp_path: Path) -> None:
    store = InMemoryIngestStore(raise_on={"get_watermarks": StoreUnavailable("conn refused")})
    write_all_sources(tmp_path)
    spy = _file_reader(tmp_path)
    out = await run(store=store, reader=spy)
    assert out.exit_code == 1
    assert "get_watermarks" in store.call_names()
    assert "error: reason=store_unavailable" in out.stderr
    assert any("docker compose up -d --wait" in line for line in out.stderr)
    assert spy.calls == []
    assert store.watermarks == {}
    assert "conn refused" not in "\n".join(out.stderr)


async def test_s02_ac5_store_error_exit_1_no_traceback(run: RunFn, tmp_path: Path) -> None:
    store = InMemoryIngestStore(
        raise_on={"record_run": StoreError("mongodb://u:pw@h SYNTH-CANARY-x")}
    )
    write_all_sources(tmp_path)
    spy = _file_reader(tmp_path)
    out = await run(store=store, reader=spy)
    assert out.exit_code == 1
    err = "\n".join(out.stderr)
    assert "reason=store_error" in err
    for forbidden in ("Traceback", "SYNTH-CANARY", "mongodb://", "pw@h"):
        assert forbidden not in err
        assert forbidden not in "\n".join(out.stdout)
    assert "record_run" in store.call_names()
    assert spy.calls == []
    assert "set_watermark" not in store.call_names()


async def test_s02_ac5_store_down_mid_source_keeps_watermarks(run: RunFn, tmp_path: Path) -> None:
    store = InMemoryIngestStore(raise_on={"set_watermark": StoreUnavailable()})
    write_all_sources(tmp_path, {"showing_notes": [showing_note()]})
    out = await run(store=store, reader=_file_reader(tmp_path))
    assert out.exit_code == 1
    assert "error: source=showing_notes reason=store_unavailable" in out.stderr
    assert store.call_names().count("set_watermark") == 1
    assert "source=showing_notes read=1 upserted=1" in out.stdout[1]
    assert not any(line.startswith("digest=") for line in out.stdout)


# ---------------------------------------------------------------- S02-AC-6


async def test_s02_ac6_lines_match_contracts_and_reconcile(run: RunFn, tmp_path: Path) -> None:
    write_all_sources(
        tmp_path,
        {
            "showing_notes": [showing_note(note_id=1), showing_note(note_id=2, agent_id=None)],
            "call_summaries": [call_summary()],
            "crm_activity": [crm_event(), crm_event(event_id=9, payload="{")],
        },
    )
    out = await run(reader=_file_reader(tmp_path))
    assert out.exit_code == 0
    header, *body = out.stdout
    assert HEADER_RE.match(header), header
    assert "retry_of=none" in header
    assert "db=hcs_test_unit embedding_model=hashing-v1@512" in header
    source_lines, total_line, digest_line = body[:-2], body[-2], body[-1]
    assert [SOURCE_RE.match(line).group(1) for line in source_lines] == list(SOURCES)
    sums = [0, 0, 0, 0]
    for line in source_lines:
        read, upserted, skipped, dlq = map(int, SOURCE_RE.match(line).groups()[1:])
        assert read == upserted + skipped + dlq
        sums = [a + b for a, b in zip(sums, (read, upserted, skipped, dlq), strict=True)]
    total = TOTAL_RE.match(total_line)
    assert total is not None
    t_read, t_up, t_skip, t_dlq = map(int, total.groups())
    assert t_read == t_up + t_skip + t_dlq
    assert [t_read, t_up, t_skip, t_dlq] == sums == [5, 3, 0, 2]
    assert DIGEST_RE.match(digest_line)


# ---------------------------------------------------------------- guards: S02-AC-29, -33, -36


@pytest.mark.parametrize(("dims", "shown"), [(1536, "1536"), (None, "missing")])
async def test_s02_ac29_dimension_guard_refuses(
    run: RunFn, tmp_path: Path, dims: int | None, shown: str
) -> None:
    store = InMemoryIngestStore(vector_dims=dims)
    write_all_sources(tmp_path, {"showing_notes": [showing_note()]})
    spy = _file_reader(tmp_path)
    out = await run(store=store, reader=spy)
    assert out.exit_code == 2
    err = "\n".join(out.stderr)
    assert shown in err
    assert "HCS_EMBED_DIMS=512" in err
    assert "HCS_DB=hcs_test_unit" in err
    assert "hcs indexes apply --wait" in err
    assert out.stdout == []
    _assert_nothing_written(store, spy)
    assert store.call_names() == ["vector_index_dimensions"]


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--retry-window", "run-000001"],
        ["--all", "--retry-window", '{"$ne":null}'],
        ["--all", "--retry-window", "run-12"],
    ],
)
async def test_s02_ac33_usage_errors_exit_2_before_any_store_call(
    run: RunFn, store: InMemoryIngestStore, tmp_path: Path, argv: list[str]
) -> None:
    write_all_sources(tmp_path)
    spy = _file_reader(tmp_path)
    out = await run(reader=spy, argv=argv)
    assert out.exit_code == 2
    assert out.stdout == []
    assert any(line.startswith("usage: hcs ingest --all") for line in out.stderr)
    assert "$ne" not in "\n".join(out.stderr)
    assert store.calls == []
    assert spy.calls == []


async def test_s02_ac33_unknown_retry_window_exit_2(
    run: RunFn, store: InMemoryIngestStore, tmp_path: Path
) -> None:
    write_all_sources(tmp_path)
    spy = _file_reader(tmp_path)
    out = await run(reader=spy, argv=["--all", "--retry-window", "run-999999"])
    assert out.exit_code == 2
    assert "get_run" in store.call_names()
    assert "run-999999" in "\n".join(out.stderr)
    _assert_nothing_written(store, spy)


async def test_s02_ac36_embedding_model_guard_refuses(run: RunFn, tmp_path: Path) -> None:
    stored = _stored_chunk("hashing-v1@512")
    store = InMemoryIngestStore(chunks=[stored])
    write_all_sources(tmp_path, {"showing_notes": [showing_note()]})
    spy = _file_reader(tmp_path)
    embedder = RecordingEmbedder(model_id="text-embedding-3-small@512")
    out = await run(store=store, reader=spy, embedder=embedder)
    assert out.exit_code == 2
    err = "\n".join(out.stderr)
    assert "hashing-v1@512" in err
    assert "text-embedding-3-small@512" in err
    assert "HCS_DB=hcs_test_unit" in err
    _assert_nothing_written(store, spy)
    assert store.sorted_chunks() == [stored]
    assert store.doc_states == {}
    assert embedder.batches == []


async def test_s02_ac36_empty_chunk_store_proceeds(run: RunFn, tmp_path: Path) -> None:
    store = InMemoryIngestStore()
    write_all_sources(tmp_path, {"showing_notes": [showing_note()]})
    embedder = RecordingEmbedder(model_id="text-embedding-3-small@512")
    out = await run(store=store, reader=_file_reader(tmp_path), embedder=embedder)
    assert out.exit_code == 0
    assert {c.embedding_model for c in store.sorted_chunks()} == {"text-embedding-3-small@512"}
