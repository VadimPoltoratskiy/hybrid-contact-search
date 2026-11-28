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
