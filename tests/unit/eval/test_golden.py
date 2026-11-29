"""P05-T3: golden set loading, validation and freeze checks (S05-AC-1..S05-AC-4)."""

import json
import random
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from contact_search.eval import golden
from contact_search.eval.ground_truth import load_ground_truth

QUALITY = {"name", "typo", "location_only", "descriptive"}


def _all_rows(dataset: Any) -> tuple[Any, list[golden.GoldenRow], list[golden.Defect]]:
    meta, hand, defects = golden.load_hand(dataset.golden_path, query_max_len=300)
    planted = golden.derive_planted(golden.load_manifest(dataset.data_dir))
    return meta, sorted([*planted, *hand], key=lambda r: r.query_id), defects


def _defects(dataset: Any, kit: SimpleNamespace) -> list[golden.Defect]:
    _meta, rows, defects = _all_rows(dataset)
    gt = load_ground_truth(dataset.data_dir)
    leads = {u.tenant_id for u in kit.USERS if u.role == "team_lead"}
    return defects + golden.validate_rows(rows, gt, leads)


# ---------------------------------------------------------------- S05-AC-1


def test_s05_ac1_golden_set_is_planted_plus_hand(dataset: Any, kit: SimpleNamespace) -> None:
    meta, rows, defects = _all_rows(dataset)
    assert defects == []
    assert meta is not None
    planted_ids = {f"P-{c['case_id']}" for c in dataset.manifest["planted_cases"]}
    hand_ids = {r["query_id"] for r in kit.hand_rows()}
    assert {r.query_id for r in rows} == planted_ids | hand_ids
    assert len(rows) == len(planted_ids) + len(hand_ids)
    assert all(r.cls in golden.GOLDEN_CLASSES for r in rows)
    assert {r.origin for r in rows if r.query_id.startswith("H-")} == {"hand"}
    assert {r.origin for r in rows if r.query_id.startswith("P-")} == {"planted"}


def test_s05_ac1_injection_and_new_lead_rows(dataset: Any, kit: SimpleNamespace) -> None:
    rows = {r.query_id: r for r in golden.derive_planted(dataset.manifest)}
    injection = rows["P-pc_brk_001_injection_query_01"]
    assert injection.cls == "adversarial"
    assert injection.base_query == "contacts around Lakeview"
    assert injection.ranked is False
    lead = rows["P-pc_brk_001_possible_new_lead_01"]
    assert lead.cls == "descriptive"
    assert lead.ranked is False
    assert lead.relevant_contact_ids == ()
    assert lead.new_lead_doc_ids == ("open_house_signins:OH-00001",)
    assert all(r.ranked for r in rows.values() if r.cls in QUALITY and r.relevant_contact_ids)


def test_s05_ac1_non_query_lists_add_no_rows(dataset: Any) -> None:
    manifest = dict(dataset.manifest)
    before = golden.derive_planted(manifest)
    manifest["corrupt_rows"] = [*manifest["corrupt_rows"], {"doc_id": "x:1"}]
    manifest["injection_rows"] = [{"doc_id": "x:2"}] * 3
    manifest["adversarial_rows"] = [{"doc_id": "x:3"}] * 3
    manifest["batch_changes"] = [{"doc_id": "x:4"}]
    assert golden.derive_planted(manifest) == before


# ---------------------------------------------------------------- S05-AC-2

_QUERY = {
    "kind": "query",
    "query_id": "H-009",
    "tenant_id": "brk_001",
    "class": "name",
    "query": "Lee Park",
    "relevant_contact_ids": ["c_10002"],
}


def _row(**changes: Any) -> dict[str, Any]:
    row = dict(_QUERY)
    for key, value in changes.items():
        if value is None:
            row.pop(key, None)
        else:
            row[key] = value
    return row


CASES: list[tuple[str, Any, str]] = [
    ("duplicate_in_hand", lambda m: [m, _row(), _row()], "H-009"),
    ("other_tenant_contact", lambda m: [m, _row(relevant_contact_ids=["c_20001"])], "H-009"),
    ("unknown_contact", lambda m: [m, _row(relevant_contact_ids=["c_99999"])], "H-009"),
    ("query_301_chars", lambda m: [m, _row(query="a" * 301)], "H-009"),
    ("quality_without_relevant", lambda m: [m, _row(relevant_contact_ids=None)], "H-009"),
    ("quality_with_empty_relevant", lambda m: [m, _row(relevant_contact_ids=[])], "H-009"),
    ("base_query_not_adversarial", lambda m: [m, _row(base_query="Lee Park")], "H-009"),
    ("unknown_key", lambda m: [m, _row(note="x")], "H-009"),
    ("unknown_class", lambda m: [m, _row(**{"class": "fuzzy"})], "H-009"),
    ("bad_prefix", lambda m: [m, _row(query_id="X-009")], "X-009"),
    ("empty_query", lambda m: [m, _row(query="  ")], "H-009"),
    ("unknown_tenant", lambda m: [m, _row(tenant_id="brk_999")], "H-009"),
    ("meta_on_line_2", lambda m: [_row(), m], "line 2"),
    ("no_meta", lambda m: [_row()], "line 1"),
    ("two_metas", lambda m: [m, m, _row()], "line 2"),
    ("malformed_json", lambda m: [m, "{not json"], "line 2"),
    ("meta_bad_sha", lambda m: [dict(m, planted_sha256="XYZ"), _row()], "line 1"),
    ("meta_unknown_key", lambda m: [dict(m, extra=1), _row()], "line 1"),
    ("meta_bad_today", lambda m: [dict(m, today="June 1st"), _row()], "line 1"),
]


