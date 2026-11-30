"""P01-T7: invariant checker, rendering, manifest and digest, atomic writer
(S01-AC-3, 25, 26, 30, 31, 32)."""

import hashlib
import json
import os
import socket
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest
import pytest_socket

from contact_search.synth import generate as gen
from contact_search.synth import invariants, render, writer
from contact_search.synth.generate import SynthInvariantError, run
from contact_search.synth.model import (
    KEY_COLUMN,
    SOURCES,
    BatchChange,
    Contact,
    Dataset,
    SourceRow,
)
from contact_search.synth.writer import SynthWriteError
from tests.unit.synth.conftest import TODAY, params
from tests.unit.synth.test_warehouse import EXPECTED_SCHEMAS

CONTRACT_NAMES = frozenset(
    {
        *(f"warehouse/{s}.parquet" for s in SOURCES),
        "contacts.jsonl",
        "gazetteer.json",
        "users.json",
        "manifest.json",
    }
)
MIDNIGHT = datetime.combine(TODAY, time(0, 0), tzinfo=UTC)
B1_END = MIDNIGHT - timedelta(days=30)
B2_START = MIDNIGHT - timedelta(days=7)


def _files(root: Path) -> dict[str, str]:
    """Relative path -> SHA-256 of every file below ``root``."""
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _break_agent_ids(ds: Dataset) -> Dataset:
    first = ds.contacts[0]
    return replace(ds, contacts=(replace(first, agent_ids=()), *ds.contacts[1:]))


# ---------------------------------------------------------------- S01-AC-30


def test_s01_ac30_invariant_violation_exits_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, art_b1: dict[str, bytes]
) -> None:
    data_dir = tmp_path / "data"
    writer.write_atomically(data_dir, art_b1)
    before = _files(data_dir)
    original = gen.generate_batch1
    monkeypatch.setattr(gen, "generate_batch1", lambda p: _break_agent_ids(original(p)))

    with pytest.raises(SynthInvariantError) as err:
        run(params(1), data_dir)

    assert "S01-AC-2" in err.value.codes
    assert "S01-AC-2" in str(err.value)
    assert _files(data_dir) == before


