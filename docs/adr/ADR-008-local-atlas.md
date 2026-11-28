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
