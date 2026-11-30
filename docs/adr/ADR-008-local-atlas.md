# ADR-008: Local Atlas (mongodb-atlas-local in Docker)

- Status: Accepted (gated by the P00 capability test)
- Date: 2026-11-28
- Related: ADR-001, ADR-012, BLUEPRINT A.6

## Context
The design needs Atlas Search (`$search`) and Atlas Vector Search (`$vectorSearch`). Plain
`mongod` has neither. The pet project should run on a laptop without a cloud account.

## Decision
- Run `mongodb/mongodb-atlas-local` from `docker-compose.yml` at an exact pinned tag (never
  `latest`), with a healthcheck; start with `docker compose up -d --wait`.
- Default `HCS_MONGODB_URI=mongodb://localhost:27017/?directConnection=true`.
- `tests/integration/test_atlas_capabilities.py` gates its use. It must show:
  `create_search_index(type="vectorSearch")` with filter fields, polled until `queryable`;
  `$vectorSearch` filter with `$in` on arrays, date ranges and `$and`; `$search` with
  `equals`/`in` on token fields in `compound.filter`, `geoWithin` circle, fuzzy `text`.
- If the capability test fails, stop at S3 and revisit this ADR. Fallback: an Atlas cloud
  cluster set through `HCS_MONGODB_URI`, with no code change.

## Consequences
- Integration tests (`-m integration`) need Docker; unmarked tests never touch Mongo.
- mongot is eventually consistent after writes: fixtures and `hcs indexes wait` use
  `wait_until_searchable`. This is the main source of flaky tests.
- The pinned tag is upgraded only deliberately, re-running the capability test.

## Verified at P00 (2026-11-29)
- Image: `mongodb/mongodb-atlas-local:8.0.38@sha256:7320595f400f078dd2535732e4e046b5a32d84fdc66cd483e210e6fc02aeddaa`
  (`docker-compose.yml`). `buildInfo.version` is 8.0.38, and mongot is 1.80.0 (localDev). The
  healthcheck is the image's own `/usr/local/bin/runner healthcheck`. Volumes are `/data/db`
  and `/data/configdb`, and the port is bound to `127.0.0.1:27017` only.
  `docker compose up -d --wait` reports healthy in about 9 s.
- Confirmed by `tests/integration/test_atlas_capabilities.py`:
  - `create_search_index(type="vectorSearch")` with filter fields reaches `READY`/`queryable`
    (`PENDING` then `READY`) about 0.6 s after create on a warm container.
  - `$vectorSearch` filters work with `$and`, `$in` on arrays (`agent_ids`, `features`),
    `geohash6 $in` and `event_date` `$gte`/`$lte`. `exact: true` (ENN) is supported.
  - `$search` works with `equals`/`in` scoping in `compound.filter`, a `geoWithin` circle,
    fuzzy `text` with `maxEdits: 2` and `minimumShouldMatch: 1`, and a `lowercase`-normalized
    token field. `$searchMeta` `count: {type: "total"}` is exact on small sets.
  - `wait_until_searchable` converges after an insert, a replace and a delete.
  - In-place `update_search_index` works for `type="search"` indexes.
- **Not supported:** `update_search_index` on a `vectorSearch` index fails. The error is
  code 2 `BadValue '"mappings" is required'`, because the server validates the update as a
  search definition. Adding a top-level `type` gives code 40415 `IDLUnknownField`. This is the
  only S00-AC-5 gap.
- **Decision amendment:** atlas-local stays the local Atlas. To change the vector index
  definition, drop it and recreate it under the same name: `drop_search_index`, poll
  `list_search_indexes` until the name is gone, then `create_search_index`. In the probe it
  reached `READY` with the new definition in about 0.5 s. The index cannot be queried between
  the drop and `READY`, so P03 `apply_index` must wait until it is searchable before semantic
  reads resume. Search indexes keep in-place update.
- Other server behaviour that P03 relies on:
  - `create_search_index` on a missing collection fails with code 26 `NamespaceNotFound`.
  - Creating a duplicate name with the same definition is a no-op. With a different
    definition it fails with code 68 `IndexAlreadyExists`.
  - An empty `in`/`$in` list is a server error (code 8), not an empty result.
  - A string `event_date` is indexed but never matches a datetime range.
  - No startup `OperationFailure` was seen after `--wait`.

