# Verification: PLAN-SPEC-01-shared-place, phase P01b (synth `shared_place` variant) (iteration 1)

**Date:** 2026-11-30   **Plan:** plans/PLAN-SPEC-01-shared-place.md   **Phase(s):** P01b   **BASE_SHA:** 358b651

## Summary

| Status | Count |
|---|---|
| Implemented | 6 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 |
| Orphaned changes | 0 |

Phase-wide: ruff check pass (`src/contact_search/synth tests/unit/synth`: All checks passed),
ruff format --check pass (34 files already formatted), mypy pass (84 source files, no issues),
lint-imports pass (10 kept, 0 broken; ARCH-07a/07b KEPT).

Hermetic suite `uv run pytest -q -m "not integration and not eval"`: 1180 passed, 1 failed, 220
deselected. The one failure is the plan's single allowed failure
`tests/unit/eval/test_golden_seed42.py::test_s05_ac3_seed42_no_freeze_mismatch` (Open questions #1,
S05-Q15): `Mismatch(item='planted_sha256', golden='81ffcefe…ec02ad', actual='78573ee3…e5e4d922')`.
Not re-pinned (`git diff 358b651 -- eval/golden_hand.jsonl tests/unit/eval/test_golden_pin.py`: empty).

## Per-task status

### P01b-T1: Record the pre-variant reference data
- **Status:** Implemented
- **Files:** `tests/unit/synth/capture_baseline.py`: exists (mtime 17:30:19);
  `tests/unit/synth/baseline_seed42.json`: exists (252 512 bytes, mtime 17:30:23, before the first
  `src/contact_search/synth` edit at 17:36:31); `tests/unit/synth/test_shared_place.py`: exists
- **Criteria:**
  - Baseline artifact hashes start with the Impact-survey prefixes: PASS. Evidence: batch 1
    contacts `308f951c304d7632`, gazetteer `f96d58207ca4056e`, users `bf820892c4341fb4`, manifest
    `b40ea7e0c5315b56`, call_summaries `94034d5155b087b4`, crm_activity `82424b21f72ee826`,
    email_log `1f8136969ade9312`, listing_descriptions `d4ade1433496778d`, open_house_signins
    `fea93089ae84361e`, showing_notes `c74bfa82980ecc49`; batch 2 manifest `4296f8812c908558`,
    call_summaries `0027132af76f6245`, crm_activity `477731abcd680b83`, email_log
    `06d9b58dc23fb809`, listing_descriptions `e3f31ad0e6801b59`, open_house_signins
    `daee58cf33ce85a2`, showing_notes `b79df6b35490812c`. All match.
  - File holds `artifacts`, `rows`, `planted_cases`, `manifest_other`, `row_counts`,
    `planted_digest` per batch: PASS (keys listed; 66 cases each, `planted_digest`
    `sha256:430d2703d130df72…`, 2460 / 2486 rows).
  - Refuses to overwrite: PASS (`refusing to overwrite baseline_seed42.json`).
- **Tests:** `-k s01_ac37_baseline` collected 2; test command: pass (`2 passed, 23 deselected`).

### P01b-T2: Batch-2 isolation and one shared attribute definition
- **Status:** Implemented
- **Files:** `src/contact_search/synth/batches.py`, `src/contact_search/synth/invariants.py`: exist
- **Criteria:**
  - `apply_batch2` computes reserved/excluded from non-variant cases: PASS. Evidence:
    `batches.py:91 earlier = [c for c in ds.planted_cases if c.variant != SHARED_PLACE_VARIANT]`,
    `:92 reserved = …`, `:94 excluded = _listed_doc_ids(ds, earlier) | …`
  - `change_targets(ds, params) -> frozenset[str]`: PASS. `batches.py:72`
  - `AttributeProfile`, `Index` (+ `_Index = Index`), `profile_of`, `has_type`, `has_beds`,
    `has_feature`, `has_intent`, `names_place`, `covers`: PASS. `invariants.py:260, 274, 384,
    387, 391, 395, 399, 403, 407, 411`; `_covers` delegates to `covers` (`invariants.py:699-700`).
  - Baseline still byte-identical and `change_targets` equals batch-2 non-new targets: PASS
    (`test_s01_ac37_baseline_matches_current_generator[batch1|batch2]`,
    `test_s01_ac37_change_targets_match_batch2_manifest` pass).
