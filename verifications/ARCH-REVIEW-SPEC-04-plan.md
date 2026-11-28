# ARCH-REVIEW SPEC-04 (plan-review)

Plan: `plans/PLAN-SPEC-04.md` (P04a wave 1, P04b wave 2). Spec: `specs/SPEC-04-query-api.md` (approved).

## What was checked and passed

- **Layer placement (ARCH-01..08):**
  - Scope, router, filters, relaxation and fusion are pure `domain` modules.
  - `query/{parse_cache,semantic,service,explain,feedback}` use only domain and ports, plus stdlib `asyncio`, `secrets` and `logging`.
  - `QuerySettings` is mapped in bootstrap, so `query` never imports `config`.
  - `api/` uses query, domain, fastapi and pydantic, and catches the domain `StoreError` (pymongo is explicitly excluded).
  - Pipeline builders, the Mongo `SearchStore` and the Mongo `SearchLog` sit in `adapters/mongo`.
  - `bootstrap/api.py` is the only composition root, uses `mongo_client` from P00, builds `Settings` inside a function and creates the client inside the running loop.
  - The router takes gazetteer names as a plain iterable and never imports the adapter.
- **Owned paths:**
  - P04a and P04b match their BLUEPRINT DAG rows exactly.
  - Wave 1 (P01, P02a, P03) and wave 2 (P02b, P06) are disjoint from them.
  - `tests/unit/api/test_static.py` is excluded for P06.
  - The plan creates no `api/static` file and edits no P00 file (`pyproject.toml`, `uv.lock`, `cli.py`, `conftest.py`, `ports.py`, `__init__.py` skeletons).
  - P00 names were reconciled in the R00 table.
- **AC coverage:**
  - Every AC that SPEC-04 owns is mapped to at least one task with named tests: AC-1..9, AC-13 and S04-AC-1..46.
  - The mechanical diff of the spec's S04-AC IDs against the plan is empty.
  - Integration rows match the spec's Traceability markers.
- **Test commands:**
  - Every command is `uv run pytest` on owned paths.
  - Every `-k` term keeps the trailing underscore (`test_acNN_`, `test_s04_acK_`).
  - Docker-backed tests use `-m integration` and module `pytestmark`; hermetic ones are unmarked.
  - The fixtures use the P00 `atlas_module_db_name`, `e2e_db_name` and session-loop `atlas_client`, plus `wait_until_searchable` (no sleeps), and they fail rather than skip.
- **SEC-P2:**
  - `SecurityScope` is constructed only in `domain/security.py`, and the signature test runs over `ports.SearchStore` and `MongoSearchStore`.
  - Scope goes inside `$search` `compound.filter` and inside `$vectorSearch` `$and`, and the tests assert there is no `$match`.
  - The store fails closed when the agent list is empty.
  - D6 re-hydration and the explain re-fetch both run under scope with a link-confidence check, and every case shares one 404 body.
- **SEC-P3:**
  - `validate_parsed_query`, `validate_explanation` and `validate_query_vector` take `object`.
  - Values reach pipelines only through typed `LexicalQuery`/`VectorQuery`, and `location_text` is re-geocoded on the server.
  - The adversarial tests cover `tenant_id`, `agent_ids`, bad enums and malformed output.
- **Security of requests:**
  - Request models use `extra=forbid, strict`, and auth runs before the body is read.
  - Error bodies are fixed, and the handlers use `include_input=False`.
  - CSP and nosniff are set by middleware, there is no CORS, and the server binds to 127.0.0.1:8000.
- **P1-LEX:** the baseline route is taken before any model await, and the spy tests `test_ac01_` and `test_ac13_` assert it.
- **Constitution:**
  - P5: at most one parse call, an LRU cache, one embed call reused across relaxations, and explain only on demand.
  - P6: 1-3 evidence passages per semantic contact, and weak links are never the sole reason a contact appears.
  - P7: there is no tuning to the golden set, and T5 never edits the manifest.
- **Dependencies:** none are added; the plan uses only the A.8 / PLAN-00 pins.

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| 1 | CRITICAL | P6 (correctness, D5 evidence path) | `plans/PLAN-SPEC-04.md:846-847` | P04b-T1 says "Then comes a `$project` of `_id:0`, `chunk_id`, `links`, `text`, `source`, `event_date` and `score`", with no `doc_id`. PLAN-00 freezes `ChunkView(chunk_id, doc_id, source, event_date, text, links)` with `VectorHit(ChunkView)` adding `score`, and P04b-T2 maps vector documents to that type. Validation therefore fails on every hit, and the error is not a `PyMongoError`. P04a-T5 turns any `vector_search` exception into `Degraded(cause="error")`, so every hybrid search on Mongo silently falls back to lexical. | Add `doc_id` to the vector `$project`, and say that `CHUNK_PROJECTION` includes it. Assert in `test_s04_ac29_projections_*` or a T2 mapping test that both projections carry every `ChunkView` field. | HIGH |
| 2 | WARNING | Plan-review rule 6 (wave ordering) | `plans/PLAN-SPEC-04.md:1155-1158`, `:1308` | "Depends-on: P04b-T4; and, at run time, P02b's `hcs ingest` (wave 2, see OQ-2)". P02b is in the same wave. The plan defers running the test to S5 and says this "Needs explicit user acknowledgement at plan approval". AC coverage holds through T4 and the hermetic tests. | Get the user's explicit acceptance of the OQ-2 deferral at approval. Otherwise move P04b-T5 into a wave-3 follow-up after P02b. | HIGH |
| 3 | SUGGESTION | python-architecture §4/§9 (no interfaces beyond the 7 ports) | `plans/PLAN-SPEC-04.md:965-966` | "`geocoder` is typed as a bootstrap-local `PlaceNameGeocoder` Protocol (`ports.Geocoder` plus `place_names() -> list[str]`)". | Type the parameter as `ports.Geocoder` and pass the place names separately (for example an optional `place_names` iterable). | HIGH |

## Verdict
ISSUES FOUND: 3 (1 CRITICAL, 1 WARNING, 1 SUGGESTION).

Checked: plan-review mode on `plans/PLAN-SPEC-04.md` (P04a, P04b), against BLUEPRINT DAG/owned paths/Appendix A, PLAN-00 shared contracts, PLAN-SPEC-01/02/03/05/06 owned paths, and SPEC-04 ACs. Rule IDs covered: ARCH-01..08, TEST-01, SEC-P2, SEC-P3, SEC-UI (CSP/nosniff side), P1-LEX, P1-P7, SEC-INJ, SEC-SECRET, SEC-LEAK.
