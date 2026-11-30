# PLAN-SPEC-03-atlas-edges: Ghost READY and stuck stale search-index entries in `hcs indexes apply` and the readiness wait
Spec: specs/SPEC-03-store-and-indexes.md (amendment of 2026-11-30: S03-AC-29..S03-AC-33,
Decisions S03-Q13, Contracts "Stale and ghost search-index entries", Diagrams "`hcs indexes
apply`, per managed search index" and "Ghost entry after a database drop", edge-case rows on
ghost, stuck and guard re-read, trust row "Search-index metadata from the server",
[NEEDS CLARIFICATION] 1 and 2). Evidence: docs/adr/ADR-008-local-atlas.md "Amendment
(2026-11-30)". Both files are amended in the working tree (uncommitted; `git status` shows them
modified); they are ground truth for P03d.
Phases: P03d
Execution mode: single
Depends-on phases: P03 and P03c (both landed; P03c, commit 4d3bff3, added the S03-AC-28 stale
path in `indexes.py` that this phase extends). No other phase is active.

## Goal
User request: "fix both Atlas edge cases".
1. **E1 ghost READY** (S03-AC-29..S03-AC-31): right after a database drop the listing can show
   the dropped index `READY` and `queryable` under its old id. Apply and the readiness wait must
   no longer trust a `READY` and `queryable` listing on its own. They confirm it with the
   read-only explain liveness probe (mongot `lucene` metadata). An unconfirmed entry takes the
   S03-AC-28 stale path: never `unchanged`, never updated, no dimension refusal, wait until gone,
   then `created`. The wait returns only after the probe confirms.
2. **E2 stuck** (S03-AC-32, S03-AC-33): a `DOES_NOT_EXIST` / `DELETING` entry that keeps the
   same id past the stuck-entry threshold is dropped by name, only if a re-read just before the
   drop still shows the same id with a stale status. Code 27 counts as already gone. Apply then
   waits until the name is gone and creates. The whole stale, ghost and stuck path of one index
   is bounded by 120 s from the first stale or ghost observation, and a timeout gives a clear
   error naming the index, its last status and whether a guarded drop was issued.

Signal choice: the computed task allowed a settle re-read only if no deterministic signal
existed. The spike found one (explain `lucene` metadata, 0 mismatches across about 60 live and
about 160 ghost or stale samples). SPEC-03 S03-Q13 and ADR-008 record that the settle re-read was
considered and rejected. This plan therefore uses the probe and adds no settle window (S03-AC-31).

## Phase P03d: Atlas edge cases (maintenance wave, single phase)
Owned paths:
- `src/contact_search/adapters/mongo/indexes.py`
- `tests/integration/test_store_offline.py` (scripted-collection tests that run without Docker
  and open no socket. The file is marked `integration` by file convention; see Open question 4.)
- `tests/integration/test_store_indexes.py` (real atlas-local tests on scratch databases)

All three are inside P03's BLUEPRINT ownership (`mongo/indexes`, "related integration tests" =
`tests/integration/test_store_*.py`). Concurrent phases in this wave: none.

Not touched, and why no change is needed:
- `src/contact_search/bootstrap/indexes.py`: `_run` already maps `IndexNotReady` to
  `error: <exc.message()>` with exit 1 (line 184), and `_wait_ready_all` calls `wait_ready`
  without a kind. The S03-AC-30 and S03-AC-33 messages therefore come from `IndexNotReady`
  fields set in `indexes.py`.
- `bootstrap/eval.py:87` and the integration fixtures (`test_store_wait.py`,
  `test_store_smoke.py`, `test_search_*`, `test_access_control.py`,
  `test_store_ingest_store.py`) call `wait_ready(coll, name, ...)`. The signature stays
  compatible (new keyword-only parameters only), so they gain the probe for free, at about
  8 to 21 ms per index.
- `ingest_store.py` / `read_vector_dims`: unchanged ([NEEDS CLARIFICATION] 2, Open question 2).

Verified facts (read 2026-11-30, `indexes.py` at 729 lines):
- `_list_index(coll, name)` returns `dict(doc)` for any status. `_is_stale` covers exactly
  `DOES_NOT_EXIST` and `DELETING`.
- `apply_indexes` lists both indexes, then runs the D14 check when `vec` is not stale, then
  calls `_apply_one` per index with the initial listing (`existing`).
- `_apply_one`: a stale entry goes to `_wait_gone(... reason=_GONE_STALE)` and then create. On
  create code 68 it re-reads; a re-read stale entry is waited out and created once more, and a
  second 68 raises `IndexNotReady(name, last_status, _CREATE_RACE)`. A live entry gives
  `definitions_match` → `unchanged`, otherwise search `update` or vector drop + `_wait_gone` +
  create. **Bug E1:** a ghost `READY` with an equal definition is reported `unchanged`.
  **Bug E2:** a stuck entry never leaves, so `_wait_gone` raises after 120 s.
- `wait_ready` returns on the first `READY` + `queryable` (+ `desired` match) read. **Bug E1:**
  it succeeds on a ghost.
- Spike probe (`atlas_spike/e1c.py`, `safety.py`, verified):
  `await db.command("explain", {"aggregate": <coll>, "pipeline": <p>, "cursor": {}}, verbosity="queryPlanner")`.
  The reply's `stages[0]` is a one-key dict whose value carries `explain.metadata.lucene` only
  when mongot serves the index. Pipelines: `[{"$search": {"index": "contacts_search", "exists":
  {"path": "tenant_id"}}}, {"$limit": 1}]` and `[{"$vectorSearch": {"index":
  "contact_chunks_vec", "path": "embedding", "queryVector": [1.0] + [0.0] * (n - 1),
  "numCandidates": 1, "limit": 1}}]`.
- Listing keys: `id`, `latestVersion`, `name`, `queryable`, `status`, `type` and
  `latestDefinition`. `type` is `"search"` or `"vectorSearch"`.
- `AsyncCollection.database` is the owning `AsyncDatabase`. `ScriptedCollection` (offline
  stub) has `name`, but neither `database` nor `aggregate`.

### P03d-T1: Liveness probe, ghost/stale/stuck resolution loop and probe-confirmed wait in `indexes.py`
- Action: in `src/contact_search/adapters/mongo/indexes.py`, which is adapter layer (ARCH-04):
  stdlib + pymongo + `domain` + mongo siblings only, no `config` import (ARCH-06), and settings
  arrive as values. Steps:
  1. **Constants** (fixed values, S03-Q8; not settings, no CLI flag):
     - `STUCK_ENTRY_S: Final = 10.0` (public, next to `APPLY_WAIT_S`; [NEEDS CLARIFICATION] 1
       default);
     - `_INDEX_NOT_FOUND: Final = 27`;
     - `_NOT_SERVED: Final = "listed READY but not served by the search engine"`;
     - `_DROP_ISSUED: Final = "guarded drop issued"` and `_NO_DROP: Final = "no guarded drop
       issued"`;
     - `_MANAGED_NAMES: Final = frozenset(name for _c, name, _k in MANAGED_SEARCH_INDEXES)`.
  2. **`async def probe_index_live(coll: Collection, name: str, kind: SearchKind, listed:
     Mapping[str, Any]) -> bool`** (public, S03-AC-31):
     - `search` uses the `$search` `exists tenant_id` pipeline plus `{"$limit": 1}`.
     - `vectorSearch` reads `n = vector_dims(listed.get("latestDefinition"))`. It uses the
       **listed** dims, not the configured `dims`, so a live index with other dims is still
       confirmed and then refused by D14. If `n` is `None` or `< 1`, it returns `False` without
       any command. Otherwise it uses the `$vectorSearch` pipeline above with `queryVector =
       [1.0] + [0.0] * (n - 1)` (never a zero vector: cosine), `numCandidates` 1 and `limit` 1.
     - One command only: `await coll.database.command("explain", {"aggregate": coll.name,
       "pipeline": pipeline, "cursor": {}}, verbosity="queryPlanner")`. It returns no documents
       and writes nothing.
     - `except OperationFailure: return False`. Network errors (`ConnectionFailure`,
       `ServerSelectionTimeoutError`, `AutoReconnect`) propagate exactly like every other command
       in apply (Open question 3).
     - `_has_lucene_metadata(reply: object) -> bool` is defensive and never raises. It returns
       `True` only when `reply["stages"]` is a list and some stage is a dict whose single value
       is a dict with `explain` → dict → `metadata` → dict containing the key `lucene`. Every
       other shape returns `False`.
     - Never log, print or copy the explain output into an exception (spec trust table: "never
       printed except the index name and status").
  3. **`_probe_kind(name: str, listed: Mapping[str, Any]) -> SearchKind | None`**: the listed
     `type` if it is `"search"` or `"vectorSearch"`, else the managed kind for `name` from
     `MANAGED_SEARCH_INDEXES`, else `None` (not confirmed).
  4. **Classification** with at most one probe per listing read (S03-AC-31):
     `async def _classify(coll, name, kind, doc) -> Literal["absent", "stale", "ghost", "live"]`.
     - `doc is None` gives `absent`.
     - `_is_stale(doc)` gives `stale`.
     - `status == "READY" and queryable is True` runs exactly one `probe_index_live` and gives
       `live` or `ghost`.
     - Anything else (`PENDING`, `BUILDING`, `STALE`, `FAILED`, missing status) gives `live`
       with no probe. This is today's behaviour (S03-Q12, and the spec: those statuses "keep
       the existing behaviour").
  5. **`apply_indexes`**:
     - Read both listings as today and record `observed_at = clock()` right after each read.
     - Classify both listings once.
     - Run the D14 check only when the vector class is `live` (so a `stale` or `ghost` vector
       entry never compares `numDimensions`; S03-AC-28, S03-AC-29). The check stays before
       any search-index write (S03-AC-6).
     - Pass `(doc, state, observed_at)` into `_apply_one`, so the initial listing is never
       probed twice.
     - New keyword `stuck_s: float = STUCK_ENTRY_S`, mirroring `timeout_s`. It is a function
       parameter for tests, not a setting.
     - Also pass `dims` and `db_name` through (see step 6, live re-read D14).
  6. **`_apply_one` becomes one bounded resolution loop** (replaces the `_wait_gone(...,
     _GONE_STALE)` call and the stale create-race branch):
     ```
     deadline = None (set to observed_at + timeout_s on the first stale/ghost observation)
     tracked_id, tracked_since = None, None    # same-id stale tracking (S03-AC-32)
     dropped = False; creates = 0; last_status = status of doc
     loop:
       absent -> creates += 1; if _create(...) -> return "created"
                 if creates >= 2 -> raise IndexNotReady(name, last_status or "MISSING", _CREATE_RACE)
                 re-read (new listing read -> classify, one probe) and continue
                 (a None re-read right after a 68 keeps today's IndexNotReady(name, "MISSING", _CREATE_RACE))
       live   -> (vector only) if vector_dims(latestDefinition) != dims -> raise DimensionMismatch
                 (never drop-recreate on a dims change, even when a re-read found a new live entry)
                 definitions_match -> "unchanged" | search update -> "updated" | vector drop +
                 _wait_gone(_GONE_AFTER_DROP) + create -> "updated"   (S03-Q10 path unchanged)
       stale/ghost ->
          deadline = deadline or observed_at + timeout_s
          if stale: if doc.id != tracked_id: tracked_id, tracked_since = doc.id, observed_at
                    elif not dropped and tracked_id is not None and now - tracked_since >= stuck_s:
                        dropped = await _guarded_drop(coll, name, tracked_id)   # see 7
          else (ghost): tracked_id = tracked_since = None   # a ghost phase never counts as stuck
          if clock() >= deadline -> raise IndexNotReady(name, last_status,
                 f"{_NOT_SERVED if ghost else 'stale search-index entry still listed'} after "
                 f"{timeout_s:g}s; {_DROP_ISSUED if dropped else _NO_DROP}")
          await sleep(min(poll_s, deadline - clock()))
          doc = await _list_index(...); observed_at = clock(); state = await _classify(...)
     ```
     Rules the loop must keep:
     - A create is sent only when the latest read shows the name absent. A create during a
       ghost or stuck window is a silent no-op on atlas-local and keeps the old id.
     - A `stale` or `ghost` entry is never `unchanged`, never updated, never dropped by the
       S03-Q10 path, and never dimension-checked.
     - The deadline is anchored at the first stale or ghost observation (S03-AC-33). For the
       second index this is its initial listing read in `apply_indexes`, so a long first index
       does not extend the second one's limit. The stuck clock of an id that was already stale
       at that read has been running since then too.
     - A re-read that is `live` (another apply recreated it, or a non-stale status) leaves the
       loop through the normal `live` branch ("RL other id or other status → L" in the spec
       diagram).
     - Status strings are compared exactly (upper case). A missing `id` never starts the stuck
       clock, so it is never dropped.
  7. **`async def _guarded_drop(coll, name, tracked_id) -> bool`** (S03-AC-32):
     - `if name not in _MANAGED_NAMES: raise ValueError(...)`.
     - `again = await _list_index(coll, name)` immediately before the drop. If `again` is
       `None` it returns `False` and the loop sees absent on its next read.
     - Drop only if `again.get("id") == tracked_id` and `_is_stale(again)`. Then `await
       coll.drop_search_index(name)` and catch `OperationFailure` with `code ==
       _INDEX_NOT_FOUND` as success (other codes propagate). Return `True`.
     - Otherwise return `False` with no drop. The guard re-read counts as a listing read; it
       must not run the probe (a stale status needs none). A `READY` re-read is classified on
       the loop's next read.
     - At most one guarded drop per tracked id per apply. A new stale id restarts the clock.
  8. **`wait_ready`** (S03-AC-30): after a read that is `READY`, `queryable` and matches
     `desired`, look up `kind = _probe_kind(name, doc)` and run exactly one
     `probe_index_live`.
     - Confirmed: return the elapsed time.
     - Not confirmed: keep `status = "READY"` and `message = _NOT_SERVED`, and keep polling.
       At the deadline raise `IndexNotReady(name, "READY", _NOT_SERVED)`, giving
       `contacts_search not queryable (last status READY): listed READY but not served by the
       search engine`, which matches the spec's example line.
     - No probe on reads that are not READY, not queryable or not matching `desired`.
     - `FAILED`, `MISSING` and the timeout behaviour stay as they are. Never creates or drops
       anything.
  9. Delete the `_GONE_STALE` constant if it becomes unused (keep `_GONE_AFTER_DROP` and
     `_CREATE_RACE`). Update the module docstring bullets for `apply_indexes` and
     `wait_ready`: probe-confirmed READY, ghost → stale path, guarded drop after
     `STUCK_ENTRY_S`, and the 120 s from first observation, citing S03-AC-29..S03-AC-33. Also
     update the `apply_indexes` docstring.
- Owned paths: `src/contact_search/adapters/mongo/indexes.py`
- Depends-on: none
- Skills: mongodb-atlas-search, python-architecture, security
- Acceptance: S03-AC-29, S03-AC-30, S03-AC-31, S03-AC-32 and S03-AC-33 (adapter behaviour;
  evidenced by T2 and T3). No regression in S03-AC-1..S03-AC-9, S03-AC-26..S03-AC-28: every
  existing `test_store_*` test stays green, except the one S03-AC-28 assertion that T2 updates
  on purpose.
- Test command: `uv run pytest -q -m integration tests/integration/test_store_offline.py`
- Known gotchas:
  - Use only the injected `sleep` and `clock` in every wait path. Offline tests drive a
    `FakeClock` to 120 s, so a wall-clock sleep would hang them.
  - `list_search_indexes` yields `Mapping[str, Any]`; keep the `dict()` wrap for strict mypy
    (INSIGHTS store, 2026-11-29). `coll.database.command(...)` is typed `dict[str, Any]`.
  - Never probe on a non-READY status or on a stale guard re-read. The probe runs at most once
    per listing read (S03-AC-31), and a fully live run adds no sleep (no settle window).
  - The probe must use the listed `numDimensions`. Configured dims would make the explain fail
    on a live index with other dims, and that index would then wrongly count as a ghost
    instead of raising `DimensionMismatch`.
  - Never `drop_search_index` an entry whose guard re-read is `PENDING`, `BUILDING`, `READY`,
    `STALE` or `FAILED`, or has another id. An unguarded drop removes a live index in under
    0.05 s (ADR-008 amendment, "Risk"). `STALE` is a live Atlas state, not "stale".
  - `dropSearchIndex` is not idempotent on the server (second drop: code 27). Catch only 27.
  - The S03-Q10 vector drop-recreate for a changed live definition keeps `_wait_gone` with its
    own 120 s. It does not use the guarded drop: that index is confirmed live and its
    definition differs on purpose.
  - Keep `ApplyStatus`, the `results` order (`contacts_search` first) and all exception types
    (`IndexNotReady`, `DimensionMismatch`) unchanged. Bootstrap depends on them.
  - SEC: explain output, server `message` text and URIs never reach an exception message
    beyond the index name, the status and the fixed reason strings.

### P03d-T2: Scripted-collection tests (no Docker): ghost, live, stuck, guard and time limits
- Action: in `tests/integration/test_store_offline.py`:
  1. **Extend the stubs** (keep `calls` assertions of existing tests valid):
     - `ScriptedCollection` gets an `explains: list[object]` script (default `[_explain(True)]`,
       popped like `listings`, last repeats; an `Exception` instance is raised instead of
       returned), a separate `probe_calls: list[dict[str, Any]]`, and a `database` property
       that returns a small `_ScriptedDatabase` whose `async def command(self, name, value,
       **kw)` appends `{"name": name, "value": value, **kw}` to the owning collection's
       `probe_calls` and serves the next `explains` item. Probe calls go **not** into `calls`,
       so `_writes()` and the exact `calls == [...]` assertions stay as they are.
     - `_explain(lucene: bool) -> dict` builds the spike reply shape, `{"stages":
       [{"$_internalSearchMongotRemote": {"explain": {"query": {...}, "metadata": {"lucene":
       {"totalSegments": 1, "totalDocs": 0}}}}}]}`, with `metadata: {}` and no `query` when
       `lucene` is False.
     - `ClockedCollection(ScriptedCollection)`: its listing is `schedule(now, dropped) ->
       list[doc]` driven by the shared `FakeClock`, and `drop_search_index` sets
       `self.dropped = True` (optionally raising a scripted `OperationFailure`). Use it for
       the threshold tests, so they do not depend on poll counts.
     - `_listed(..., id="abc")` gains an `id` keyword so tests can use old and new ids.
  2. **Update** `test_s03_ac28_still_listed_after_limit_raises`. With S03-AC-32 a same-id entry
     that stays `DOES_NOT_EXIST` is now dropped once after `STUCK_ENTRY_S`. Assert
     `_writes(contacts) == [("drop", "contacts_search")]` and no create, keep the
     `.index`, `.status == "DOES_NOT_EXIST"` and `clock.now >= 120` checks, and add `"guarded
     drop issued" in info.value.message()`. No other existing test changes. Run the whole
     file and confirm.
  3. **New tests** (each passes `sleep=clock.sleep, clock=clock`):
     - S03-AC-29
       - `test_s03_ac29_ghost_ready_then_does_not_exist_then_gone_creates_both`: both
         collections list `[READY old id]` (probe → no lucene), then `[DOES_NOT_EXIST old
         id]`, then `[]`. Result is `created` for both. Each collection gets exactly one
         `create` after the empty read and no `update` or `drop`. Total sleep < 120.
       - `test_s03_ac29_ghost_vec_other_dims_no_refusal`: ghost `READY` vector with
         `numDimensions` 256 under `dims=512` gives no `DimensionMismatch` and `created`.
       - `test_s03_ac29_ghost_changed_definition_not_updated`: ghost `READY` `contacts_search`
         with another definition gives no `update`, then `created` after it is gone.
       - `test_s03_ac29_live_ready_stable_unchanged_never_dropped`: `READY` listings confirmed
         by the probe give `["unchanged", "unchanged"]`, `_writes == []`, `clock.sleeps ==
         []` and exactly one probe per collection.
       - `test_s03_ac29_live_vec_other_dims_still_refused`: a confirmed live vector with 256
         dims under `dims=512` raises `DimensionMismatch` before any write, and its probe
         `queryVector` has length 256.
       - `test_s03_ac29_ghost_never_leaves_raises_after_limit`: a persistent ghost `READY`
         raises `IndexNotReady` with status `READY`. The message contains "not served by the
         search engine" and "no guarded drop issued". No create, update or drop;
         `clock.now >= 120`.
     - S03-AC-30
       - `test_s03_ac30_wait_ready_requires_probe_confirmation`: `READY` listings with probes
         `[False, False, True]` give `elapsed == 2.0` at `poll_s` 1 and three probes.
       - `test_s03_ac30_wait_ready_ghost_times_out_not_served`: a probe that never confirms
         raises `IndexNotReady(status="READY")` at 120 s with "not served by the search
         engine" in the message.
       - `test_s03_ac30_wait_ready_probes_only_ready_matching_reads`: `PENDING`, `BUILDING` and
         an old definition (with `desired`) give no probe call; only the matching READY read
         probes. Extend the S03-AC-7 offline scenario.
       - `test_s03_ac30_wait_ready_vector_kind_from_listing`: a `vectorSearch` listing gets the
         `$vectorSearch` probe with the listed dims, without any `kind` argument.
     - S03-AC-31
       - `test_s03_ac31_probe_confirms_only_with_lucene_metadata`, parametrized over explain
         replies:
         - lucene present → True;
         - `metadata: {}` → False;
         - no `explain` key → False;
         - no `stages` key → False;
         - `stages` not a list → False;
         - `OperationFailure(code=8)` raised → False.
       - `test_s03_ac31_probe_command_shape_read_only`: the only command name is `explain`,
         with `verbosity == "queryPlanner"` and `value["aggregate"]` equal to the collection
         name. The search pipeline is `$search` on `contacts_search` plus `{"$limit": 1}`. The
         vector pipeline has `limit` 1, `numCandidates` 1, a `queryVector` of the listed length
         and no zero vector. No `calls` entries are added.
       - `test_s03_ac31_vector_probe_without_listed_dims_not_confirmed`: a definition with no
         `numDimensions` gives False and no command sent.
       - `test_s03_ac31_network_error_propagates`: a probe raising `AutoReconnect` propagates
         from `apply_indexes`; it is not counted as live and not swallowed (Open question 3).
       - `test_s03_ac31_at_most_one_probe_per_listing_read`: in the ghost loop of the first
         S03-AC-29 test, `len(probe_calls)` is no more than the number of READY list reads per
         collection, and no probe follows a stale or guard re-read.
     - S03-AC-32
       - `test_s03_ac32_stuck_does_not_exist_guarded_drop_then_create` (`ClockedCollection`):
         same id `DOES_NOT_EXIST` until dropped, `[]` after. The drop comes at `clock.now >=
         STUCK_ENTRY_S`, and the call right before `("drop", name)` is `("list", name)`. There
         is exactly one drop, then `create`, then `created`, all well under 120 s.
       - `test_s03_ac32_normal_stale_clears_before_threshold_no_drop`: an entry stale for 1.5
         s then gone is never dropped.
       - `test_s03_ac32_guard_reread_live_no_drop`, parametrized over re-read `PENDING`,
         `BUILDING`, `READY` (confirmed), `STALE` and `FAILED`, same id and new id: no drop;
         the entry is classified live, giving `unchanged` for a matching definition.
       - `test_s03_ac32_guard_reread_other_stale_id_no_drop_restarts_clock`: the re-read shows
         `DOES_NOT_EXIST` with a new id, so no drop at that moment. If the new id stays, there
         is one drop about `STUCK_ENTRY_S` later, then `created`.
       - `test_s03_ac32_guard_reread_gone_creates_without_drop`.
       - `test_s03_ac32_drop_code_27_treated_as_gone`: drop raises `OperationFailure(code=27)`,
         then `[]`, then `created`.
       - `test_s03_ac32_drop_other_code_propagates`: drop raises code 8, which propagates and
         gives no create.
       - `test_s03_ac32_entry_without_id_never_dropped`: a stale entry with no `id` that never
         leaves times out at 120 s with "no guarded drop issued" and no drop.
       - `test_s03_ac32_guarded_drop_refuses_unmanaged_name`: `indexes._guarded_drop(coll,
         "other_index", "abc")` raises `ValueError` and records no drop.
       - `test_s03_ac32_ready_ghost_never_dropped`: a persistent ghost `READY` past the
         threshold is never dropped (an extra check beside the S03-AC-29 timeout test).
     - S03-AC-33
       - `test_s03_ac33_stuck_after_drop_raises_with_drop_issued`: the entry stays stale after
         the drop. `IndexNotReady` is raised with `.status == "DOES_NOT_EXIST"`, the message
         names `contact_chunks_vec` (vector variant) and "guarded drop issued", the clock
         stands between 120 s and 120 s + `poll_s`, and no `create` is sent for that index.
         The `contacts_search` result for a live first index does not matter because apply
         raises.
       - `test_s03_ac33_limit_counted_from_first_observation`: a ghost from t=0, then
         `DOES_NOT_EXIST` with the same id for the rest of the run, with the drop raising 27
         but the entry staying listed, ends at `clock.now <= 120 + poll_s` (not 120 s after
         the stale phase began).
       - `test_s03_ac33_second_index_limit_from_its_first_read`: `contacts_search` is stuck
         (drop at 10 s, gone at about 10 s) while `contact_chunks_vec` stays stale from the
         initial read and its re-read at 10 s is still stale with the same id. The vector
         drop follows at once, with no second 10 s wait, and both end `created`.
- Owned paths: `tests/integration/test_store_offline.py`
- Depends-on: P03d-T1
- Skills: mongodb-atlas-search, python-architecture
- Acceptance: S03-AC-29 (ghost → stale path, no dims refusal, never `unchanged`, live stays
  `unchanged`); S03-AC-30 (wait needs a probe confirmation and fails with "not served");
  S03-AC-31 (signal, read-only shape, error → not confirmed, at most one probe per read, no
  sleep on live runs); S03-AC-32 (guarded drop only on a same-id stale re-read, 27 = gone,
  never a live, other-id or unmanaged entry); S03-AC-33 (120 s from the first observation,
  message names index, last status and drop issued, no `created`/`unchanged`). S03-AC-28 kept
  (updated still-listed test).
- Test command: `uv run pytest -q -m integration tests/integration/test_store_offline.py -k "s03_ac28 or s03_ac29 or s03_ac30 or s03_ac31 or s03_ac32 or s03_ac33"`
- Known gotchas:
  - `ScriptedCollection.listings` pops until the last item, which repeats. For anything that
    depends on the threshold, use `ClockedCollection` instead of 40+ scripted reads (poll_s
    0.25 × 10 s).
  - Existing tests list `_stale_vec("READY")` / `_listed(...)` entries as "live". They now
    pass only because the default `explains` script confirms. Do not change their
    assertions.
  - `MongoIngestStore.__init__` indexes `contact_chunks`, `ingest_state` and `dead_letter`;
    give `ScriptedDb` all three where it is used.
  - No `asyncio.sleep(<number>)` and no Atlas fixture in this file. It must run without
    Docker or sockets.
  - Name every new test `test_s03_acNN_*` (NN in 29..33) so `-k` selects it.

### P03d-T3: Real atlas-local tests on scratch databases (drop then apply, drop during PENDING, repeated)
- Action: in `tests/integration/test_store_indexes.py`, reuse `env` (an isolated
  `hcs_test_<hex>` database from `atlas_db_name`, dropped at teardown), `Recorder`, `_apply`,
  `_wait_both`, `_listed` and `WRITE_COMMANDS`. Add a helper `async def _probe_both(env) ->
  dict[str, bool]` that calls `indexes.probe_index_live` on each listed managed index.
  1. `test_s03_ac29_drop_database_then_immediate_apply_repeated`, with `_REPEATS_GHOST = 6`
     (ghost seen in about 1 of 4 to 8 runs; Open question 5). Each repetition:
     - apply, `_wait_both`, assert `_probe_both` all True, and record the old ids;
     - `drop_database`, then `ensure_collections`, then **immediately** `apply_indexes`. Do not
       skip the ghost window: this is the E1 reproduction;
     - assert the result is `created` for both, never `unchanged`, and that no
       `updateSearchIndex` was sent;
     - `_wait_both` (now probe-confirmed) passes, the new ids differ from the old ones, and
       `_probe_both` is all True.
     - Print (do not assert) whether the Recorder saw an `explain` before the create, as a
       timing log.
  2. `test_s03_ac29_observed_ghost_is_not_confirmed`: up to 8 repetitions of live → drop →
     `ensure_collections`, then poll `list_search_indexes` every 0.02 s for 1.5 s. For each
     `READY` entry under the **old** id, assert `probe_index_live(...)` is False. Print the
     number of ghosts seen. No assertion on the count (intermittent). After that, apply →
     `created` both.
  3. `test_s03_ac30_wait_after_recreate_confirms_probe`, 3 repetitions: live → drop →
     `ensure_collections` → apply → `wait_ready(desired=...)` for both returns. Right after
     it, `_probe_both` is True, and a `$search` / `$vectorSearch` on the new index runs
     without error.
  4. `test_s03_ac31_probe_live_true_missing_false_read_only`:
     - On a live empty database the probe returns True for both, and the Recorder shows only
       `explain` commands during the probes, none in `WRITE_COMMANDS | SEARCH_INDEX_COMMANDS`.
     - On a fresh scratch database with the collections but no search index, the probe
       returns False for both (the listing gives no doc, so call the probe with the desired
       definition as `listed`).
     - Each probe takes under 1 s.
  5. `test_s03_ac32_drop_during_pending_then_apply_repeated`, with `_REPEATS_PENDING = 3`.
     Each repetition:
     - `_apply(env)` (both `PENDING`); record the listed ids; immediately `drop_database`;
       `ensure_collections`;
     - `env.recorder.clear()`; time `apply_indexes` (default `stuck_s`); assert `created` for
       both and elapsed < 120 s;
     - at most one `dropSearchIndex` per collection in the Recorder;
     - `_wait_both` reaches READY with the probe confirmed, and the new ids differ.
     - Print whether a guarded drop was issued and the elapsed time (E2 is intermittent; when
       it occurs the run takes about 10 s).
  6. `test_s03_ac32_live_index_never_dropped`: apply, `_wait_both`, then 3 more `apply_indexes`
     runs, each giving `unchanged` for both. The Recorder has no `dropSearchIndex`,
     `createSearchIndexes` or `updateSearchIndex`, but has `explain`. Ids stay the same and
     each run takes under 5 s (no settle window).
  7. Keep `test_s03_ac28_drop_database_then_immediate_apply_creates_both` and its
     ghost-skipping loop, which isolates the pure S03-AC-28 stale path. Update only its
     comment: the ghost window is now handled by S03-AC-29 and covered by tests 1 and 2.
- Owned paths: `tests/integration/test_store_indexes.py`
- Depends-on: P03d-T1
- Skills: mongodb-atlas-search, python-architecture
- Acceptance:
  - S03-AC-29, real drop then immediate apply: `created` both, READY, new ids, repeated 6×.
    Any observed ghost is unconfirmed.
  - S03-AC-30: the wait returns only when the probe confirms.
  - S03-AC-31: the probe is True on live, False on missing, and read-only.
  - S03-AC-32: drop during `PENDING` then apply gives `created` both within 120 s, repeated
    3×. A live index is never dropped across repeated applies.
  - S03-AC-33 is evidenced offline only (Open question 6).
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_indexes.py -k "s03_ac28 or s03_ac29 or s03_ac30 or s03_ac31 or s03_ac32"`
- Known gotchas:
  - Use only the fixture's scratch database (`hcs_test_<hex>`), never `hcs_fake` /
    `hcs_openai`. `env.db.client.drop_database(env.name)` is awaited.
  - Do not call `drop_search_index` directly in tests except to set up a scenario. Never on a
    live index of a shared database.
  - mongot lag: use `_wait_both` (`wait_ready`) and no fixed sleeps. A short `asyncio.sleep`
    is allowed only inside the 0.02 s observation poll of test 2, as in the existing S03-AC-28
    loop.
  - The drop-during-PENDING run can take about 10 to 12 s when E2 occurs (`STUCK_ENTRY_S`).
    The whole T3 block is about 1 to 2 minutes; keep the repeat counts as given.
  - If a drop-during-PENDING run ever shows a `PENDING` / `BUILDING` entry under the **old**
    id after the drop, apply would report `unchanged` (S03-Q12 keeps those statuses). Do not
    widen the stale set. Stop and report it as a spec gap (Open question 7).

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S03-AC-29 (READY probed before unchanged/update/D14; ghost → stale path → `created`) | P03d-T1, P03d-T2, P03d-T3 | `test_s03_ac29_*` (offline: ghost→DNE→gone, ghost other dims, ghost changed def, live stable unchanged, live other dims refused, ghost never leaves; atlas: drop→immediate apply ×6, observed ghost unconfirmed) | integration (offline part needs no Docker) |
| S03-AC-30 (wait returns only after probe; non-zero naming index, status, "not served") | P03d-T1, P03d-T2, P03d-T3 | `test_s03_ac30_*` (offline: requires confirmation, ghost times out, probes only matching READY reads, vector kind from listing; atlas: wait after recreate ×3) | integration |
| S03-AC-31 (read-only explain probe, `lucene` only, error/missing → not confirmed, ≤1 probe per read, no settle window) | P03d-T1, P03d-T2, P03d-T3 | `test_s03_ac31_*` (offline: reply shapes, command shape, no dims → False, network error propagates, ≤1 per read; atlas: live True / missing False / read-only) | integration |
| S03-AC-32 (guarded drop after threshold, same-id stale re-read, 27 = gone, never live/other id/unmanaged) | P03d-T1, P03d-T2, P03d-T3 | `test_s03_ac32_*` (offline: stuck→drop→create, clears before threshold, re-read live/other status, other stale id, re-read gone, 27, other code, no id, unmanaged name, READY ghost never dropped; atlas: drop during PENDING ×3, live never dropped) | integration |
| S03-AC-33 (120 s from first observation; message names index, last status, drop issued; no `created`/`unchanged`) | P03d-T1, P03d-T2 | `test_s03_ac33_*` (stuck after drop, limit from first observation, second index limit from its first read) | integration (offline) |
| S03-AC-28 (regression; still-listed case now with guarded drop) | P03d-T1, P03d-T2, P03d-T3 | existing `test_s03_ac28_*` (one updated assertion) | integration |
| S03-AC-4..S03-AC-8 (regression) | P03d-T1 | existing `test_s03_ac4_*` .. `test_s03_ac8_*` in `test_store_offline.py`, `test_store_indexes.py`, `test_store_wait.py` | integration |

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 1 | Spec [NEEDS CLARIFICATION] 1: the stuck-entry threshold. | `STUCK_ENTRY_S = 10.0`, a module constant (S03-Q8), plus a `stuck_s` keyword on `apply_indexes` for tests only. No setting, no CLI flag. | A different value changes only the constant. Tests reference `indexes.STUCK_ENTRY_S`, not a literal. |
| 2 | Spec [NEEDS CLARIFICATION] 2: should the ingest dimension guard (`read_vector_dims`) probe too? | No (spec default). `read_vector_dims` and `ingest_store.py` are unchanged. | A ghost could reach the guard only within about 0.6 s of a drop and only without `apply --wait`. If that happens, the guard compares the ghost's dims (old behaviour). |
| 3 | S03-AC-31 says "a probe error ... counts as not confirmed". Does that include network errors? | `OperationFailure` → not confirmed. Network errors propagate like every other command in apply, and bootstrap maps `ConnectionFailure` to the docker hint. Neither is ever treated as live. | If the user wants network errors swallowed too, catch `PyMongoError` in the probe. The loop would then time out after 120 s instead of failing fast. |
| 4 | The scripted tests sit in `tests/integration/test_store_offline.py` (P03-owned, marked `integration`, no Docker), as in P03c Open question 1. | Keep. They run under `-m integration` without Docker or sockets. | They are not part of the hermetic pre-commit suite. Moving them to `tests/unit/store/**` needs a BLUEPRINT ownership change. |
| 5 | Ghost READY is intermittent (about 1 in 4 to 8 drop runs), so a real-Atlas test cannot force it. | Repeat 6× (apply) and up to 8× (observation). Assert outcomes for every run and assert "unconfirmed" for every ghost observed. Log counts; never skip. The deterministic proof is offline (T2). | A green T3 run may contain zero ghosts. Evidence then comes from T2 plus the spike data in ADR-008. |
| 6 | S03-AC-33 (a stuck entry that survives the guarded drop) was never seen on atlas-local (the drop cleared it 5 of 5 times). | Evidence it offline only (T2). No real-Atlas test, because it cannot be forced. | The Verification row for S03-AC-33 is met by the offline tests. |
| 7 | After a drop during `PENDING`, could the listing show `PENDING`/`BUILDING` under the old id? Those statuses are "live" per S03-Q12, so apply would report `unchanged`. The spike only saw `DOES_NOT_EXIST`. | Do not widen the stale set. If T3 test 5 sees it, the implementer stops and reports it as a spec gap for a SPEC-03 amendment. | A possible flaky `unchanged` in T3 test 5, which would surface a real spec gap. |
| 8 | `hcs indexes apply --wait` end-to-end after a drop (CLI level) would belong in `tests/integration/test_store_cli.py`, which is not owned here. | Not planned. Bootstrap needs no change (`IndexNotReady.message()` already carries index, status and reason). Adapter-level tests cover the behaviour. | No CLI-level regression test for the new messages. The main session may add one in a later P03 maintenance phase. |
| 9 | `docs/INSIGHTS.md` (store) should record the ghost READY, the explain `lucene` probe and the stuck entry with its guarded drop. | Run `/engineering-insights` from the main session after P03d lands (`docs/` is not owned here). | Knowledge only. |

## Definition of done
- [ ] uv run ruff check src/contact_search/adapters/mongo/indexes.py tests/integration/test_store_offline.py tests/integration/test_store_indexes.py
- [ ] uv run ruff format --check src/contact_search/adapters/mongo/indexes.py tests/integration/test_store_offline.py tests/integration/test_store_indexes.py
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval" (hermetic; must stay green, including `tests/unit/eval/test_bootstrap_eval.py` and `tests/unit/ingestion` guard tests)
- [ ] uv run pytest -q -m integration tests/integration/test_store_offline.py (no Docker needed; whole file green)
- [ ] docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_indexes.py -k "s03_ac28 or s03_ac29 or s03_ac30 or s03_ac31 or s03_ac32"
- [ ] docker compose up -d --wait && uv run pytest -q -m integration (full integration suite; every `wait_ready` caller now probes)
- [ ] uv run pytest --collect-only -q -m integration tests/integration/test_store_offline.py tests/integration/test_store_indexes.py -k "s03_ac29 or s03_ac30 or s03_ac31 or s03_ac32 or s03_ac33" lists tests for each of S03-AC-29..S03-AC-33
- [ ] `grep -n "asyncio.sleep(" tests/integration/test_store_offline.py` prints nothing
- [ ] No file changed outside the three owned paths (`git status --short` shows only them, plus the already-modified spec and ADR)
