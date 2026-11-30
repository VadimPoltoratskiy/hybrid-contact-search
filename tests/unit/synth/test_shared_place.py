"""SPEC-01 ``shared_place`` descriptive variant (S01-AC-35..38) against the reference data.

Expectations are recomputed with the system's normalisation, geohash and gazetteer
(``support.Profiles``), never read back from synth helpers (ARCH-07). The pre-variant reference
is ``baseline_seed42.json``, recorded by ``capture_baseline.py`` before the variant existed; the
generator with the variant stage disabled must still equal it byte for byte.
"""

import hashlib
import json
import os
from collections import Counter
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest

from contact_search import cli
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain import geohash
from contact_search.synth import batches, invariants, plant_shared_place, render
from contact_search.synth.generate import SynthInvariantError, generate
from contact_search.synth.model import Dataset, PlantedCase, SourceRow
from tests.unit.synth import capture_baseline, oracle, seed42_check, support
from tests.unit.synth.conftest import TODAY, params

VARIANT = "shared_place"
B1_END = datetime.combine(TODAY, time(0, 0), tzinfo=UTC) - timedelta(days=30)
SEEDS = (42, 43, 7)


def _baseline() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(capture_baseline.BASELINE.read_text())
    return data


def _no_variant(*_args: object, **_kwargs: object) -> None:
    return None


def _generate_without_variant(batch: int) -> Dataset:
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(plant_shared_place, "build", _no_variant)
        return generate(params(batch))


def _row_digests(ds: Dataset) -> dict[str, str]:
    return {
        r.doc_id: capture_baseline.row_digest(r.columns) for rows in ds.rows.values() for r in rows
    }


def _case_digests(ds: Dataset) -> dict[str, str]:
    return {c.case_id: capture_baseline.case_digest(c.to_dict()) for c in ds.planted_cases}


def _shared(ds: Dataset) -> list[PlantedCase]:
    return [c for c in ds.planted_cases if c.variant == VARIANT]


def _earlier(ds: Dataset) -> list[PlantedCase]:
    return [c for c in ds.planted_cases if c.variant != VARIANT]


def _earlier_contacts(ds: Dataset) -> set[str]:
    return {cid for c in _earlier(ds) for cid in c.expected_contact_ids}


def _owner(row: SourceRow) -> str | None:
    col = "seller_contact_id" if row.source == "listing_descriptions" else "contact_id"
    value = row.columns.get(col)
    return str(value) if value is not None else None


def _overwritten(ds: Dataset, ref: Dataset) -> list[SourceRow]:
    before = _row_digests(ref)
    return [
        r
        for rows in ds.rows.values()
        for r in rows
        if capture_baseline.row_digest(r.columns) != before.get(r.doc_id)
    ]


@pytest.fixture(scope="module")
def gz(ds_b1: Dataset) -> Gazetteer:
    return support.system_gazetteer(ds_b1)


@pytest.fixture(scope="module")
def prof(ds_b1: Dataset, gz: Gazetteer) -> support.Profiles:
    return support.Profiles(ds_b1, gz)


@pytest.fixture(scope="module")
def ref_b1() -> Dataset:
    return _generate_without_variant(1)


@pytest.fixture(scope="module")
def ref_b2() -> Dataset:
    return _generate_without_variant(2)


# ---------------------------------------------------------------- S01-AC-37 reference data


