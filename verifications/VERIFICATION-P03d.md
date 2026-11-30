# Verification: PLAN-SPEC-03-atlas-edges, phase P03d, Atlas edge cases (iteration 1)

**Date:** 2026-11-30   **Plan:** plans/PLAN-SPEC-03-atlas-edges.md   **Phase(s):** P03d   **BASE_SHA:** 4d3bff3

## Summary

| Status | Count |
|---|---|
| Implemented | 3 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 2 (informational: S03-AC-33 has offline evidence only, by plan Open question 6; E2 stuck entry did not occur in this real-Atlas run, by plan Open question 5/7) |
| Orphaned changes | 0 |

Phase-wide: ruff check pass, ruff format --check pass, mypy pass, lint-imports pass (10 kept, 0 broken).
Docker atlas-local was up (`vector_rag_llm_search-atlas-1 Up 46 hours (healthy)`).

Definition of done, as run:
- `uv run ruff check <3 owned paths>`: `All checks passed!` (also `ruff check src tests`: pass)
- `uv run ruff format --check <3 owned paths>`: `3 files already formatted`
- `uv run lint-imports`: `Contracts: 10 kept, 0 broken.`
- `uv run mypy src`: `Success: no issues found in 85 source files`
- `uv run pytest -q -m "not integration and not eval"`: `1250 passed, 297 deselected, 1 warning` (the warning is the intentional socket-block test `tests/unit/foundation/test_hermetic.py::test_s00_ac9_tcp_blocked_for_unmarked_tests`)
- `uv run pytest -q -m integration tests/integration/test_store_offline.py`: `119 passed in 0.37s`
- T3 command (`-k "s03_ac28 or s03_ac29 or s03_ac30 or s03_ac31 or s03_ac32"` on `test_store_indexes.py`): `7 passed, 13 deselected in 30.77s`
- `uv run pytest -q -m integration` (full integration suite): `289 passed, 1258 deselected, 1 warning in 177.05s` (the warning is a pre-existing asyncio mark warning in `test_atlas_capabilities.py`)
- `--collect-only` for S03-AC-29..33 over both files: 65 collected (including s03_ac28), every AC 29..33 has tests
- `grep -n "asyncio.sleep(" tests/integration/test_store_offline.py`: no output (rc=1)

## Per-task status

