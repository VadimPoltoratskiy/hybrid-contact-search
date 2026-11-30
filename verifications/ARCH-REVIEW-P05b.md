# ARCH-REVIEW: PLAN-SPEC-01-shared-place, phase P05b (code-review)

**Mode:** code-review. **BASE_SHA:** `358b651`.

**Scope:** files changed since BASE_SHA, plus untracked files, that fall inside the paths P05b owns:
- `src/contact_search/eval/golden.py` (modified)
- `src/contact_search/eval/runner.py` (modified)
- `src/contact_search/eval/report.py` (modified)
- `tests/unit/eval/test_report.py` (modified)
- `tests/unit/eval/test_slices.py` (new, untracked)
- `tests/eval/test_eval_e2e.py` (modified)

Not reviewed: the other changed files (`specs/*`, `src/contact_search/synth/*`, `tests/unit/synth/*`, `plans/*`). They belong to P01b or the planning step. None of the files P05b must not touch (`domain/metrics.py`, `bootstrap/eval.py`, `tests/unit/eval/conftest.py`, `test_golden_pin.py`, `test_golden_seed42.py`, `eval/golden_hand.jsonl`) is in the diff.

## Step 1: contracts

`uv run lint-imports --no-cache` kept all 10 contracts and broke none:
- ARCH-01 to ARCH-06
- ARCH-07a and ARCH-07b
- ARCH-08

The only new imports in `runner.py` come from inside the package:
- `collections.abc.Mapping`
- `SLICE_CLASS`, `SLICES` and `slice_labels` from `contact_search.eval.golden`
- `SliceCell` from `contact_search.eval.report`

## Step 2: invariants checked

**P7 and S05-AC-15 (gate and metrics stay frozen)**
- `domain/metrics.py` did not change.
- `_gate(cells, ...)` keeps its signature and reads only `cells`.
- `_FINGERPRINT_KEYS`, `derive_planted` and `planted_fingerprint` did not change. `slice_labels` reads only the optional `variant` value from the manifest. `test_s05_ac29_variant_leaves_planted_fingerprint_unchanged` confirms the fingerprint stays the same.

**Refactoring `_cells` into `_aggregate`**
- The new code computes the same things as the code it replaces: `measured` still requires `mode in modes and valid and cls not in short_classes and bool(scored)` and all three metric lists at full length.
- `n`, the metrics, `degraded`, `errors` and `repeated_ids` are computed the same way as before.
- `_slices` uses the same preconditions, with `SLICE_CLASS` as the class.

**S05-AC-21 and SEC-LEAK (nothing sensitive in the output)**
- Each slice entry holds only a label, a class, a mode and numeric fields.
- No query text, tokens, search ids or exception text reach the slice entries or the stdout slice table.

**TEST-01 (hermetic unit tests)**
- The new and changed unit tests have no `openai`, `langchain_openai` or `MongoClient` imports.
- `test_slices.py` uses the `kit` and `dataset` fixtures and `StubSearch`.
- `tests/eval/test_eval_e2e.py` keeps `pytestmark = pytest.mark.eval`, so the new e2e test is correctly gated.

**AC coverage**
`uv run pytest --collect-only -q -p no:cacheprovider -k s05_ac29` collected 13 tests:
- 2 in `test_report.py`
- 10 in `test_slices.py`
- 1 in `tests/eval/test_eval_e2e.py`

Every test named in P05b-T3 is present.

**Not applicable to this change:** SEC-P2, SEC-P3, SEC-UI, P1-LEX and SEC-INJ. The diff does not touch the store, the pipelines, the LLM, the UI or the API.

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| - | - | - | - | No violations found. | - | - |

## Verdict
PASS: no violations. Checked:
- **Mode:** code-review for P05b.
- **Files:** `src/contact_search/eval/{golden,runner,report}.py`, `tests/unit/eval/{test_report,test_slices}.py` and `tests/eval/test_eval_e2e.py`.
- **Rules:** ARCH-01 to ARCH-08 (lint-imports), TEST-01, P7 and S05-AC-15 (gate and fingerprint unchanged), and SEC-LEAK and S05-AC-21 (no text or tokens in the slices).