## Decision update (2026-11-29)
- Status: Accepted. The user approved this at the P00 gate. It replaces the "in-place update"
  part of the capability gate for `vectorSearch` indexes only.
- Evidence on `mongodb/mongodb-atlas-local:8.0.38` (mongot 1.80.0), from
  `tests/integration/test_atlas_capabilities.py`:
  - `update_search_index` on a `vectorSearch` index is rejected with code 2 `BadValue`
    `'"mappings" is required'`, because the server validates the update as a `search`
    definition. With a top-level `type` added, the error is code 40415 `IDLUnknownField`.
    `test_s00_ac5_vector_update_in_place_rejected` asserts that the update raises
    `OperationFailure` and that the old index stays `READY`, queryable and unchanged.
  - `drop_search_index` and then `create_search_index` under the same name, with the changed
    definition, reaches `READY`/`queryable` in about 0.3 to 0.5 s on a warm container. The
    name leaves `list_search_indexes` almost at once (about 0.02 s). Before the change,
    filtering on the new path fails with code 8 `Path 'intent' needs to be indexed as filter`.
    After the recreate, that filter returns exactly the matching documents
    (`test_s00_ac5_vector_drop_recreate_reaches_ready`).
  - `update_search_index` works for `type="search"` indexes
    (`test_s00_ac5_update_definition_reaches_ready`).
- Rule:
  - A `vectorSearch` index definition change (P03 `apply_indexes`, `contact_chunks_vec`) is
    applied by drop and recreate under the same name, in this order:
    1. `drop_search_index(name)`.
    2. Poll `list_search_indexes(name)` until the name is gone.
    3. `create_search_index(SearchIndexModel(..., type="vectorSearch"))`.
    4. Poll until `status == "READY"`, `queryable is True` and `latestDefinition` matches the
       desired definition.
  - The status is still reported as `updated`.
  - The D14 dimension guard runs before this and is not affected. A `numDimensions` change
    is still refused, never recreated.
  - `search` indexes (`contacts_search`) keep the in-place `update_search_index`.
- Consequence: the vector index cannot be queried between the drop and `READY`, so semantic
  reads fail or return nothing for well under a second on local data, plus the rebuild time
  for larger collections. This is acceptable for the pet project: definition changes happen
  only during `hcs indexes apply`, never during an eval or a demo run, and `--wait` blocks
  until the index is ready. Production Atlas supports in-place `vectorSearch` updates, which
  keep the old definition queryable while the new one builds. If this project ever targets a
  real cluster (the cloud fallback above), the in-place path can be restored there.
- Revisit trigger: if a newly pinned image accepts the in-place update,
  `test_s00_ac5_vector_update_in_place_rejected` fails. Then revisit this section and P03
  `apply_indexes`.

## Amendment (2026-11-30): stale, ghost and stuck search-index listings
- Status: Accepted. The user approved the fix ("fix both Atlas edge cases"). It adds to the
  rules above and changes no earlier decision. Spec: SPEC-03 S03-AC-28..S03-AC-33, Decisions
  S03-Q12 and S03-Q13.
- Background: after a database drop, `$listSearchIndexes` can still list the dropped indexes
  with status `DOES_NOT_EXIST` or `DELETING`. Since commit 4d3bff3, P03 apply treats those
  entries as absent, waits up to 120 s until they leave the listing, then creates (S03-AC-28).
  Two cases remained.