### P03d-T1: Liveness probe, ghost/stale/stuck resolution loop and probe-confirmed wait in `indexes.py`
- **Status:** Implemented
- **Files:** `src/contact_search/adapters/mongo/indexes.py`: exists (modified, +309/-65 vs BASE_SHA)
- **Criteria:**
  - Constants: PASS. `73: STUCK_ENTRY_S: Final = 10.0`, `159: _INDEX_NOT_FOUND: Final = 27`, `160: _NOT_SERVED: Final = "listed READY but not served by the search engine"`, `161: _DROP_ISSUED`, `162: _NO_DROP`, `163: _MANAGED_NAMES: Final = frozenset(...)`. `_GONE_STALE` removed (no match in src/tests); `_GONE_AFTER_DROP` (156) and `_CREATE_RACE` (158) kept. The stale timeout reason is a named constant `157: _STILL_LISTED: Final = "stale search-index entry still listed"` (same text as the plan's inline string).
  - S03-AC-31 probe: PASS. `416: async def probe_index_live(coll, name, kind, listed) -> bool`; `$search` `exists tenant_id` + `{"$limit": 1}` (431-432); vector uses `vector_dims(listed.get("latestDefinition"))`, returns False for `None` or `< 1` (435-437); `queryVector [1.0] + [0.0] * (dims - 1)`, `numCandidates` 1, `limit` 1 (443-445); single `coll.database.command("explain", {...}, verbosity="queryPlanner")` (450-453); `except OperationFailure: return False` (455); `_has_lucene_metadata` (394) defensive. No print/log of the reply (grep for `print(`/`logging`/`logger`: no match).
  - `_probe_kind` (460) and `_classify` (473): PASS. Absent / stale / READY+queryable probe once / everything else live without probe (479-483).
  - S03-AC-29 `apply_indexes`: PASS. `observed_at` = `clock()` per read (784), classify once (786-787), D14 only when vector class is `live` (789), passes `(doc, state, observed_at)` plus `dims`, `db_name`, `stuck_s` to `_apply_one` (796-811); new keyword `stuck_s: float = STUCK_ENTRY_S` (762).
  - S03-AC-28/29/32/33 resolution loop `_apply_one` (650-751): PASS. Deadline anchored at first stale/ghost observation (726-727); same-id tracking, missing id never tracked (729-733); guarded drop at most once per id via `dropped_ids` (734-740); ghost resets tracking (742); timeout message `f"{reason} after {timeout_s:g}s; {drop_note}"` (745-749); create race second 68 / None re-read raise `_CREATE_RACE` (690-695); live branch keeps D14 refusal and S03-Q10 drop + `_wait_gone(_GONE_AFTER_DROP)` (698-724). Only injected `sleep`/`clock` used in the loop.
  - S03-AC-32 `_guarded_drop` (629-647): PASS. `ValueError` on unmanaged name (637-638); re-read immediately before drop, same id and `_is_stale` required (639-641); only code 27 swallowed (644-646).
  - S03-AC-30 `wait_ready` (823-864): PASS. One probe after a READY + queryable + desired-matching read (853-858); unconfirmed sets `message = _NOT_SERVED` (860) and timeout raises `IndexNotReady(name, status, message)` (863). Signature unchanged.
  - Docstrings: PASS. Module docstring lines 15-23, 32 cite S03-AC-29..S03-AC-33; `apply_indexes` docstring 766-776 updated.
- **Tests:** evidenced by T2 and T3 (below). Test command `uv run pytest -q -m integration tests/integration/test_store_offline.py`: `119 passed in 0.37s`.

### P03d-T2: Scripted-collection tests (no Docker)
- **Status:** Implemented
- **Files:** `tests/integration/test_store_offline.py`: exists (modified, +660 lines)
- **Criteria:**
  - Stub extensions: PASS. `_explain(lucene)` (76), `_ScriptedDatabase` (87), `ScriptedCollection` with `explains` default `[_explain(True)]` (113-117) and `probe_calls` (119), `database` property (122), `ClockedCollection(ScriptedCollection)` (152), `_listed(..., *, id: str = "abc")` (186-187).
  - S03-AC-28 still-listed test updated as planned: PASS. Asserts `"guarded drop issued" in info.value.message()`, `_writes(contacts) == [("drop", "contacts_search")]`, `_writes(chunks) == []`, `clock.now >= 120`. The only removed assertion vs BASE_SHA is `assert _writes(contacts, chunks) == []` (the planned update); other removed lines are the stub signatures that were extended.
  - All planned new tests present: PASS (collect-only list below).
- **Tests:** collected, offline file `-k s03_ac28..33`: 58 tests, including
  - S03-AC-29: `ghost_ready_then_does_not_exist_then_gone_creates_both`, `ghost_vec_other_dims_no_refusal`, `ghost_changed_definition_not_updated`, `live_ready_stable_unchanged_never_dropped`, `live_vec_other_dims_still_refused`, `ghost_never_leaves_raises_after_limit` (6)
  - S03-AC-30: `wait_ready_requires_probe_confirmation`, `wait_ready_ghost_times_out_not_served`, `wait_ready_probes_only_ready_matching_reads`, `wait_ready_vector_kind_from_listing` (4)
  - S03-AC-31: `probe_confirms_only_with_lucene_metadata` x6 params, `probe_command_shape_read_only`, `vector_probe_without_listed_dims_not_confirmed`, `network_error_propagates`, `at_most_one_probe_per_listing_read` (10)
  - S03-AC-32: `stuck_does_not_exist_guarded_drop_then_create`, `normal_stale_clears_before_threshold_no_drop`, `guard_reread_live_no_drop` x10 params (PENDING/BUILDING/READY/STALE/FAILED x same/new id), `guard_reread_other_stale_id_no_drop_restarts_clock`, `guard_reread_gone_creates_without_drop`, `drop_code_27_treated_as_gone`, `drop_other_code_propagates`, `entry_without_id_never_dropped`, `guarded_drop_refuses_unmanaged_name`, `ready_ghost_never_dropped` (19)
  - S03-AC-33: `stuck_after_drop_raises_with_drop_issued`, `limit_counted_from_first_observation`, `second_index_limit_from_its_first_read` (3)
  - Test command `uv run pytest -q -m integration tests/integration/test_store_offline.py -k "s03_ac28 or ... or s03_ac33"`: `58 passed, 61 deselected in 0.32s`. Whole file: `119 passed`.
  - `grep -n "asyncio.sleep(" tests/integration/test_store_offline.py`: no output.

### P03d-T3: Real atlas-local tests on scratch databases
- **Status:** Implemented
- **Files:** `tests/integration/test_store_indexes.py`: exists (modified, +195 lines)
- **Criteria:**
  - Helper `_probe_both` (470), `_REPEATS_GHOST = 6` (456), `_REPEATS_PENDING = 3` (459), observation repeats 8 (457), wait repeats 3 (458): PASS.
  - Tests 1-6 present (491, 516, 541, 571, 599, 628): PASS. Asserts `created` both and no `updateSearchIndex` (501-506), new ids differ and probe all True (510-512), every observed old-id READY ghost probe is False (534), wait + probe + `$search`/`$vectorSearch` run (550-568), probe True on live / False on missing, `["explain", "explain"]` only, < 1 s (583-596), drop during PENDING: `created` both, < `APPLY_WAIT_S`, at most one `dropSearchIndex` per collection (611-620), live never dropped: `unchanged` x3, no search-index commands, `explain` seen, same ids, < 5 s (634-640).
  - Test 7 (S03-AC-28 real test) kept; only its comment changed (the only removed lines vs BASE_SHA are two comment lines; new comment at 419 cites S03-AC-29): PASS.
- **Tests:** collected 7 with `-k "s03_ac28 or s03_ac29 or s03_ac30 or s03_ac31 or s03_ac32"`. Test command (`docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_indexes.py -k ...`): `7 passed, 13 deselected in 30.77s`. Timing logs from `-s`:
  - `S03-AC-29 explain before create per run: [False, False, False, False, False, True]` (a ghost/probe path was hit before create in 1 of 6 runs)
  - `S03-AC-29 ghost READY observations (all unconfirmed): 150`
  - `S03-AC-32 run 0..2: guarded drops {'contacts': 0, 'contact_chunks': 0}`, apply 1.34 s / 0.56 s / 0.56 s (E2 did not occur in this run; intermittent, see Not checkable)

## Not checkable (informational, does not block)
- S03-AC-33 on real Atlas: by plan Open question 6 it is evidenced offline only (3 offline tests pass).
- S03-AC-32 guarded drop on real Atlas: E2 is intermittent; in this run no guarded drop was issued in the 3 drop-during-PENDING repetitions, so the real-Atlas drop path was not exercised. The outcome assertions (`created` both, < 120 s, at most one drop) passed, and the drop logic is covered offline by 19 S03-AC-32 tests.

## Orphaned changes
- None.
- Changes outside the owned paths, all pre-existing and declared by the plan, not by P03d: `specs/SPEC-03-store-and-indexes.md` (mtime 22:40:08) and `docs/adr/ADR-008-local-atlas.md` (mtime 22:40:29) are the spec/ADR amendment the plan header names as ground truth ("amended in the working tree (uncommitted)"); both predate the plan file (22:47:46) and the implementation files (22:50-22:53). `plans/PLAN-SPEC-03-atlas-edges.md` (untracked) is the plan itself.
- No change to `pyproject.toml`, `uv.lock` or frozen eval data (`git diff --name-only 4d3bff3` lists only the 5 files above).

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |
