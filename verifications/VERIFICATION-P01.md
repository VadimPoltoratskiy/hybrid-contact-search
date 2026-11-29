# Verification: PLAN-SPEC-01 Synthetic warehouse, CRM, gazetteer and planted cases (iteration 2)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-01.md   **Phase(s):** P01   **BASE_SHA:** 1ca2c78e4c6cd0587a0be317351404ba254ddab4

## Summary

| Status | Count |
|---|---|
| Implemented | 8 (T1-T8) |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 1 (S01-AC-25 as a runtime invariant; it is covered by tests instead) |
| Orphaned changes | 0 |

Phase-wide: ruff check pass, ruff format --check pass (31 files), mypy pass (68 source files),
lint-imports pass (10 kept, 0 broken; ARCH-06, ARCH-07a and ARCH-07b KEPT).

Other gates run:
- `uv run pytest -q tests/unit/synth`: 83 passed in 15.28s (78 in iteration 1, plus 5 new tests).
- `uv run pytest -q -m "not integration and not eval"`: 655 passed, 143 deselected, 1 warning.
  The warning comes from `tests/unit/foundation/test_hermetic.py`, which is P00's
  expected socket-block test.
- Coverage loop `pytest --collect-only -q tests/unit/synth -k "s01_ac${K}_"` for K = 1..34. Every K
  has at least 1 collected test: 1:2, 2:1, 3:3, 4:3, 5:1, 6:1, 7:3, 8:3, 9:1, 10:1, 11:1, 12:2,
  13:5, 14:1, 15:1, 16:2, 17:1, 18:1, 19:1, 20:1, 21:2, 22:3, 23:1, 24:2, 25:2, 26:3, 27:4, 28:2,
  29:1, 30:20, 31:2, 32:2, 33:2, 34:1.
- DoD greps print nothing. They cover `hash(`, `date.today(`/`datetime.now(`/`utcnow(`, and
  `faker|tiktoken|secrets` imports in synth. They also cover `manifest.json` and
  `golden_hand.jsonl` in `bootstrap/synth.py`, and any `contact_search.*` import in synth other
  than `contact_search.synth.*`.
- DoD smoke: from a fresh cwd, `HCS_TODAY=2026-06-01 HCS_DATA_DIR=<scratch> uv run hcs synth --seed 42`
  exited 0 and printed the 9 summary lines (`planted_cases=66`, `corrupt=2 injection=2` per
  source). It wrote exactly the 10 artifacts and left no `.synth-tmp/`.
- `src/contact_search/synth/__init__.py` is 0 bytes.

## Iteration 1 gaps: re-check

| Gap | Status | Evidence |
|---|---|---|
| P01-T1: no `Agent` frozen dataclass | **Fixed** | `model.py:99-105` has `@dataclass(frozen=True) class Agent` with `agent_id, tenant_id, restricted`, and `Tenant.agents` (model.py:119-125) builds them. `grep -nE '^class (Params\|Tenant\|Agent\|...)'` now lists all 14 classes. |
| P01-T7: no S01-AC-27 runtime invariant | **Fixed** | `grep -oE '"S01-AC-[0-9]+"' invariants.py \| sort -u` now includes `S01-AC-27`. `_against_batch1` (invariants.py:935-972) compares the columns of each `resaved` and `noncontracted_only` row with batch 1, using `B2_ALLOWED_DIFF`. The signature is `check(ds, params, *, baseline=None)` (line 1022), so the plan's `check(ds, params)` call still works. `run()` passes the batch-1 baseline (generate.py:110-111). New tests: `test_s01_ac27_checker_flags_resaved_row_with_changed_column`, `test_s01_ac27_checker_flags_noncontracted_row_with_changed_text` and `test_s01_ac27_batch2_check_requires_batch1_baseline` (test_artifacts.py:222-241). All pass. |

## Per-task status

### P01-T1: Primitives: in-repo lists, seeded sub-streams, dates, own geohash
- **Status:** Implemented
- **Files:** `synth/model.py`, `synth/lists.py`, `synth/dates.py`, `synth/geo.py`,
  `tests/unit/synth/__init__.py`, `tests/unit/synth/oracle.py`, `tests/unit/synth/test_primitives.py`: all exist.
- **Criteria:**
  - All 14 frozen dataclasses are present, `Agent` included (model.py:92-369): PASS.
  - `sub_rng` (blake2b, digest_size=8), the lists, the dates (`timeframe_window`,
    `feasible_phrases`, batch windows) and the geo helpers: PASS. These are unchanged since
    iteration 1.
  - S01-AC-12 (geohash), S01-AC-13 (timeframe) and S01-AC-22 (lists): PASS.
