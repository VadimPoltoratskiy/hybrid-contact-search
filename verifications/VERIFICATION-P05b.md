# Verification: PLAN-SPEC-01-shared-place, phase P05b (eval per-variant slice table) (iteration 1)

**Date:** 2026-11-30   **Plan:** plans/PLAN-SPEC-01-shared-place.md   **Phase(s):** P05b   **BASE_SHA:** 358b651

## Summary

| Status | Count |
|---|---|
| Implemented | 4 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 1 (eval-marked e2e test `test_s05_ac29_e2e_both_slices_measured`; deferred by the plan) |
| Orphaned changes | 0 (2 upstream spec files listed below for information) |

Phase-wide: ruff check pass, ruff format --check pass, mypy pass, lint-imports pass (10 kept, 0 broken).

## Per-task status

### P05b-T1: Slice labels and slice aggregation
- **Status:** Implemented
- **Files:** `src/contact_search/eval/golden.py`: exists; `src/contact_search/eval/runner.py`: exists
- **Criteria:**
  - `SLICES` constant: PASS. Evidence: `golden.py:44: SLICES: Final[tuple[str, ...]] = (SHARED_PLACE_SLICE, OTHER_SLICE)` with `SHARED_PLACE_SLICE = "descriptive/shared_place"`, `OTHER_SLICE = "descriptive/other"`.
  - `slice_labels(manifest, rows) -> dict[str, str]`: PASS. Evidence: `golden.py:338`; reads `case.get("variant")`, maps `P-<case_id>` planted rows to shared_place, every other `descriptive` row to other.
  - Fingerprint definition unchanged: PASS. Evidence: diff of `golden.py` adds only constants and `slice_labels`; `GoldenRow`, `derive_planted`, `planted_fingerprint`, `_FINGERPRINT_KEYS` untouched. Test `test_s05_ac29_variant_leaves_planted_fingerprint_unchanged` passes.
  - One aggregation helper shared by cells and slices: PASS. Evidence: `runner.py: def _aggregate(mine, ranked, *, measurable)`, called from `_cells` and the new `_slices(rows, scores, modes, labels, *, valid, short_classes)`.
  - `_gate` signature unchanged, reads cells only (S05-AC-15): PASS. Evidence: `runner.py:356: def _gate(cells: Sequence[Cell], *, wanted: bool, invalid: bool, errors: bool)`.
- **Tests:** `-k s05_ac14` collected 4, `-k s05_ac15` collected 6, `-k s05_ac29` collected 13; `uv run pytest -q tests/unit/eval -k "s05_ac14 or s05_ac15 or s05_ac29"`: pass (`22 passed, 174 deselected`).

### P05b-T2: `slices` in the JSON report and the stdout slice table
- **Status:** Implemented
- **Files:** `src/contact_search/eval/report.py`: exists; `src/contact_search/eval/runner.py` (pass-through `slices=slices`): exists
- **Criteria:**
  - `SliceCell` dataclass with `slice, cls, mode, n, recall_at_10, mrr, ndcg_at_10, degraded, errors, measured`: PASS. Evidence: `report.py: class SliceCell`.
  - `"slices"` emitted directly after `"cells"`, keys in Contracts order: PASS. Evidence: `build_report` dict literal; `test_s05_ac29_slice_keys_and_order` asserts index and per-entry key list.
  - `REPORT_VERSION` stays `"1"`: PASS. Evidence: `report.py:18: REPORT_VERSION: Final = "1"`.
  - Stdout slice table header exact, 24-char label column, requested modes only, `not measured` for `None`, blank line, then gate line: PASS. Evidence: `_SLICE_HEADER` in `report.py`; `render_stdout` skips `entry["mode"] not in modes`; `test_s05_ac29_stdout_slice_table_after_class_table`.
- **Tests:** `-k s05_ac18` collected 2, `-k s05_ac20` collected 1, `-k s05_ac21` collected 2; `uv run pytest -q tests/unit/eval -k "s05_ac18 or s05_ac20 or s05_ac21 or s05_ac29"`: pass (`17 passed, 179 deselected`).