@pytest.mark.parametrize("batch", [1, 2], ids=["batch1", "batch2"])
def test_s01_ac37_baseline_matches_current_generator(
    batch: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the variant stage disabled, the generator equals the pre-variant reference."""
    monkeypatch.setattr(plant_shared_place, "build", _no_variant)
    ref = _baseline()["batches"][str(batch)]
    ds = generate(params(batch))
    manifest = render.manifest(ds)
    artifacts = render.render(ds)
    assert {n: capture_baseline.sha256_hex(b) for n, b in artifacts.items()} == ref["artifacts"]
    assert _row_digests(ds) == ref["rows"]
    assert _case_digests(ds) == ref["planted_cases"]
    assert capture_baseline.manifest_other(manifest) == ref["manifest_other"]
    assert manifest["row_counts"] == ref["row_counts"]
    assert manifest["planted_digest"] == ref["planted_digest"]


def test_s01_ac37_change_targets_match_batch2_manifest(ref_b1: Dataset, ds_b2: Dataset) -> None:
    targets = batches.change_targets(ref_b1, params(1))
    listed = {c.doc_id for c in ds_b2.batch_changes if c.change not in {"new", "corrupt"}}
    assert targets == listed
    assert targets


# ---------------------------------------------------------------- S01-AC-9, S01-AC-35


def test_s01_ac9_case_counts_and_fields(ds_b1: Dataset) -> None:
    for tenant in ds_b1.tenants:
        own = [c for c in ds_b1.planted_cases if c.tenant_id == tenant.tenant_id]
        classes = Counter(c.query_class for c in own if c.kind != "injection_query")
        assert classes["descriptive"] >= 18
        shared = [c for c in own if c.variant == VARIANT]
        assert len(shared) == 6
        assert all(c.kind == "descriptive" for c in shared)
        others = [c for c in own if c.kind == "descriptive" and c.variant != VARIANT]
        assert len(others) >= 6
        assert sum(c.variant == "timeframe" for c in others) >= 2
    assert len(ds_b1.planted_cases) == 78


def test_s01_ac35_six_cases_per_tenant_and_place_rules(ds_b1: Dataset, gz: Gazetteer) -> None:
    earlier_places = {c.place_id for c in _earlier(ds_b1) if c.place_id}
    earlier_contacts = _earlier_contacts(ds_b1)
    names = {t.lower() for c in ds_b1.contacts for t in (c.first_name, c.last_name)}
    entries = {e.place_id: e for e in ds_b1.gazetteer}
    for tenant in ds_b1.tenants:
        t = tenant.tenant_id
        shared = sorted((c for c in _shared(ds_b1) if c.tenant_id == t), key=lambda c: c.case_id)
        earlier_numbers = [
            int(c.case_id.rsplit("_", 1)[1])
            for c in _earlier(ds_b1)
            if c.tenant_id == t and c.kind == "descriptive"
        ]
        first = max(earlier_numbers) + 1
        assert [c.case_id for c in shared] == [
            f"pc_{t}_descriptive_{n:02d}" for n in range(first, first + 6)
        ]
        assert len({c.place_id for c in shared}) == 6
        assert len({cid for c in shared for cid in c.expected_contact_ids}) == 6
        for case in shared:
            assert case.place_id is not None
            assert case.place_id.startswith("st_")
            assert entries[case.place_id].kind == "street"
            assert case.place_id not in earlier_places
            assert len(case.expected_contact_ids) == 1
            target = ds_b1.contact(case.expected_contact_ids[0])
            assert len(target.agent_ids) == 1
            assert target.contact_id not in earlier_contacts
            assert {m.place_id for _, _, m in gz.scan(case.query)} == {case.place_id}
            words = set(oracle.words(case.query))
            assert not words & names, case.case_id
            attrs = dict(case.attributes or {})
            assert f"{attrs['beds']}-bed" in case.query
            assert attrs["property_type"] in words
            assert set(attrs["features"]) <= words
            assert support.VERBS[attrs["intent"]] in words
            assert case.query_class == "descriptive"


def test_s01_ac35_unique_only_at_full_combination(ds_b1: Dataset, prof: support.Profiles) -> None:
    for case in _shared(ds_b1):
        attrs = dict(case.attributes or {})
        assert case.place_id is not None
        matching = [
            c.contact_id
            for c in ds_b1.contacts
            if c.tenant_id == case.tenant_id and prof.of(c.contact_id).covers(attrs, case.place_id)
        ]
        assert matching == list(case.expected_contact_ids), case.case_id


def test_s01_ac35_place_alone_is_not_unique(ds_b1: Dataset, prof: support.Profiles) -> None:
    for case in _shared(ds_b1):
        naming = [
            c.contact_id
            for c in ds_b1.contacts
            if c.tenant_id == case.tenant_id and case.place_id in prof.of(c.contact_id).places
        ]
        assert set(case.expected_contact_ids) < set(naming)
        assert len(naming) >= 4, case.case_id


def test_s01_ac35_timeframe_evidence_in_window(ds_b1: Dataset) -> None:
    rows = ds_b1.row_by_doc_id()
    with_phrase = 0
    for case in _shared(ds_b1):
        phrase = dict(case.attributes or {}).get("timeframe_phrase")
        if not phrase:
            continue
        with_phrase += 1
        assert str(phrase) in case.query
        start, end = oracle.timeframe_window(str(phrase), ds_b1.params.today)
        for doc_id in case.expected_doc_ids:
            event = support.event_date(rows[doc_id])
            assert event is not None
            assert start <= event <= end, (case.case_id, doc_id)
    assert with_phrase == 4  # cases 2 and 5 of each tenant


def test_s01_ac35_expected_evidence_is_the_targets_own(ds_b1: Dataset, gz: Gazetteer) -> None:
    rows = ds_b1.row_by_doc_id()
    keys = support.KeyIndex(ds_b1)
    for case in _shared(ds_b1):
        target = ds_b1.contact(case.expected_contact_ids[0])
        assert case.expected_doc_ids
        for doc_id in case.expected_doc_ids:
            row = rows[doc_id]
            assert keys.linked(row) == {target.contact_id}
            assert row.columns["agent_id"] == target.agent_ids[0]
            named = {m.place_id for _, _, m in gz.scan(support.row_text(row))}
            assert case.place_id in named, doc_id


# ---------------------------------------------------------------- S01-AC-36


def test_s01_ac36_distractor_patterns(
    ds_b1: Dataset, ref_b1: Dataset, prof: support.Profiles, gz: Gazetteer
) -> None:
    earlier_contacts = _earlier_contacts(ds_b1)
    cells = {m.place_id: (m.geohash5, m.geohash6) for m in gz.entries if m.kind == "street"}
    distractors: set[str] = set()
    for case in _shared(ds_b1):
        attrs = dict(case.attributes or {})
        assert case.place_id is not None
        g5, g6 = cells[case.place_id]
        point = next(e for e in ds_b1.gazetteer if e.place_id == case.place_id)
        assert geohash.encode(point.lat, point.lng, 6) == g6
        near = {pid for pid, (c5, c6) in cells.items() if c5 == g5 and c6 != g6}
        named = 0
        found = {"A": False, "B": False, "D": False}
        for contact in ds_b1.contacts:
            cid = contact.contact_id
            if contact.tenant_id != case.tenant_id or cid in case.expected_contact_ids:
                continue
            if cid in earlier_contacts:
                continue
            p = prof.of(cid)
            all_features = all(p.has_feature(f) for f in attrs["features"])
            if case.place_id in p.places:
                named += 1
                if (
                    p.has_type(attrs["property_type"])
                    and p.has_intent(attrs["intent"])
                    and not all_features
                ):
                    found["A"] = True
                    distractors.add(cid)
                other_type = not p.has_type(attrs["property_type"]) and any(
                    p.has_type(t) for t in support.DESCRIPTIVE_TYPES if t != attrs["property_type"]
                )
                other_intent = not p.has_intent(attrs["intent"]) and any(
                    p.has_intent(i) for i in support.VERBS if i != attrs["intent"]
                )
                if all_features and (other_type or other_intent):
                    found["B"] = True
                    distractors.add(cid)
            elif (
                p.has_type(attrs["property_type"])
                and p.has_beds(attrs["beds"])
                and all_features
                and p.has_intent(attrs["intent"])
                and p.places & near
            ):
                found["D"] = True
                distractors.add(cid)
        assert named >= 3, case.case_id
        assert found == {"A": True, "B": True, "D": True}, case.case_id
    assert not distractors & earlier_contacts
    # Every overwritten row outside the expected evidence is a distractor row.
    expected_docs = {d for c in _shared(ds_b1) for d in c.expected_doc_ids}
    targets = {cid for c in _shared(ds_b1) for cid in c.expected_contact_ids}
    names = {t.lower() for c in ds_b1.contacts for t in (c.first_name, c.last_name)}
    features = oracle.vocab_features()
    keys = support.KeyIndex(ds_b1)
    rows = [r for r in _overwritten(ds_b1, ref_b1) if r.doc_id not in expected_docs]
    assert len(rows) >= 12 * 4
    for row in rows:
        linked = keys.linked(row)
        assert len(linked) == 1, row.doc_id
        owner = ds_b1.contact(next(iter(linked)))
        assert owner.contact_id not in targets
        assert owner.contact_id not in earlier_contacts
        assert row.columns["agent_id"] in owner.agent_ids
        assert not set(oracle.words(support.row_text(row))) & names
        if row.source == "crm_activity":
            payload = support.payload_obj(row)
            assert payload is not None
            prefs = payload["preferences"]
            assert isinstance(prefs, dict)
            assert set(prefs["features"]) <= features


# ---------------------------------------------------------------- S01-AC-37


def _check_against_reference(ds: Dataset, ref: Dataset, ds_b2: Dataset) -> None:
    ref_data = _baseline()["batches"][str(ds.params.batch)]
    artifacts = render.render(ds)
    manifest = render.manifest(ds)
    for name in ("contacts.jsonl", "gazetteer.json", "users.json"):
        assert capture_baseline.sha256_hex(artifacts[name]) == ref_data["artifacts"][name]
    digests = _row_digests(ds)
    assert set(digests) == set(ref_data["rows"])
    changed = {d for d, h in digests.items() if ref_data["rows"][d] != h}
    # free in the reference: in no manifest list, reservation or batch change of either batch
    listed = set(ref.manifest_doc_ids()) | set(ref.reservations.values())
    listed |= {c.doc_id for c in ds_b2.batch_changes}
    earlier_contacts = _earlier_contacts(ds)
    keys = support.KeyIndex(ds)
    involved = {cid for c in _shared(ds) for cid in c.expected_contact_ids}
    ref_rows, rows = ref.row_by_doc_id(), ds.row_by_doc_id()
    for doc_id in sorted(changed):
        old, new = ref_rows[doc_id], rows[doc_id]
        assert doc_id not in listed, doc_id
        assert _owner(old) not in earlier_contacts, doc_id
        assert old.key == new.key
        assert old.tenant_id == new.tenant_id
        assert old.columns["internal_memo"] == new.columns["internal_memo"]
        updated = new.columns["updated_at"]
        assert isinstance(updated, datetime)
        assert updated < B1_END
        linked = keys.linked(new)
        assert len(linked) == 1, doc_id
        assert not linked & earlier_contacts
        involved |= linked
    # every overwritten row is linked to a shared target or one of its 4 distractors
    assert len(involved) == 12 * 5
    assert {d for c in _shared(ds) for d in c.expected_doc_ids} <= changed
    cases = _case_digests(ds)
    for case_id, digest in ref_data["planted_cases"].items():
        assert cases[case_id] == digest
    assert set(cases) - set(ref_data["planted_cases"]) == {c.case_id for c in _shared(ds)}
    assert len(_shared(ds)) == 12
    assert capture_baseline.manifest_other(manifest) == ref_data["manifest_other"]
    assert manifest["row_counts"] == ref_data["row_counts"]
    assert manifest["planted_digest"] != ref_data["planted_digest"]
    canonical = json.dumps(
        manifest["planted_cases"], sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    assert manifest["planted_digest"] == "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


def test_s01_ac37_byte_identity_except_additions_batch1(
    ds_b1: Dataset, ref_b1: Dataset, ds_b2: Dataset
) -> None:
    _check_against_reference(ds_b1, ref_b1, ds_b2)


def test_s01_ac37_byte_identity_except_additions_batch2(ds_b2: Dataset, ref_b2: Dataset) -> None:
    _check_against_reference(ds_b2, ref_b2, ds_b2)


def test_s01_ac37_variant_stream_is_isolated(
    monkeypatch: pytest.MonkeyPatch, ds_b1: Dataset, ref_b1: Dataset
) -> None:
    monkeypatch.setattr(plant_shared_place, "STREAM_LABEL", "shared_place_reseeded")
    other = generate(params(1))
    assert invariants.check(other, other.params) == []
    assert [c.to_dict() for c in _shared(other)] != [c.to_dict() for c in _shared(ds_b1)]
    ref_data = _baseline()["batches"]["1"]
    cases = _case_digests(other)
    for case_id, digest in ref_data["planted_cases"].items():
        assert cases[case_id] == digest
    keys = support.KeyIndex(other)
    involved = {cid for c in _shared(other) for cid in c.expected_contact_ids}
    for row in _overwritten(other, ref_b1):
        assert len(keys.linked(row)) == 1
        involved |= keys.linked(row)
    assert len(involved) == 12 * 5
    assert not involved & _earlier_contacts(other)
    assert other.contacts == ref_b1.contacts
    assert render.manifest(other)["row_counts"] == ref_data["row_counts"]


def test_s01_ac37_batch2_never_touches_variant_rows(
    ds_b1: Dataset, ds_b2: Dataset, ref_b1: Dataset
) -> None:
    changed = {c.doc_id for c in ds_b2.batch_changes}
    overwritten = {r.doc_id for r in _overwritten(ds_b1, ref_b1)}
    shared_docs = {d for c in _shared(ds_b1) for d in c.expected_doc_ids}
    assert not changed & overwritten
    assert not changed & shared_docs
    assert _shared(ds_b1) == _shared(ds_b2)
    rows_b1, rows_b2 = ds_b1.row_by_doc_id(), ds_b2.row_by_doc_id()
    for doc_id in sorted(overwritten):
        assert rows_b1[doc_id].columns == rows_b2[doc_id].columns


@pytest.mark.parametrize("seed", SEEDS)
def test_s01_ac37_deterministic_across_seeds(seed: int) -> None:
    for batch in (1, 2):
        p = params(batch, seed=seed)
        first, second = generate(p), generate(p)
        assert render.render(first) == render.render(second)
        baseline = generate(params(1, seed=seed)) if batch == 2 else None
        assert invariants.check(first, p, baseline=baseline) == []
        assert len(_shared(first)) == 12


def test_s01_ac37_retry_restores_every_row(
    monkeypatch: pytest.MonkeyPatch, ref_b1: Dataset
) -> None:
    """A rejected attempt leaves no overwritten row behind (the stage's restore path)."""
    real = invariants.shared_place_violations
    calls = {"n": 0}

    def fail_first(ds: Dataset, ix: invariants.Index) -> list[invariants.Violation]:
        calls["n"] += 1
        if calls["n"] == 1:
            return [invariants.Violation("S01-AC-35", "forced")]
        return real(ds, ix)

    monkeypatch.setattr(invariants, "shared_place_violations", fail_first)
    ds = generate(params(1))
    assert calls["n"] > 1
    assert invariants.check(ds, ds.params) == []
    keys = support.KeyIndex(ds)
    involved = {cid for c in _shared(ds) for cid in c.expected_contact_ids}
    for row in _overwritten(ds, ref_b1):
        involved |= keys.linked(row)
    assert len(involved) == 12 * 5
    expected_docs = {d for c in _shared(ds) for d in c.expected_doc_ids}
    notes = [
        r
        for r in _overwritten(ds, ref_b1)
        if r.source == "showing_notes" and r.doc_id not in expected_docs
    ]
    assert len(notes) == 12 * 4
    assert set(Counter(_owner(r) for r in notes).values()) == {1}


# ---------------------------------------------------------------- S01-AC-38


def _hashes(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture
def synth_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A seed-42 artifact set in a scratch ``HCS_DATA_DIR``; cwd moved so no ``.env`` is read."""
    work = tmp_path / "cwd"
    work.mkdir()
    monkeypatch.chdir(work)
    for name in [n for n in os.environ if n.startswith("HCS_")]:
        monkeypatch.delenv(name)
    data_dir = tmp_path / "data"
    monkeypatch.setenv("HCS_DATA_DIR", str(data_dir))
    monkeypatch.setenv("HCS_TODAY", "2026-06-01")
    monkeypatch.setenv("HCS_MODEL_PROVIDER", "fake")
    assert cli.main(["synth", "--seed", "42"]) == 0
    return data_dir


def _assert_exit_1_unchanged(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _hashes(data_dir)
    tokens = list(json.loads((data_dir / "users.json").read_text()))
    capsys.readouterr()
    assert cli.main(["synth", "--seed", "42"]) == 1
    captured = capsys.readouterr()
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1
    assert "S01-AC-38" in lines[0]
    for token in tokens:
        assert token not in captured.err
        assert token not in captured.out
    assert _hashes(data_dir) == before


def test_s01_ac38_no_free_rows_exits_1_and_keeps_previous_set(
    synth_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(plant_shared_place, "free_rows", lambda *a, **k: [])
    _assert_exit_1_unchanged(synth_env, capsys)


def test_s01_ac38_no_neighbour_street_exits_1_and_keeps_previous_set(
    synth_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(plant_shared_place, "neighbour_streets", lambda *a, **k: [])
    _assert_exit_1_unchanged(synth_env, capsys)


@pytest.mark.parametrize(
    ("seam", "code"),
    [("free_rows", "S01-AC-37"), ("neighbour_streets", "S01-AC-36")],
)
def test_s01_ac38_infeasible_variant_names_the_invariant(
    monkeypatch: pytest.MonkeyPatch, seam: str, code: str
) -> None:
    monkeypatch.setattr(plant_shared_place, seam, lambda *a, **k: [])
    with pytest.raises(SynthInvariantError) as info:
        generate(params(1))
    assert info.value.codes == ("S01-AC-38",)
    detail = info.value.violations[0].detail
    assert detail.startswith(f"{code} brk_001 case 07"), detail


# ---------------------------------------------------------------- S01-AC-32, S01-AC-37 (CLI)


@pytest.mark.parametrize("batch", [1, 2], ids=["batch1", "batch2"])
def test_s01_ac37_cli_seed42_scratch_run(
    batch: int, synth_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    if batch == 2:
        assert cli.main(["synth", "--seed", "42", "--batch", "2"]) == 0
        assert "planted_cases=78 " in capsys.readouterr().out
    assert seed42_check.main(str(synth_env)) == 0
    out = capsys.readouterr().out
    assert "planted_cases=78" in out
    assert "planted_fingerprint=" in out


def test_s01_ac37_seed42_check_rejects_a_changed_reference_case(
    synth_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest_path = synth_env / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    first = manifest["planted_cases"][0]
    manifest["planted_cases"][0] = {**first, "query": first["query"] + " x"}
    manifest_path.write_text(json.dumps(manifest))
    assert seed42_check.main(str(synth_env)) == 1
    assert first["case_id"] in capsys.readouterr().out
