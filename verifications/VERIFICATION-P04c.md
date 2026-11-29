# Verification: PLAN-SPEC-04-fusion, fusion set semantics for a place-only lexical list (iteration 1)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-04-fusion.md   **Phase(s):** P04c   **BASE_SHA:** 7c1413063c271f636bda322b47ff26c659250bcd

## Summary

| Status | Count |
|---|---|
| Implemented | 3 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 |
| Orphaned changes (attributable to this wave) | 0 |

Phase-wide: ruff check pass (`All checks passed!`), ruff format --check pass (`5 files already formatted`), mypy pass (`Success: no issues found in 82 source files`), lint-imports pass (`Contracts: 10 kept, 0 broken.`). Hermetic suite `-m "not integration and not eval"`: `967 passed, 216 deselected`. Docker atlas-local up (healthy).

## Per-task status

### P04c-T1: Pure fusion-mode choice and set-aware RRF (domain)
- **Status:** Implemented
- **Files:** `src/contact_search/domain/fusion.py`: exists (modified); `tests/unit/query/test_fusion.py`: exists (modified)
- **Criteria:**
  - `type LexicalFusion = Literal["positional", "set", "ignored"]`: PASS. Evidence: diff line `+type LexicalFusion = Literal["positional", "set", "ignored"]`
  - `has_content_beyond_place`, `is_place_only_lexical`, `choose_lexical_fusion(parsed, lexical)`: PASS. Evidence: `def has_content_beyond_place(parsed: ParsedQuery) -> bool`, `def is_place_only_lexical(lexical: LexicalQuery | None) -> bool`, `def choose_lexical_fusion(parsed: ParsedQuery, lexical: LexicalQuery | None) -> LexicalFusion`
  - `rrf(..., lexical_fusion: LexicalFusion = "positional")` with set/ignored semantics, positional ranks reported: PASS. Evidence: `candidates = set(sem_rank) if lexical_fusion == "ignored" else ...`; `score += 1 / (k + (1 if lexical_fusion == "set" else lr))`
  - Domain imports only `contact_search.domain.models` + stdlib (ARCH-01): PASS (lint-imports 10 kept)
  - S04-AC-47 (`test_s04_ac47_ignored_lexical_worked_example`, `test_s04_ac47_ignored_cap_fills_with_semantic`): PASS
  - S04-AC-48 (`test_s04_ac48_set_lexical_worked_example`, `test_s04_ac48_k_changes_scores`): PASS
  - S04-AC-49 / S04-AC-24 (`test_s04_ac49_positional_default_unchanged[False|True]`, `_content_predicate_fields` x7, `_place_only_predicate` x7, `_choose_mode_matrix` x5, `_choice_reads_parse_and_clauses_only`): PASS
- **Tests:** `-k "test_s04_ac47_ or test_s04_ac48_ or test_s04_ac49_"` collected 26 in test_fusion.py; test command `uv run pytest -q tests/unit/query/test_fusion.py -k "test_ac06_ or test_s04_ac24_ or test_s04_ac47_ or test_s04_ac48_ or test_s04_ac49_"`: pass (`30 passed, 5 deselected`)

### P04c-T2: Hybrid call site and service-level tests
- **Status:** Implemented
- **Files:** `src/contact_search/query/service.py`: exists (modified; diff confined to the `domain.fusion` import, `_fuse` signature and the `_hybrid` call site); `tests/unit/query/test_service_hybrid.py`: exists (modified)
- **Criteria:**
  - `_hybrid` passes `choose_lexical_fusion(outcome.parsed, outcome.lexical_spec)`: PASS. Evidence: `lexical_fusion=choose_lexical_fusion(outcome.parsed, outcome.lexical_spec),`
  - `_fuse(..., *, lexical_fusion: LexicalFusion = "positional")` forwards to `rrf`: PASS. Evidence: `lexical_fusion=lexical_fusion,` in the `rrf(` call
  - `_baseline`, `_degraded`, `_semantic_only` untouched: PASS (no hunks in diff for them)
  - S04-AC-47 `test_s04_ac47_content_drops_geo_list` parametrised over features/type/beds/intent/timeframe (5), asserts one `lexical_search` call: PASS
  - S04-AC-48 `test_s04_ac48_place_only_set`: PASS
  - S04-AC-49 `test_s04_ac49_name_fragment_positional`, `_dropped_content_is_place_only`, `_baseline_and_flag_off_unchanged`, `_choice_spy_receives_parse_and_clauses`: PASS
  - S04-AC-45 regression `test_s04_ac45_same_input_same_response`: PASS (included in test command)
  - `tests/fakes/search/**` not edited: PASS (not in `git diff --name-only`)