- Evidence on `mongodb/mongodb-atlas-local:8.0.38` (mongot 1.80.0), spike of 2026-11-30 on
  isolated scratch databases. Times are measured from the `dropDatabase` call:
  - **Ghost READY (E1).** In some runs (about 1 in 8 in the first reproduction; 7 of 30 runs
    in the probe-validation spike), the listing first shows the dropped index `READY` and
    `queryable` true under its old id. It is listed from the first poll (about 0.08 to
    0.10 s, right after the collections are recreated) until 0.115 to 0.604 s. It then turns
    `DOES_NOT_EXIST` (about 0.5 to 0.7 s) and leaves the listing. An apply that reads inside
    that window reported `unchanged`, the readiness wait succeeded on the ghost, and no index
    was left. A `create_search_index` sent during the window returns normally and keeps the
    old id, so it is a no-op.
  - Ghost and live entries cannot be told apart from the listing. Both have the keys `id`,
    `latestVersion`, `name`, `queryable`, `status` and `type`; `latestVersion` is 0;
    `status` is `READY`; `queryable` is true; `latestDefinition` is the same. There is no
    collection uuid and no message. Comparing ids from before and after the drop works,
    because the ghost keeps the old id, but apply has no memory across the drop. Comparing
    the timestamp of the index id (an ObjectId) with the oplog `create` entry of the
    collection uuid (from `listCollections` `info.uuid`) was not deterministic.
  - Queries cannot tell them apart either. During a ghost window on the recreated empty
    collection, `$search` (`contacts_search`, `$limit` 1) and `$vectorSearch`
    (`contact_chunks_vec`, limit 1) return an empty result with no error: 32 of 32 probes,
    about 8 to 21 ms each. Their explain output has no `explain.query` and no
    `explain.metadata.lucene`, the same as a query against an index that does not exist.
  - **Deterministic signal:** explain with `queryPlanner` verbosity of a one-result `$search`
    or `$vectorSearch` (query vector of the index's `numDimensions`) carries
    `explain.metadata.lucene` (with `totalSegments` and `totalDocs`) and `explain.query` only
    when mongot serves the index. This held for live indexes on empty and on filled
    collections. Result: 0 mismatches across about 60 live samples and about 160 ghost or
    stale samples (164 ghost `READY` samples in the validation spike, all without `lucene`).
  - **Stuck entry (E2).** If the database is dropped while a just-created `vectorSearch`
    index is still `PENDING`, a `DOES_NOT_EXIST` entry can stay listed for more than
    5 minutes. A `create_search_index` under that name is then a silent no-op.
    `dropSearchIndex` on the name clears it at once: gone from the listing after 0.013 to
    0.023 s (5 of 5 runs). The drop is not idempotent at the server: a second drop raises
    `OperationFailure` code 27 `IndexNotFound` ("Index contact_chunks_vec not found in
    <db>.contact_chunks"). A create afterwards gets a new id, `PENDING` or `BUILDING`, then
    `READY` in 0 to 0.27 s. With the guarded drop in place, apply reported `created` for both
    indexes, both reached `READY`, and the explain showed `lucene` metadata.
  - Risk: an unguarded `drop_search_index` on a live `READY` index of the current collection
    drops it at once (the listing is empty after under 0.05 s, for both `contacts_search` and
    `contact_chunks_vec`).
- Rule (P03 `apply_indexes` and the readiness wait):
  - Never trust a `READY` and `queryable` listing on its own. Before reporting `unchanged`,
    updating, refusing on `numDimensions`, or ending the readiness wait, confirm the index
    with the read-only explain probe. If `explain.metadata.lucene` is missing, or the probe
    raises, the entry is stale: wait until it leaves the listing, then create.
  - A settle re-read (several polls over a window of at least 5 times the longest observed
    ghost, about 3 s) was considered and rejected. The probe is deterministic and adds no wait
    to a normal run.
  - A `DOES_NOT_EXIST` or `DELETING` entry still listed under the same id after a short
    bounded wait is dropped by name. The listing is re-read just before the drop, and the
    drop is issued only if that re-read shows the same id with a stale status, so a live
    index is never dropped. Code 27 means the entry is already gone. Then apply waits until
    the name leaves the listing and creates the index.
  - The whole stale, ghost and stuck path stays inside the 120-second index wait limit.
    Apply exits non-zero naming the index, its last status and whether a drop was issued.
  - The length of the "short bounded wait" is open in SPEC-03 ([NEEDS CLARIFICATION] 1,
    proposed default 10 s).
- Revisit trigger: when the pinned image changes, re-run the drop-and-recreate loop. If ghost
  entries no longer appear and stuck entries clear by themselves, the probe and the guarded
  drop can stay as cheap safeguards. If the explain output changes shape (for example
  `metadata.lucene` is renamed), the probe stops confirming live indexes and the S03-AC-31
  integration test fails, so revisit this section before upgrading.
