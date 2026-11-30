# ARCH-REVIEW SPEC-03 (P03d, Atlas edge cases): code-review

**Mode:** code-review. **BASE_SHA:** `4d3bff3`. **Plan:** `plans/PLAN-SPEC-03-atlas-edges.md`, phase P03d.

**Files in scope** (`git diff --name-only 4d3bff3` and untracked files, limited to P03d owned paths):
- `src/contact_search/adapters/mongo/indexes.py`
- `tests/integration/test_store_offline.py`
- `tests/integration/test_store_indexes.py`

Out of scope: `docs/adr/ADR-008-local-atlas.md` and `specs/SPEC-03-store-and-indexes.md`. The main session amended these before the phase, and the plan names them as ground truth. The untracked plan file is also out of scope.

## Step 1: contracts

`uv run lint-imports --no-cache`: **10 kept, 0 broken** (ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b and 08 all KEPT).

`indexes.py` imports only the following, so ARCH-04 and ARCH-06 hold:
- stdlib
- pymongo
- `contact_search.adapters.mongo.client`

It has no `config` import, and settings arrive as values (`dims`, `db_name`, `stuck_s`).

## Step 2: checks

**SEC-INJ / destructive-write safety**
- There are only two `drop_search_index` call sites:
  - `_guarded_drop` (indexes.py:643). Before dropping it checks three things:
    - the name is in `_MANAGED_NAMES` (otherwise `ValueError`);
    - a fresh `_list_index` re-read runs immediately before the drop;
    - the drop happens only if that re-read shows the same `id` and `_is_stale` (`DOES_NOT_EXIST`/`DELETING`).
  - The existing S03-Q10 vector drop-recreate on a live, probe-confirmed entry (indexes.py:711).
- Only code 27 is swallowed. Other codes propagate.
- A missing or non-string `id` never starts the stuck clock (indexes.py:730-731).
- `dropped_ids` limits drops to one per tracked id.

**Probe read-only**
- `probe_index_live` sends a single `explain` with `verbosity="queryPlanner"` of a `$search exists tenant_id + $limit 1` or `$vectorSearch numCandidates 1 / limit 1` pipeline. It returns no documents.
- The vector probe uses the **listed** `numDimensions` with a non-zero unit vector.
- It catches only `OperationFailure`. Network errors propagate.

**SEC-LEAK**
- The explain reply is never logged, printed or put into an exception.
- New `IndexNotReady` messages carry only fixed strings (`_NOT_SERVED`, `_STILL_LISTED`, `_DROP_ISSUED`/`_NO_DROP`) plus the index name and listed status.
- `wait_ready` keeps the existing `_short(message)` truncation.

**SEC-SECRET**
- The secret grep over the three files finds nothing.

**D14 / S03-AC-6**
- The dimension check runs before any write, and only when the vector entry is classified `live` (probe-confirmed or a non-READY status). A ghost or stale entry is never dimension-checked.

**SEC-P2, SEC-P3, SEC-UI, P1-LEX**
- Not touched by this change. There are no changes to ports, query, api or static UI.

**TEST-01 / test hygiene**
- `test_store_offline.py` uses `FakeClock`, `ScriptedCollection`, `_ScriptedDatabase` and `ClockedCollection`.
  - It has no `AsyncMongoClient`, socket or `asyncio.sleep(` (grep finds nothing).
  - It carries `pytestmark = pytest.mark.integration`, per the plan's Open question 4.
- `test_store_indexes.py`:
  - It carries `pytestmark = pytest.mark.integration`.
  - It drops only the fixture's `hcs_test_<hex>` scratch database.
  - The extra database in the S03-AC-31 test comes from `atlas_db_name()`, which is dropped at teardown (tests/conftest.py:246-255).
  - The `asyncio.sleep(_DROP_POLL_S)` calls are the allowed 0.02 s observation polls.

**AC coverage**
- `uv run pytest --collect-only -q -p no:cacheprovider -m integration ... -k "s03_ac29 or s03_ac30 or s03_ac31 or s03_ac32 or s03_ac33"` collects 48 tests. Each of S03-AC-29..33 has named `test_s03_acNN_*` tests: offline for all five, and atlas-local for 29..32 (S03-AC-33 is tested offline only, per Open question 6).

**Cleanup**
- `_GONE_STALE` is removed. `ApplyStatus`, the result order, `IndexNotReady` and `DimensionMismatch` are unchanged. `wait_ready` gains no positional parameters, so existing callers still work.

## Findings

None.

**Note (not a finding):** a second index's deadline is anchored at its initial listing read, as S03-AC-33 and the plan require. In a narrow case its first loop iteration can raise on that initial listing without a fresh re-read: the first index finishes at almost exactly 120 s. This is spec-conformant and very unlikely, so it is not reported.

## Verdict
PASS: no violations. Checked: code-review of P03d owned paths since 4d3bff3 (`adapters/mongo/indexes.py`, `tests/integration/test_store_offline.py`, `tests/integration/test_store_indexes.py`). Rule IDs covered: ARCH-01..08 (lint-imports), TEST-01, SEC-INJ (guarded drop, managed-name check, code 27 only), SEC-LEAK, SEC-SECRET, D14 ordering. Coverage of S03-AC-29..33 confirmed by collect-only. SEC-P2, SEC-P3, SEC-UI and P1-LEX are not affected by this change.
