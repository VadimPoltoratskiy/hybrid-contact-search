"""P02a-T6: source contracts and the windowed extract (A1, A2)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from contact_search.domain.models import SourceWindow
from contact_search.ingestion.extract import (
    CONTRACT,
    KEY_COLUMN,
    SOURCES,
    SourceUnavailable,
    read_window,
)
from tests.fakes.ingest import ROW_BUILDERS, write_source

UPPER = datetime(2026, 6, 1, 23, 59, 59, tzinfo=UTC)
WATERMARK = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)


def test_contracts_cover_every_source_in_order() -> None:
    assert tuple(CONTRACT) == SOURCES
    for source in SOURCES:
        assert KEY_COLUMN[source] in CONTRACT[source]
        assert {"tenant_id", "agent_id", "updated_at"} <= set(CONTRACT[source])
        assert "internal_memo" not in CONTRACT[source]


@pytest.mark.parametrize("source", SOURCES)
def test_s02_ac1_extract_reads_contracted_columns_only(tmp_path: Path, source: str) -> None:
    memo = "SYNTH-CANARY-memo-x"
    write_source(tmp_path, source, [ROW_BUILDERS[source](internal_memo=memo)])
    rows = read_window(tmp_path, source, SourceWindow(from_=None, to=UPPER))
    assert len(rows) == 1
    assert set(rows[0]) == set(CONTRACT[source])
    assert "internal_memo" not in rows[0]
    assert memo not in repr(rows)


def test_s02_ac2_window_bounds(tmp_path: Path) -> None:
    rows = [
        ROW_BUILDERS["showing_notes"](note_id=1, updated_at=WATERMARK),
        ROW_BUILDERS["showing_notes"](note_id=2, updated_at=WATERMARK + timedelta(microseconds=1)),
        ROW_BUILDERS["showing_notes"](note_id=3, updated_at=UPPER),
        ROW_BUILDERS["showing_notes"](note_id=4, updated_at=UPPER + timedelta(seconds=1)),
        ROW_BUILDERS["showing_notes"](note_id=5, updated_at=None),
        ROW_BUILDERS["showing_notes"](note_id=6, updated_at=WATERMARK - timedelta(days=3)),
    ]
    write_source(tmp_path, "showing_notes", rows)
    window = SourceWindow(from_=WATERMARK, to=UPPER)
    got = read_window(tmp_path, "showing_notes", window)
    assert [r["note_id"] for r in got] == [2, 3]
    assert all(r["updated_at"].tzinfo is not None for r in got)

    unbounded = read_window(tmp_path, "showing_notes", SourceWindow(from_=None, to=UPPER))
    assert [r["note_id"] for r in unbounded] == [1, 2, 3, 6]


def test_s02_ac2_rows_returned_in_file_order(tmp_path: Path) -> None:
    rows = [ROW_BUILDERS["call_summaries"](call_id=i) for i in (9, 3, 7)]
    write_source(tmp_path, "call_summaries", rows)
    got = read_window(tmp_path, "call_summaries", SourceWindow(from_=None, to=UPPER))
    assert [r["call_id"] for r in got] == [9, 3, 7]


def test_s02_ac5_missing_file_or_column(tmp_path: Path) -> None:
    window = SourceWindow(from_=None, to=UPPER)
    with pytest.raises(SourceUnavailable) as missing:
        read_window(tmp_path, "email_log", window)
    assert missing.value.reason == "source_unreadable"
    assert missing.value.source == "email_log"

    write_source(tmp_path, "email_log", [ROW_BUILDERS["email_log"]()], drop_columns=["subject"])
    with pytest.raises(SourceUnavailable) as dropped:
        read_window(tmp_path, "email_log", window)
    assert dropped.value.reason == "missing_column"
    assert str(tmp_path) not in str(dropped.value)


def test_s02_ac5_corrupt_file_is_unreadable(tmp_path: Path) -> None:
    path = tmp_path / "warehouse" / "crm_activity.parquet"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a parquet file")
    with pytest.raises(SourceUnavailable) as bad:
        read_window(tmp_path, "crm_activity", SourceWindow(from_=None, to=UPPER))
    assert bad.value.reason == "source_unreadable"