- **Tests:** `uv run pytest -q tests/unit/synth`: pass (`115 passed in 39.63s`).

### P01b-T3: The `shared_place` stage
- **Status:** Implemented
- **Files:** `src/contact_search/synth/plant_shared_place.py`: exists (new);
  `lists.py`, `generate.py`, `model.py`: modified
- **Criteria:**
  - New tuples only in `lists.py` (no appends to existing tuples): PASS. Diff adds only
    `SHARED_DISTRACTOR_NOTE_TEMPLATES` (:252), `SHARED_DISTRACTOR_CRM_NOTES` (:260),
    `SHARED_PLACE_QUERY_TEMPLATES` (:291); no removed lines.
  - `model.py` constant only: PASS (diff adds `SHARED_PLACE_VARIANT: Final = "shared_place"` only).
  - Stage with own stream `sub_rng(seed, "shared_place:<tenant>")`: PASS
    (`plant_shared_place.py:43 STREAM_LABEL = "shared_place"`, `:608 sub_rng(b.params.seed,
    f"{STREAM_LABEL}:{tenant_id}")`; no other synth module uses the label).
  - `SharedPlaceInfeasible(code, detail)`, seams `free_rows`, `neighbour_streets`,
    `draw_batch1_updated_at`, `feasible_phrases`, `make_case`, `_verify`, `build`: PASS
    (`plant_shared_place.py:53, 76, 136, 255, 530, 564, 581, 641`).
  - `generate_batch1` calls `change_targets` then `build` after `plant_coarse_evidence`, maps
    `SharedPlaceInfeasible` to `SynthInvariantError([Violation("S01-AC-38", …)])`: PASS (diff of
    `generate.py`).
  - `hcs synth --seed 42` prints `planted_cases=78`: PASS (scratch run, batch 1 and batch 2:
    `planted_cases=78 planted_digest=sha256:d8325131…e9b2b4`).
  - `synth/__init__.py` empty: PASS (0 bytes). `bootstrap/**`, `render.py`, `writer.py`,
    `schemas.py` unchanged: PASS (`git diff --name-only 358b651 -- …`: empty).
  - No `assert` in `synth/**`: PASS (grep `^\s*assert ` in src/contact_search/synth: no match).
- **Tests:** test command `-k "s01_ac35 or s01_ac36 or s01_ac37 or s01_ac38 or s01_ac30"`: pass
  (`48 passed, 67 deselected`).

### P01b-T4: Runtime invariants for the variant
- **Status:** Implemented
- **Files:** `src/contact_search/synth/invariants.py`, `tests/unit/synth/test_artifacts.py`: exist
- **Criteria:**
  - `_ac9` shared-place count (6 per tenant) and non-variant minimum: PASS (`invariants.py:580-589`,
    `SHARED_PLACE_CASES: Final = 6` at :62).
  - `_ac13` window when `timeframe_phrase` is a string: PASS (`invariants.py:717
    if case.variant == "timeframe" or isinstance(phrase, str)`).
  - `_ac35`, `_ac36`, `_ac37` exist and are registered in `check` in AC order after `_ac34`: PASS
    (`invariants.py:1123, 1160, 1210`; `check` list ends `_ac34, _ac35, _ac36, _ac37`).
  - Docstring range "S01-AC-2..29 and 33..37": PASS (`invariants.py:1`).
  - `MUTATIONS` entries for S01-AC-35/36/37 selecting by variant: PASS (`test_artifacts.py:198,
    204, 258-260`).
- **Tests:** `-k s01_ac30` in test_artifacts collected 17 (incl.
  `test_s01_ac30_invariants_detect_each_seeded_defect[S01-AC-35|36|37]`); test command: pass
  (`17 passed, 10 deselected`).

### P01b-T5: Hermetic tests for the variant
- **Status:** Implemented
- **Files:** `tests/unit/synth/test_shared_place.py`, `tests/unit/synth/test_planted_cases.py`,
  `tests/unit/synth/support.py`: exist / modified