### P05b-T3: Slice tests
- **Status:** Implemented
- **Files:** `tests/unit/eval/test_report.py`: exists (modified); `tests/unit/eval/test_slices.py`: exists (new); `tests/eval/test_eval_e2e.py`: exists (modified)
- **Criteria:**
  - `TOP_KEYS` gains `"slices"` after `"cells"`; `_report` passes `slices=`: PASS. Evidence: diff of `test_report.py`.
  - All 8 planned `test_slices.py` tests present (plus 2 extra label/fingerprint tests): PASS. Evidence: `grep "^async def test_\|^def test_"` lists `one_entry_per_slice_and_mode_in_order`, `slice_values_are_row_means`, `slices_partition_the_descriptive_cell`, `hand_rows_are_other`, `gate_ignores_slices`, `no_shared_place_cases_not_measured`, `unrequested_mode_not_measured`, `two_runs_byte_identical`.
  - `test_s05_ac29_e2e_both_slices_measured` (eval marker) exists: PASS (collected).
  - `uv run pytest --collect-only -q -k s05_ac29` lists unit and eval tests: PASS (13 collected: 2 in test_report, 10 in test_slices, 1 in tests/eval).
- **Tests:** `uv run pytest -q tests/unit/eval -k s05_ac29`: pass (`12 passed, 184 deselected`).
  - Eval-marked `test_s05_ac29_e2e_both_slices_measured`: **NOT CHECKABLE**. Docker Atlas is up, but the plan itself defers this test ("eval test after the wave") and states it cannot pass until P01b has landed and S05-Q15 (Open questions #1) is resolved. P01b has not landed in the shared tree yet (`src/contact_search/synth/plant_shared_place.py`: No such file or directory), so the test would currently fail on `n > 0` for `descriptive/shared_place` by construction. Not run.

### P05b-T4: Regression
- **Status:** Implemented
- **Files:** none owned (read-only run)
- **Criteria:**
  - Existing `s05_ac14`/`s05_ac15`/`s05_ac20` tests unchanged and green: PASS (see T1/T2 runs).
  - Hermetic suite green: PASS.
- **Tests:** `uv run pytest -q tests/unit/eval`: pass (`196 passed`); `uv run pytest -q -m "not integration and not eval"`: pass (`1154 passed, 220 deselected, 1 warning`). The allowed failure `test_s05_ac3_seed42_no_freeze_mismatch` does not occur yet because P01b's variant stage has not landed.

## Protected files (plan "Not edited")
`git diff --name-only 358b651 -- eval/golden_hand.jsonl tests/unit/eval/test_golden_pin.py tests/unit/eval/test_golden_seed42.py tests/unit/eval/conftest.py src/contact_search/domain/metrics.py src/contact_search/bootstrap pyproject.toml uv.lock`: empty. All unchanged.

## Orphaned changes
Changed or untracked files since 358b651:
- P05b owned: `src/contact_search/eval/{golden,report,runner}.py`, `tests/unit/eval/test_report.py`, `tests/unit/eval/test_slices.py`, `tests/eval/test_eval_e2e.py`.
- P01b owned (concurrent phase, not scope creep): `src/contact_search/synth/batches.py`, `src/contact_search/synth/invariants.py`, `tests/unit/synth/baseline_seed42.json`, `tests/unit/synth/capture_baseline.py`, `tests/unit/synth/test_shared_place.py`.
- Wave union item named by the caller: `plans/PLAN-SPEC-01-shared-place.md`.
- For information, not attributed to any implementer: `specs/SPEC-01-synthetic-data.md`, `specs/SPEC-05-evaluation.md`. Both were modified at 17:17, before the plan was written (17:29) and before any source edit (17:30 onwards). They contain Decisions S01-Q14 and S05-Q14 and S05-AC-29, which the plan cites as its input. These are spec-step outputs, not implementer scope creep, and P05b did not make them.

No implementer change outside the wave's owned paths.

## Verdict

**PASS**

Every P05b task is implemented; every claimed criterion (S05-AC-14, -15, -18, -20, -21, -29) has collected, passing hermetic tests; ruff, ruff format, mypy and lint-imports pass; no orphaned implementer changes. One item is not checkable and does not block: the eval-marked e2e test `test_s05_ac29_e2e_both_slices_measured`, which the plan defers until P01b lands and S05-Q15 is resolved.

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| none | | |