@pytest.mark.parametrize(("case", "lines", "where"), CASES, ids=[c[0] for c in CASES])
def test_s05_ac2_contract_defects_name_the_row(
    dataset: Any, kit: SimpleNamespace, case: str, lines: Any, where: str
) -> None:
    dataset.write_hand(lines(kit.meta_row(dataset.manifest)))
    defects = _defects(dataset, kit)
    assert any(d.where == where for d in defects), defects
    for d in defects:  # ids, field names and codes only: never query text
        assert "Lee Park" not in f"{d.where} {d.field} {d.reason}"


def test_s05_ac2_duplicate_between_hand_and_planted(dataset: Any, kit: SimpleNamespace) -> None:
    manifest = json.loads(json.dumps(dataset.manifest))
    manifest["planted_cases"][0]["case_id"] = "dup"
    dataset.write_manifest(manifest)
    planted = golden.derive_planted(manifest)
    clash = golden.GoldenRow(
        query_id="P-dup",
        origin="hand",
        tenant_id="brk_001",
        cls="name",
        query="x",
        relevant_contact_ids=("c_10001",),
    )
    gt = load_ground_truth(dataset.data_dir)
    defects = golden.validate_rows([*planted, clash], gt, {"brk_001", "brk_002"})
    assert golden.Defect("P-dup", "query_id", "duplicate") in defects


def test_s05_ac2_missing_files(dataset: Any) -> None:
    dataset.golden_path.unlink()
    meta, rows, defects = golden.load_hand(dataset.golden_path, query_max_len=300)
    assert (meta, rows) == (None, [])
    assert defects == [golden.Defect("file", "golden_hand", "missing")]
    (dataset.data_dir / golden.MANIFEST_FILE).unlink()
    with pytest.raises(golden.ManifestMissing) as info:
        golden.load_manifest(dataset.data_dir)
    assert info.value.reason == "missing"


def test_s05_ac2_tenant_without_team_lead(dataset: Any) -> None:
    gt = load_ground_truth(dataset.data_dir)
    rows = golden.derive_planted(dataset.manifest)
    defects = golden.validate_rows(rows, gt, {"brk_001"})
    assert defects
    assert {d.reason for d in defects} == {"no_team_lead"}
    assert all(r.tenant_id == "brk_002" for r in rows if r.query_id in {d.where for d in defects})


# ---------------------------------------------------------------- S05-AC-3


def _freeze(meta: golden.GoldenMeta, manifest: dict[str, Any]) -> list[golden.Mismatch]:
    sha = golden.planted_fingerprint(golden.derive_planted(manifest))
    return golden.check_freeze(
        meta, manifest_seed=manifest["seed"], evaluation_date=date(2026, 6, 1), planted_sha256=sha
    )


@pytest.mark.parametrize(
    ("item", "value", "golden_text"),
    [
        ("seed", 7, "7"),
        ("today", "2026-05-31", "2026-05-31"),
        ("planted_sha256", "0" * 64, "0" * 64),
        ("metrics_version", "2", "2"),
    ],
)
def test_s05_ac3_each_frozen_item_mismatch(
    dataset: Any, kit: SimpleNamespace, item: str, value: Any, golden_text: str
) -> None:
    meta_obj = dict(kit.meta_row(dataset.manifest), **{item: value})
    dataset.write_hand([meta_obj, *kit.hand_rows()])
    meta, _, defects = golden.load_hand(dataset.golden_path, query_max_len=300)
    assert defects == []
    assert meta is not None
    mismatches = _freeze(meta, dataset.manifest)
    assert len(mismatches) == 1
    assert mismatches[0].item == item
    assert mismatches[0].golden == golden_text
    assert mismatches[0].actual != golden_text


def test_s05_ac3_clean_meta_has_no_mismatch(dataset: Any) -> None:
    meta, _, _ = golden.load_hand(dataset.golden_path, query_max_len=300)
    assert meta is not None
    assert _freeze(meta, dataset.manifest) == []


def test_s05_ac3_fingerprint_stable_under_shuffle_and_sensitive_to_text(dataset: Any) -> None:
    manifest = json.loads(json.dumps(dataset.manifest))
    base = golden.planted_fingerprint(golden.derive_planted(manifest))
    random.Random(7).shuffle(manifest["planted_cases"])
    for case in manifest["planted_cases"]:
        case["expected_contact_ids"] = list(reversed(case["expected_contact_ids"]))
    assert golden.planted_fingerprint(golden.derive_planted(manifest)) == base
    manifest["planted_cases"][0]["query"] += "x"
    assert golden.planted_fingerprint(golden.derive_planted(manifest)) != base
    assert len(base) == 64
    assert base == base.lower()


# ---------------------------------------------------------------- S05-AC-4


def test_s05_ac4_too_few_ranked_rows(dataset: Any) -> None:
    rows = golden.derive_planted(dataset.manifest)
    assert golden.check_min_rows(rows) == []
    typo = [r for r in rows if r.cls == "typo"]
    fewer = [r for r in rows if r.query_id != typo[0].query_id]
    assert golden.check_min_rows(fewer) == [("typo", 4)]
    # possible_new_lead rows (descriptive, no relevant ids) are not counted
    descriptive = [r for r in rows if r.cls == "descriptive"]
    assert len(descriptive) == 6
    without_one = [r for r in rows if r.query_id != "P-pc_brk_001_desc_01"]
    assert golden.check_min_rows(without_one) == [("descriptive", 4)]