- **Tests:** 10 new ids collected in test_service_hybrid.py; test command `uv run pytest -q tests/unit/query -k "test_s04_ac45_ or test_s04_ac46_ or test_s04_ac47_ or test_s04_ac48_ or test_s04_ac49_ or test_ac06_ or test_s04_ac24_"`: pass (`43 passed, 161 deselected`)

### P04c-T3: Integration expectation update, planted run and eval gate
- **Status:** Implemented
- **Files:** `tests/integration/test_search_end_to_end.py`: exists (modified)
- **Criteria:**
  - `FUSION: dict[str, LexicalFusion]` oracle covering every query; `QUERIES` extended with `"Dana Pedersen house with a pool near Lakeview Drive"` and `"who do we know near Lakeview Drive"`; per-mode exact `==` scores; `ignored` rows assert `semantic_rank`; rank-contiguity rules per mode; `choose_lexical_fusion` not imported: PASS. Evidence: diff `+FUSION: dict[str, LexicalFusion] = {`, `+from contact_search.domain.fusion import LexicalFusion` (only import)
  - AC-6 / S04-AC-47..49 integration + planted regression: PASS. `uv run pytest -q -m integration tests/integration/test_search_end_to_end.py tests/integration/test_search_planted.py`: `10 passed in 5.65s`
  - Full integration suite: PASS. `uv run pytest -q -m integration`: `209 passed, 974 deselected, 1 warning`
  - S04-AC-49 eval gate (fake, `hcs_fake`, `HCS_TODAY=2026-06-01`, `--out $TMPDIR/eval_report_p04c.json`): PASS. `gate PASS (12 rules)`, `exit 0 (success)`, safety `access_control 0/1008 explain 0/204 adversarial 0/72`; location_only hybrid `1.0000 | 0.6063 | 0.7022`, descriptive hybrid `1.0000 | 0.9129 | 0.9346` (equal to the planning values)
  - name/typo cells unchanged vs `data/eval_report.json`: PASS. Comparison command printed `name/typo unchanged`, exit 0. `data/eval_report.json` md5 unchanged before/after (`be5bfd6c2bd0c73c2fa3d3c22f95c33f`)
  - S05-AC-15 eval marker: PASS. `uv run pytest -q -m eval tests/eval`: `7 passed`
- **Tests:** all T3 test commands run as stated (TMPDIR set to the session scratchpad): pass

## Definition of done
All 10 DoD items checked and satisfied (ruff check, ruff format --check, lint-imports, mypy, hermetic suite, integration suite, eval gate + name/typo comparison, eval marker tests, collect-only lists S04-AC-47/48/49 tests in both test_fusion.py and test_service_hybrid.py, no file changed under `tests/fakes/**`, `data/**`, `eval/**`).

## Orphaned changes
`git diff --name-only 7c14130` plus untracked files, compared with the P04c owned paths (and `plans/PLAN-SPEC-04-fusion.md`, given in the wave union):

- `src/contact_search/domain/fusion.py`, `src/contact_search/query/service.py`, `tests/unit/query/test_fusion.py`, `tests/unit/query/test_service_hybrid.py`, `tests/integration/test_search_end_to_end.py`: owned by P04c.
- `plans/PLAN-SPEC-04-fusion.md` (untracked): in the wave union.
- `specs/SPEC-04-query-api.md` and `docs/adr/ADR-003-application-side-rrf.md` (modified): outside the P04c owned paths, but **not attributable to the implementer wave**. They are the spec/ADR amendment this plan takes as its input (plan header: "S04-AC-24 as amended, S04-AC-47..49 ... + docs/adr/ADR-003 'Amendment (2026-11-29)'"). File mtimes predate the plan and all implementation edits: SPEC-04 16:20:48, ADR-003 16:21:10, plan 16:30:37, first source edit (fusion.py) 16:31:53. At BASE_SHA the spec has 0 occurrences of `S04-AC-47` (now 14) and ADR-003 has 0 `Amendment`. Listed for the record; they need to go into the same checkpoint commit as P04c (or be committed first), but they are not P04c scope creep.
- No change to `pyproject.toml`, `uv.lock`, `eval/golden_hand.jsonl`, `data/manifest.json` or metric code.

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |

Notes (non-blocking): the OpenAI-provider gate re-run (plan Open question #4) and refreshing `data/eval_report.json` (Open question #3) are outside the DoD by design and remain open for the user.