- **Tests:** test command: 7 passed, 1 deselected.

### P01-T2: Gazetteer, tenants, agents, contacts and users
- **Status:** Implemented
- **Files:** `synth/gazetteer.py`, `synth/crm.py`, `synth/generate.py`, `tests/unit/synth/conftest.py`,
  `tests/unit/synth/test_crm_gazetteer.py`: all exist.
- **Criteria:** S01-AC-2, 5, 7 (structure), 8 (users) and 16 (CRM): PASS.
- **Tests:** test command: 6 passed.

### P01-T3: Background warehouse rows, key formats, canary and Arrow schemas
- **Status:** Implemented
- **Files:** `synth/schemas.py`, `synth/warehouse.py` and `tests/unit/synth/test_warehouse.py` exist.
- **Criteria:** S01-AC-3, 4, 6, 23, 24 (batch 1) and 28 (long documents): PASS.
- **Tests:** test command: 12 passed, 71 deselected.

### P01-T4: Planted query cases and their evidence rows
- **Status:** Implemented
- **Files:** `synth/cases.py`, `synth/plant_names.py`, `synth/plant_semantic.py` and
  `tests/unit/synth/test_planted_cases.py` exist.
- **Criteria:** S01-AC-7 (mentions), 9, 10, 11, 12, 13, 14, 15, 16 (cases), 18, 20, 22 (queries),
  33 and 34: PASS.
- **Tests:** test command: 25 passed, 58 deselected.

### P01-T5: Injection rows, cross-tenant and cross-agent rows, corrupt rows
- **Status:** Implemented
- **Files:** `synth/adversarial.py` and `tests/unit/synth/test_adversarial.py` exist.
- **Criteria:** S01-AC-17, 19, 21, 4 (corrupt part), 6 (exception) and 33 (injection rows): PASS.
- **Tests:** test command: 10 passed, 73 deselected.

### P01-T6: Batch 2 changes
- **Status:** Implemented
- **Files:** `synth/batches.py`, `tests/unit/synth/test_batches.py` and the `ds_b2` fixture exist.
- **Criteria:** S01-AC-24 (batch 2), 26, 27, 28 (shrunk), 29, 33 (batch 2) and 21 (batch 2): PASS.
- **Tests:** test command: 16 passed, 67 deselected.

### P01-T7: Invariant checker, rendering, manifest and digest, atomic writer
- **Status:** Implemented
- **Files:** `synth/invariants.py`, `synth/render.py`, `synth/writer.py`, `tests/unit/synth/test_artifacts.py`
  and the conftest fixtures exist.
- **Criteria:**
  - Runtime self-check for S01-AC-2..29, 33 and 34: PASS. Every code from S01-AC-2 to S01-AC-29
    is emitted except AC-25, plus AC-33 and AC-34. The module docstring (invariants.py:1-11)
    records why AC-25 is excluded.
  - Parquet options are fixed (zstd, level 3, row_group_size 4096, data_page_version 1.0), and
    the writer stages in `.synth-tmp`, fsyncs, uses `os.replace` and rolls back. Both PASS.
  - S01-AC-30, 31, 32, 25 (in-process), 3 (written files), 26 (files) and 27 (checker): tests PASS.
- **Tests:** test command: 32 passed, 51 deselected.

### P01-T8: `bootstrap/synth.py` entry point and CLI behaviour
- **Status:** Implemented
- **Files:** `src/contact_search/bootstrap/synth.py` and `tests/unit/synth/test_cli.py` exist.
- **Criteria:** S01-AC-1, 8 (no token printed), 25 (processes), 30 (exit codes), 31 (no db or
  model imports) and the today-unset edge case: PASS.
- **Tests:** test command: 13 passed.

## Orphaned changes
- None. `git diff --name-only $BASE_SHA` is empty: no tracked file changed, including
  `pyproject.toml`, `uv.lock` and `eval/`.
- Every untracked file falls inside the wave union (P01, P02a, P04a, P03 owned paths). The only
  exceptions are the `verifications/*.md` reports, which are workflow outputs.
- Informational, not P01's: P02a created `tests/fakes/ingest.py`. Its plan lists
  `tests/fakes/ingest/**`. P02a's verifier should judge this.

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |

Not checkable (does not block): S01-AC-25 is a cross-process property, so there is no in-dataset
invariant code for it. It is covered by `test_s01_ac25_render_is_deterministic` and
`test_s01_ac25_byte_identical_across_processes`, which both pass.
