"""P01-T6: batch-2 changes (S01-AC-21, 24, 26, 27, 28, 29, 33)."""

from collections import Counter
from datetime import UTC, date, datetime, time, timedelta

from contact_search.synth import warehouse
from contact_search.synth.generate import generate_batch1
from contact_search.synth.model import KEY_COLUMN, SOURCES, Dataset
from tests.unit.synth import support
from tests.unit.synth.conftest import params

TODAY = date(2026, 6, 1)
MIDNIGHT = datetime.combine(TODAY, time(0, 0), tzinfo=UTC)


def _updated(ds: Dataset) -> dict[str, datetime]:
    out = {}
    for row in support.all_rows(ds):
        value = row.columns["updated_at"]
        assert isinstance(value, datetime)
        out[row.doc_id] = value
    return out


def test_s01_ac24_batch2_window(ds_b1: Dataset, ds_b2: Dataset) -> None:
    changed = {c.doc_id for c in ds_b2.batch_changes}
    b2 = _updated(ds_b2)
    b1_max = max(_updated(ds_b1).values())
    for doc_id in changed:
        assert MIDNIGHT - timedelta(days=7) <= b2[doc_id] < MIDNIGHT
    assert min(b2[d] for d in changed) > b1_max
    for doc_id, value in b2.items():
        if doc_id not in changed:
            assert value <= b1_max
    for row in support.all_rows(ds_b2):
        event = support.event_date(row)
        if event is not None:
            assert event <= TODAY
            assert b2[row.doc_id] >= datetime.combine(event, time(0, 0), tzinfo=UTC)


def test_s01_ac26_batch2_is_batch1_plus_changes(ds_b1: Dataset, ds_b2: Dataset) -> None:
    rows1 = ds_b1.row_by_doc_id()
    rows2 = ds_b2.row_by_doc_id()
    changes = {c.doc_id: c for c in ds_b2.batch_changes}
    for doc_id, row in rows2.items():
        if doc_id not in changes:
            assert rows1[doc_id].columns == row.columns, doc_id
        elif changes[doc_id].change in {"new", "corrupt"}:
            assert doc_id not in rows1
            max_b1 = max(warehouse.key_number(row.source, r.key) for r in ds_b1.rows[row.source])
            assert warehouse.key_number(row.source, row.key) > max_b1
        else:
            assert doc_id in rows1
            key = KEY_COLUMN[row.source]
            assert row.columns[key] == rows1[doc_id].columns[key]
            assert row.columns != rows1[doc_id].columns
    assert set(rows1) <= set(rows2)
    counts = Counter((c.tenant_id, c.source, c.change) for c in ds_b2.batch_changes)
    for tenant in ds_b2.tenants:
        t = tenant.tenant_id
        for source in SOURCES:
            assert counts[(t, source, "resaved")] >= 2
            assert counts[(t, source, "noncontracted_only")] >= 1
            assert counts[(t, source, "text_changed")] >= 2
            assert counts[(t, source, "new")] >= 2
        assert counts[(t, "showing_notes", "shrunk")] >= 1
        assert counts[(t, "crm_activity", "corrupt")] >= 1
    for source in SOURCES:
        keys = [r.key for r in ds_b2.rows[source]]
        assert keys == sorted(keys)
    # The batch-1 part of generate(batch=2) equals generate(batch=1).
    b1_part = generate_batch1(params(2))
    assert b1_part.rows == ds_b1.rows
    assert b1_part.planted_cases == ds_b1.planted_cases
    assert b1_part.contacts == ds_b1.contacts


def test_s01_ac27_resaved_and_noncontracted_rows_identical(ds_b1: Dataset, ds_b2: Dataset) -> None:
    rows1 = ds_b1.row_by_doc_id()
    rows2 = ds_b2.row_by_doc_id()
    allowed = {"resaved": {"updated_at"}, "noncontracted_only": {"updated_at", "internal_memo"}}
    for c in ds_b2.batch_changes:
        if c.change not in allowed:
            continue
        before, after = rows1[c.doc_id].columns, rows2[c.doc_id].columns
        assert list(before) == list(after)
        differing = {col for col in before if before[col] != after[col]}
        assert differing == allowed[c.change], (c.doc_id, differing)
    for c in ds_b2.batch_changes:
        if c.change == "text_changed":
            text_before = support.free_text(rows1[c.doc_id])
            assert text_before != support.free_text(rows2[c.doc_id])


def test_s01_ac28_shrunk_note_lengths(ds_b1: Dataset, ds_b2: Dataset) -> None:
    rows1 = ds_b1.row_by_doc_id()
    rows2 = ds_b2.row_by_doc_id()
    shrunk = [c for c in ds_b2.batch_changes if c.change == "shrunk"]
    assert {c.tenant_id for c in shrunk} == {t.tenant_id for t in ds_b2.tenants}
    for c in shrunk:
        assert c.source == "showing_notes"
        assert len(str(rows1[c.doc_id].columns["note"])) > 3200
        assert len(str(rows2[c.doc_id].columns["note"])) < 1600


def test_s01_ac29_cases_stable_across_batches(ds_b1: Dataset, ds_b2: Dataset) -> None:
    assert ds_b1.planted_cases == ds_b2.planted_cases
    assert ds_b1.contacts == ds_b2.contacts
    rows1 = ds_b1.row_by_doc_id()
    rows2 = ds_b2.row_by_doc_id()
    changed = {c.doc_id for c in ds_b2.batch_changes}
    for case in ds_b1.planted_cases:
        for doc_id in case.expected_doc_ids:
            assert doc_id not in changed
            assert rows1[doc_id].columns == rows2[doc_id].columns
    listed = ds_b1.manifest_doc_ids()
    assert not changed & listed


def test_s01_ac33_batch2_rows_share_no_six_word_run(ds_b1: Dataset, ds_b2: Dataset) -> None:
    support.check_six_word_runs(ds_b2, ds_b1)


def test_s01_ac21_batch2_corrupt_rows(ds_b2: Dataset) -> None:
    assert len(ds_b2.corrupt_rows) == 14
    expected = Counter({(1, s): 1 for s in SOURCES})
    expected[(2, "crm_activity")] = 1
    support.check_corrupt_rows(ds_b2, expected)