- **Criteria (named tests present):** PASS.
  `test_s01_ac9_case_counts_and_fields` (both files), `test_s01_ac35_six_cases_per_tenant_and_place_rules`,
  `test_s01_ac35_unique_only_at_full_combination`, `test_s01_ac35_place_alone_is_not_unique`,
  `test_s01_ac35_timeframe_evidence_in_window`, `test_s01_ac36_distractor_patterns`,
  `test_s01_ac37_byte_identity_except_additions_batch1` / `_batch2` (two functions instead of one
  parametrized test; same coverage), `test_s01_ac37_variant_stream_is_isolated`,
  `test_s01_ac37_batch2_never_touches_variant_rows`,
  `test_s01_ac37_deterministic_across_seeds[42|43|7]`,
  `test_s01_ac38_no_free_rows_exits_1_and_keeps_previous_set`,
  `test_s01_ac38_no_neighbour_street_exits_1_and_keeps_previous_set` (plus extras:
  `test_s01_ac35_expected_evidence_is_the_targets_own`, `test_s01_ac37_retry_restores_every_row`,
  `test_s01_ac38_infeasible_variant_names_the_invariant[…]`).
- **Tests:** collected in tests/unit/synth: `s01_ac9` 2, `s01_ac13` 5, `s01_ac25` 2, `s01_ac35` 5,
  `s01_ac36` 1, `s01_ac37` 14, `s01_ac38` 4 (also `s01_ac30` 24, `s01_ac32` 2, `s01_ac33` 2,
  `s01_ac34` 1). Test command: pass (`33 passed, 82 deselected`).

### P01b-T6: Seed-42 scratch synth and full regression
- **Status:** Implemented
- **Files:** `tests/unit/synth/seed42_check.py`: exists; `test_s01_ac37_cli_seed42_scratch_run[batch1|batch2]`
  and `test_s01_ac37_seed42_check_rejects_a_changed_reference_case` collected in test_shared_place.py
- **Criteria:**
  - Scratch run batch 1 (scratchpad `HCS_DATA_DIR`, run from the scratch dir): `planted_cases=78`;
    `seed42_check.py` prints `planted_fingerprint=78573ee3ab2fefcf…e5e4d922`, `seed42_check ok`,
    exit 0: PASS.
  - Scratch run batch 2: `planted_cases=78`, `seed42_check ok`, exit 0: PASS.
  - Hermetic suite passes except the single allowed failure: PASS (1180 passed, 1 failed =
    `test_s05_ac3_seed42_no_freeze_mismatch`, fingerprint mismatch as predicted).
  - Repository `data/` not written: PASS (`git diff --name-only 358b651 -- data`: empty).
- **Tests:** `uv run pytest -q tests/unit/synth`: pass (`115 passed`).

## Orphaned changes

None attributable to P01b. Every implementer change since 358b651 is inside
`src/contact_search/synth/**` or `tests/unit/synth/**` (P01b) or `src/contact_search/eval/**`,
`tests/unit/eval/**`, `tests/eval/**` (P05b, concurrent).

Other paths changed, listed for completeness and not counted as orphaned: they are SDD workflow
artifacts, not implementer output.
- `specs/SPEC-01-synthetic-data.md`, `specs/SPEC-05-evaluation.md`: the Decision S01-Q14 /
  S05-Q14 spec amendment the plan cites (diff adds 43 lines naming S01-AC-35..38, S05-AC-29,
  S01-Q14, S05-Q14). Modified 17:17, before the plan (17:29) and before the T1 baseline capture
  (17:30), so the spec step wrote them, not the P01b implementer.
- `plans/PLAN-SPEC-01-shared-place.md`: the plan itself (in the given union).
- `verifications/ARCH-REVIEW-P05b.md`, `verifications/VERIFICATION-P05b.md`: the sibling phase's
  verification reports.

No change to `pyproject.toml`, `uv.lock`, `eval/golden_hand.jsonl`, `tests/unit/eval/test_golden_pin.py`,
`src/contact_search/domain/metrics.py` or `bootstrap/**` (`git diff --name-only`: empty).

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |

Note (not a gap, plan-sanctioned): `tests/unit/eval/test_golden_seed42.py::test_s05_ac3_seed42_no_freeze_mismatch`
fails until the user resolves Open questions #1 (S05-Q15). New seed-42 planted fingerprint for that
decision: `78573ee3ab2fefcff319754212c90a196c614127a6ac1aa3b57b9bafe5e4d922`. While it fails, the
commit gate's hermetic suite blocks, and `hcs eval` exits 3.
