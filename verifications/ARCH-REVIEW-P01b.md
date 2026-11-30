# ARCH-REVIEW P01b (code-review): `shared_place` descriptive variant

**Mode:** code-review, read-only. **BASE_SHA:** `358b651`.
**Plan:** `plans/PLAN-SPEC-01-shared-place.md`, phase P01b. It owns `src/contact_search/synth/**` and `tests/unit/synth/**`.

## Scope (changed or untracked files inside P01b's owned paths)

**Modified**
- `src/contact_search/synth/batches.py`
- `src/contact_search/synth/generate.py`
- `src/contact_search/synth/invariants.py`
- `src/contact_search/synth/lists.py`
- `src/contact_search/synth/model.py`
- `tests/unit/synth/support.py`
- `tests/unit/synth/test_artifacts.py`
- `tests/unit/synth/test_planted_cases.py`

**New**
- `src/contact_search/synth/plant_shared_place.py`
- `tests/unit/synth/test_shared_place.py`
- `tests/unit/synth/capture_baseline.py`
- `tests/unit/synth/seed42_check.py`
- `tests/unit/synth/baseline_seed42.json`

The other changed files belong to P05b or to specs and plans, so this review leaves them out: `src/contact_search/eval/*`, `tests/unit/eval/*`, `tests/eval/*`, `specs/*`, `plans/*` and `verifications/*`.

## Step 1: import contracts

`uv run lint-imports --no-cache` reports **10 kept, 0 broken**. It analyzed 126 files and 609 dependencies. Both synth contracts hold:
- ARCH-07a: `synth` imports no other `contact_search` package.
- ARCH-07b: only `bootstrap` imports `synth`.

`plant_shared_place.py` imports only `contact_search.synth.*` (`batches`, `cases`, `dates`, `geo`, `invariants`, `lists`, `warehouse`, `gazetteer`, `model`).

## Step 2: checks

**ARCH-07 (generator vs. oracle separation)**
- The generator shares `invariants.Index`, `AttributeProfile` and `covers` with synth's own checker. Sharing inside `synth` is allowed, and the plan's T2 asks for it.
- The tests recompute every expectation through the system side:
  - `support.Profiles` uses `adapters.gazetteer.Gazetteer.scan` and `lookup`;
  - `oracle.words` and `domain.geohash` cover words and geohash cells;
  - `support.KeyIndex` covers key linking.
- So the test oracle does not read back synth's own helpers.
- `support.system_gazetteer` uses `synth.gazetteer.to_document` only to serialise entries, the same way the writer does.

**Behaviour of the `_covers` refactor**
- The new `covers(profile_of(...))` gives the same results as the deleted inline `_covers`:
  - type, beds, feature and intent checks are unchanged;
  - places come from the global alias map, which matches the old per-entry alias scan whenever `alias_clash` is empty (S01-AC-7 enforces that).
- The disabled-variant baseline test pins this equivalence byte for byte.

**S01-AC-37 isolation**
- `apply_batch2` builds `reserved` and `excluded` only from non-variant cases.
- Its batch-2 candidate lists depend only on `tenant_id` and the excluded set, never on row content.
- `Ctx.listing_ids` depends only on keys.
- So overwriting free rows cannot change which rows batch 2 picks.
- `change_targets` reuses `apply_batch2` instead of copying its sampling logic.
- `generate_batch1` does not read `params.batch` (S01-AC-26).

**Baseline integrity**
- In `baseline_seed42.json`, the batch-1 artifact prefixes match the plan's Impact-survey values: contacts `308f951c304d7632`, gazetteer `f96d58207ca4056e`, users `bf820892c4341fb4`, manifest `b40ea7e0c5315b56`, and all six parquet prefixes. The file also records 66 planted cases and `planted_digest` `sha256:430d2703d130df72…`.
- `capture_baseline.py` refuses to overwrite an existing reference.

**Determinism (A.10, S01-AC-25)**
- All randomness comes from `sub_rng(seed, "shared_place:<tenant>")`.
- Candidate streets and contacts are sorted, and free keys are in key order.
- Sets are used only for membership tests, never iterated to make a choice.
- There is no `hash()`, and synth code has no `assert`.

**TEST-01 (hermetic tests)**
- `tests/unit/synth` has no `openai` or `langchain_openai` import and no Mongo client.
- The CLI tests use a scratch `HCS_DATA_DIR` in `tmp_path`. They `chdir` away from the repository, scrub `HCS_*` and force `HCS_MODEL_PROVIDER=fake`.

**SEC-LEAK**
- `SharedPlaceInfeasible`, `_Retry` and the new `Violation` details carry only the AC code, tenant id, case number, doc id and pattern letter. They never carry row text or tokens.
- `_assert_exit_1_unchanged` asserts that no user token appears in stdout or stderr.

**Owned paths and the do-not-touch list**
- P01b leaves `pyproject.toml`, `uv.lock`, `cli.py`, `tests/conftest.py`, `bootstrap/` and `eval/golden_hand.jsonl` unchanged (P7).
- `lists.py` only adds new tuples, so the existing `% len(...)` indexing is unaffected.
- `model.py` gains only the `SHARED_PLACE_VARIANT` constant.

**AC test presence**
- `uv run pytest --collect-only -q -p no:cacheprovider tests/unit/synth -k "s01_ac35 or s01_ac36 or s01_ac37 or s01_ac38"` collects 24 tests, with at least one for each AC.
- `capture_baseline.py` and `seed42_check.py` are not collected, as intended.

**Rules that do not apply to synth**
- SEC-P2, SEC-P3, SEC-UI, P1-LEX and SEC-INJ do not apply: `synth` has no scope, LLM, UI, query route or Mongo code.
- SEC-SECRET grep: no hits in the scoped files.

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| none | | | | | | |

## Verdict
PASS: no violations. Checked: code-review of P01b (the 13 scoped files above). Rules covered: ARCH-01..08 (lint-imports: 10 kept, 0 broken), ARCH-07 generator/oracle separation, TEST-01, SEC-LEAK, SEC-SECRET, P7 (reference data and golden file untouched), plus owned-path discipline and determinism.