def test_s01_ac30_write_failure_rolls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    art_b1: dict[str, bytes],
    art_b2: dict[str, bytes],
) -> None:
    data_dir = tmp_path / "data"
    writer.write_atomically(data_dir, art_b1)
    before = _files(data_dir)
    real_replace = os.replace
    calls = {"n": 0}

    def flaky(src: Any, dst: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk full")
        real_replace(src, dst)

    monkeypatch.setattr(writer.os, "replace", flaky)

    with pytest.raises(SynthWriteError) as err:
        writer.write_atomically(data_dir, art_b2)

    assert str(data_dir) in str(err.value)
    assert err.value.path.startswith(str(data_dir))
    assert _files(data_dir) == before
    assert not (data_dir / writer.STAGING).exists()


def test_s01_ac30_write_failure_into_empty_dir_leaves_no_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, art_b1: dict[str, bytes]
) -> None:
    data_dir = tmp_path / "data"
    real_replace = os.replace
    calls = {"n": 0}

    def flaky(src: Any, dst: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk full")
        real_replace(src, dst)

    monkeypatch.setattr(writer.os, "replace", flaky)
    with pytest.raises(SynthWriteError):
        writer.write_atomically(data_dir, art_b1)
    assert _files(data_dir) == {}


def test_s01_ac30_data_dir_is_a_file(tmp_path: Path, art_b1: dict[str, bytes]) -> None:
    blocker = tmp_path / "data"
    blocker.write_text("not a directory\n")
    with pytest.raises(SynthWriteError) as err:
        writer.write_atomically(blocker, art_b1)
    assert str(blocker) in str(err.value)
    assert blocker.read_text() == "not a directory\n"


def _row_replace(ds: Dataset, source: str, index: int, **changes: object) -> Dataset:
    rows = list(ds.rows[source])
    rows[index] = SourceRow(source, {**rows[index].columns, **changes})
    return replace(ds, rows={**ds.rows, source: tuple(rows)})


def _case_replace(ds: Dataset, kind: str, **changes: Any) -> Dataset:
    cases = list(ds.planted_cases)
    i = next(i for i, c in enumerate(cases) if c.kind == kind)
    cases[i] = replace(cases[i], **changes)
    return replace(ds, planted_cases=tuple(cases))


def _contact_replace(ds: Dataset, contact_id: str, **changes: Any) -> Dataset:
    contacts: list[Contact] = [
        replace(c, **changes) if c.contact_id == contact_id else c for c in ds.contacts
    ]
    return replace(ds, contacts=tuple(contacts))


def _mut_ac10(ds: Dataset) -> Dataset:
    return _case_replace(ds, "exact_name", query="Zyx Qwv")


def _mut_ac12(ds: Dataset) -> Dataset:
    return _case_replace(ds, "location_only", expected_contact_ids=())


def _mut_ac21(ds: Dataset) -> Dataset:
    return replace(ds, corrupt_rows=ds.corrupt_rows[1:])


def _mut_ac24(ds: Dataset) -> Dataset:
    return _row_replace(ds, "call_summaries", 0, updated_at=MIDNIGHT)


def _mut_ac33(ds: Dataset) -> Dataset:
    note = next(
        str(r.columns["note"])
        for r in ds.rows["showing_notes"]
        if len(str(r.columns["note"]).split()) >= 6
    )
    case = next(c for c in ds.planted_cases if c.kind == "location_only")
    return _case_replace(ds, "location_only", query=case.query + " " + note)


def _mut_ac34(ds: Dataset) -> Dataset:
    case = next(c for c in ds.planted_cases if c.kind == "descriptive")
    target = ds.contact(case.expected_contact_ids[0])
    tenant = ds.tenant(target.tenant_id)
    other = next(a for a in tenant.agent_ids if a not in target.agent_ids)
    return _contact_replace(
        ds, target.contact_id, agent_ids=tuple(sorted((*target.agent_ids, other)))
    )


def _shared_replace(ds: Dataset, **changes: Any) -> Dataset:
    """Replace fields of the first ``shared_place`` case (``_case_replace`` picks by kind)."""
    cases = list(ds.planted_cases)
    i = next(i for i, c in enumerate(cases) if c.variant == "shared_place")
    cases[i] = replace(cases[i], **changes)
    return replace(ds, planted_cases=tuple(cases))


def _first_shared(ds: Dataset) -> Any:
    return next(c for c in ds.planted_cases if c.variant == "shared_place")


def _mut_ac9_shared(ds: Dataset) -> Dataset:
    first = _first_shared(ds)
    return replace(ds, planted_cases=tuple(c for c in ds.planted_cases if c is not first))


def _mut_ac35(ds: Dataset) -> Dataset:
    case = _first_shared(ds)
    other = next(
        c.contact_id
        for c in ds.contacts
        if c.tenant_id == case.tenant_id and c.contact_id not in case.expected_contact_ids
    )
    return _shared_replace(ds, expected_contact_ids=(other,))


def _mut_ac36(ds: Dataset) -> Dataset:
    """Strip the case street from every row outside the case's expected documents."""
    case = _first_shared(ds)
    name = next(e.name for e in ds.gazetteer if e.place_id == case.place_id)
    rows = {}
    for source, table in ds.rows.items():
        out = []
        for r in table:
            if r.doc_id in case.expected_doc_ids or r.tenant_id != case.tenant_id:
                out.append(r)
                continue
            cols = {
                k: v.replace(name, "the street") if isinstance(v, str) else v
                for k, v in r.columns.items()
            }
            out.append(SourceRow(source, cols))
        rows[source] = tuple(out)
    return replace(ds, rows=rows)


def _mut_ac37(ds: Dataset) -> Dataset:
    case = _first_shared(ds)
    doc_id = case.expected_doc_ids[0]
    change = BatchChange(2, doc_id, case.tenant_id, doc_id.split(":", 1)[0], "resaved")
    return replace(ds, batch_changes=(change,))


MUTATIONS: dict[str, Callable[[Dataset], Dataset]] = {
    "S01-AC-2": _break_agent_ids,
    "S01-AC-10": _mut_ac10,
    "S01-AC-12": _mut_ac12,
    "S01-AC-21": _mut_ac21,
    "S01-AC-24": _mut_ac24,
    "S01-AC-33": _mut_ac33,
    "S01-AC-34": _mut_ac34,
    "S01-AC-9": _mut_ac9_shared,
    "S01-AC-35": _mut_ac35,
    "S01-AC-36": _mut_ac36,
    "S01-AC-37": _mut_ac37,
}


def test_s01_ac30_generated_datasets_pass_the_checker(ds_b1: Dataset, ds_b2: Dataset) -> None:
    assert invariants.check(ds_b1, ds_b1.params) == []
    assert invariants.check(ds_b2, ds_b2.params, baseline=ds_b1) == []


@pytest.mark.parametrize("code", sorted(MUTATIONS))
def test_s01_ac30_invariants_detect_each_seeded_defect(ds_b1: Dataset, code: str) -> None:
    mutated = MUTATIONS[code](ds_b1)
    found = {v.code for v in invariants.check(mutated, mutated.params)}
    assert code in found


def _b2_doc_replace(ds: Dataset, change: str, **columns: object) -> Dataset:
    """Edit the first batch-2 row listed with ``change``."""
    doc_id = next(c.doc_id for c in ds.batch_changes if c.change == change)
    source = doc_id.split(":", 1)[0]
    rows = tuple(
        SourceRow(source, {**r.columns, **columns}) if r.doc_id == doc_id else r
        for r in ds.rows[source]
    )
    return replace(ds, rows={**ds.rows, source: rows})


def test_s01_ac27_checker_flags_resaved_row_with_changed_column(
    ds_b1: Dataset, ds_b2: Dataset
) -> None:
    mutated = _b2_doc_replace(ds_b2, "resaved", internal_memo="SYNTH-CANARY-99999")
    found = invariants.check(mutated, mutated.params, baseline=ds_b1)
    assert [v.code for v in found] == ["S01-AC-27"]
    assert "resaved" in found[0].detail


def test_s01_ac27_checker_flags_noncontracted_row_with_changed_text(
    ds_b1: Dataset, ds_b2: Dataset
) -> None:
    mutated = _b2_doc_replace(ds_b2, "noncontracted_only", agent_id="agt_tampered")
    found = {v.code for v in invariants.check(mutated, mutated.params, baseline=ds_b1)}
    assert "S01-AC-27" in found


def test_s01_ac27_batch2_check_requires_batch1_baseline(ds_b2: Dataset) -> None:
    found = invariants.check(ds_b2, ds_b2.params)
    assert [(v.code, v.detail) for v in found] == [("S01-AC-27", "batch-1 baseline missing")]


def test_s01_ac26_checker_flags_unlisted_batch2_change(ds_b1: Dataset, ds_b2: Dataset) -> None:
    changed = {c.doc_id for c in ds_b2.batch_changes}
    index = next(i for i, r in enumerate(ds_b2.rows["call_summaries"]) if r.doc_id not in changed)
    mutated = _row_replace(ds_b2, "call_summaries", index, internal_memo="SYNTH-CANARY-99998")
    found = {v.code for v in invariants.check(mutated, mutated.params, baseline=ds_b1)}
    assert "S01-AC-26" in found


def test_s01_ac30_run_checks_batch2_against_batch1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = gen.batches.apply_batch2

    def tamper(ds: Dataset, p: Any) -> Dataset:
        return _b2_doc_replace(original(ds, p), "resaved", internal_memo="SYNTH-CANARY-99997")

    monkeypatch.setattr(gen.batches, "apply_batch2", tamper)
    data_dir = tmp_path / "data"
    with pytest.raises(SynthInvariantError) as err:
        run(params(2), data_dir)
    assert err.value.codes == ("S01-AC-27",)
    assert not data_dir.exists()


# ---------------------------------------------------------------- S01-AC-31


def test_s01_ac31_only_contract_names_written(tmp_path: Path) -> None:
    assert os.environ["HCS_MODEL_PROVIDER"] == "fake"
    assert "OPENAI_API_KEY" not in os.environ
    with (
        pytest.warns(UserWarning, match="socket"),
        pytest.raises(pytest_socket.SocketBlockedError),
    ):
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    unrelated = data_dir / "unrelated.txt"
    unrelated.write_bytes(b"keep me\n")

    run(params(1), data_dir)

    assert set(_files(data_dir)) == CONTRACT_NAMES | {"unrelated.txt"}
    assert unrelated.read_bytes() == b"keep me\n"
    assert sorted(p.name for p in data_dir.iterdir()) == [
        "contacts.jsonl",
        "gazetteer.json",
        "manifest.json",
        "unrelated.txt",
        "users.json",
        "warehouse",
    ]


# ---------------------------------------------------------------- S01-AC-32


def _window(updated_at: datetime) -> int:
    if B2_START <= updated_at < MIDNIGHT:
        return 2
    assert updated_at < B1_END
    return 1


def _check_manifest(data_dir: Path, batch: int) -> None:
    manifest = json.loads((data_dir / "manifest.json").read_text())
    assert manifest["manifest_version"] == 1
    assert manifest["seed"] == 42
    assert manifest["today"] == TODAY.isoformat()
    assert manifest["batch"] == batch

    corrupt = {r["doc_id"] for r in manifest["corrupt_rows"]}
    unchanged = {
        c["doc_id"]
        for c in manifest["batch_changes"]
        if c["change"] in ("resaved", "noncontracted_only")
    }
    counts: dict[tuple[str, str, int], Counter[str]] = {}
    totals: Counter[tuple[str, str]] = Counter()
    stamps: dict[int, list[datetime]] = {1: [], 2: []}
    for source in SOURCES:
        table = pq.read_table(data_dir / "warehouse" / f"{source}.parquet")
        key = KEY_COLUMN[source]
        for row in table.select([key, "tenant_id", "updated_at"]).to_pylist():
            doc_id = f"{source}:{row[key]}"
            k = _window(row["updated_at"])
            stamps[k].append(row["updated_at"])
            c = counts.setdefault((row["tenant_id"], source, k), Counter())
            c["rows_in_window"] += 1
            c["corrupt"] += doc_id in corrupt
            c["content_unchanged"] += doc_id in unchanged
            totals[(row["tenant_id"], source)] += 1

    contacts = Counter(
        json.loads(line)["tenant_id"]
        for line in (data_dir / "contacts.jsonl").read_text().splitlines()
    )
    assert set(manifest["row_counts"]) == {"brk_001", "brk_002"}
    for tenant, per_tenant in manifest["row_counts"].items():
        assert per_tenant["contacts"] == contacts[tenant]
        for source in SOURCES:
            entry = per_tenant[source]
            assert entry["rows_total"] == totals[(tenant, source)]
            assert set(entry) == {"rows_total", *(f"batch_{k}" for k in range(1, batch + 1))}
            for k in range(1, batch + 1):
                want = counts.get((tenant, source, k), Counter())
                assert entry[f"batch_{k}"] == {
                    "rows_in_window": want["rows_in_window"],
                    "corrupt": want["corrupt"],
                    "content_unchanged": want["content_unchanged"],
                }, (tenant, source, k)

    canonical = json.dumps(
        manifest["planted_cases"], sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    assert manifest["planted_digest"] == "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()

    assert [b["batch"] for b in manifest["batches"]] == list(range(1, batch + 1))
    for entry in manifest["batches"]:
        values = stamps[entry["batch"]]
        assert entry["updated_at_min"] == min(values).strftime("%Y-%m-%dT%H:%M:%SZ")
        assert entry["updated_at_max"] == max(values).strftime("%Y-%m-%dT%H:%M:%SZ")
    if batch == 1:
        assert stamps[2] == []

    for name in ("case_id",):
        ids = [c[name] for c in manifest["planted_cases"]]
        assert ids == sorted(ids)
    for listed in ("injection_rows", "adversarial_rows", "corrupt_rows", "batch_changes"):
        ids = [r["doc_id"] for r in manifest[listed]]
        assert ids == sorted(ids), listed


def test_s01_ac32_manifest_counts_and_digest(
    tmp_path: Path, written_b1: Path, art_b2: dict[str, bytes]
) -> None:
    _check_manifest(written_b1, batch=1)
    b2_dir = tmp_path / "b2"
    writer.write_atomically(b2_dir, art_b2)
    _check_manifest(b2_dir, batch=2)


def test_s01_ac32_json_artifact_format(written_b1: Path) -> None:
    for name in ("gazetteer.json", "users.json", "manifest.json"):
        text = (written_b1 / name).read_bytes().decode("utf-8")
        obj = json.loads(text)
        assert text == json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
        assert "\r" not in text
    lines = (written_b1 / "contacts.jsonl").read_bytes().decode("utf-8").split("\n")
    assert lines[-1] == ""
    records = [json.loads(line) for line in lines[:-1]]
    assert len(records) == 300
    ids = [r["contact_id"] for r in records]
    assert ids == sorted(ids)
    for line, rec in zip(lines, records, strict=False):
        assert line == json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# ---------------------------------------------------------------- S01-AC-25, 3, 26


def test_s01_ac25_render_is_deterministic(art_b1: dict[str, bytes]) -> None:
    again = render.render(gen.generate(params(1)))
    assert again.keys() == art_b1.keys()
    for name, data in art_b1.items():
        assert again[name] == data, name
    other = render.render(gen.generate(params(1, seed=43)))
    assert any(other[name] != data for name, data in art_b1.items())


def test_s01_ac3_written_parquet_schema_roundtrip(written_b1: Path) -> None:
    for source in SOURCES:
        schema = pq.read_schema(written_b1 / "warehouse" / f"{source}.parquet")
        assert schema.equals(EXPECTED_SCHEMAS[source]), source


def test_s01_ac26_batch2_direct_equals_batch1_then_batch2(tmp_path: Path) -> None:
    dir_a, dir_b = tmp_path / "a", tmp_path / "b"
    run(params(1), dir_a)
    run(params(2), dir_a)
    run(params(2), dir_b)
    assert _files(dir_a) == _files(dir_b)
    assert set(_files(dir_a)) == CONTRACT_NAMES
