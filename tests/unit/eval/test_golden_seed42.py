"""P05-T4: the frozen hand file against the real seed-42 synth output (hermetic, no Mongo).

Synth runs in-process into ``tmp_path`` with the cwd moved there, so no developer ``.env`` is
read (TEST-01). If P01's generator changes the planted cases at seed 42, the S05-AC-3 test fails
on the planted fingerprint: report it, never re-pin silently (P7).
"""

import os
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from contact_search import cli
from contact_search.domain.metrics import MIN_ROWS_PER_CLASS, QUALITY_CLASSES
from contact_search.eval import golden
from contact_search.eval.ground_truth import load_ground_truth

QUERY_MAX_LEN = 300


@pytest.fixture(scope="module")
def seed42(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("seed42")
    with pytest.MonkeyPatch.context() as mp:
        for name in [n for n in os.environ if n.startswith("HCS_")]:
            mp.delenv(name)  # module scope runs before the function-scoped _hermetic_env
        mp.setenv("HCS_DATA_DIR", str(root / "data"))
        mp.setenv("HCS_TODAY", "2026-06-01")
        mp.chdir(root)
        assert cli.main(["synth", "--seed", "42"]) == 0
    data_dir = root / "data"
    manifest = golden.load_manifest(data_dir)
    meta, hand, defects = golden.load_hand(
        golden.default_golden_path(), query_max_len=QUERY_MAX_LEN
    )
    planted = golden.derive_planted(manifest)
    return {
        "data_dir": data_dir,
        "manifest": manifest,
        "meta": meta,
        "hand": hand,
        "defects": defects,
        "rows": sorted([*planted, *hand], key=lambda r: r.query_id),
        "gt": load_ground_truth(data_dir),
    }


def test_s05_ac1_seed42_golden_set_sources(seed42: dict[str, Any]) -> None:
    rows = seed42["rows"]
    hand_ids = {r.query_id for r in seed42["hand"]}
    planted_ids = {f"P-{c['case_id']}" for c in seed42["manifest"]["planted_cases"]}
    assert {r.query_id for r in rows} == hand_ids | planted_ids
    assert len(hand_ids) == 18
    assert all(r.cls in golden.GOLDEN_CLASSES for r in rows)
    assert sum(1 for r in seed42["hand"] if r.cls == "adversarial") == 2
    assert all(r.base_query for r in seed42["hand"] if r.cls == "adversarial")


def test_s05_ac2_seed42_no_defects(seed42: dict[str, Any]) -> None:
    assert seed42["defects"] == []
    defects = golden.validate_rows(seed42["rows"], seed42["gt"], {"brk_001", "brk_002"})
    assert defects == []
    for row in seed42["hand"]:
        assert all(
            seed42["gt"].contact_tenant(c) == row.tenant_id for c in row.relevant_contact_ids
        )


def test_s05_ac3_seed42_no_freeze_mismatch(seed42: dict[str, Any]) -> None:
    meta = seed42["meta"]
    assert meta is not None
    sha = golden.planted_fingerprint(golden.derive_planted(seed42["manifest"]))
    mismatches = golden.check_freeze(
        meta,
        manifest_seed=seed42["manifest"]["seed"],
        evaluation_date=date(2026, 6, 1),
        planted_sha256=sha,
    )
    assert mismatches == []


def test_s05_ac3_seed42_min_rows_per_class(seed42: dict[str, Any]) -> None:
    assert golden.check_min_rows(seed42["rows"]) == []
    for cls in QUALITY_CLASSES:
        ranked = [r for r in seed42["rows"] if r.cls == cls and r.ranked]
        assert len(ranked) >= MIN_ROWS_PER_CLASS


def test_s05_ac1_seed42_golden_path_is_repo_relative() -> None:
    path = golden.default_golden_path()
    assert path == Path(golden.__file__).resolve().parents[3] / "eval" / "golden_hand.jsonl"
