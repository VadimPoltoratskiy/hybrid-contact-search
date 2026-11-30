# Architecture Decision Records

Short MADR style: Status, Context, Decision, Consequences; at most 40 lines each.
ADR-001..006 are transcribed from `docs/design/DESIGN.md` §4. ADR-007..015 record pet-project
decisions from `docs/design/BLUEPRINT.md` (D-numbers cited in each ADR).

| ADR | Title | Status |
|---|---|---|
| [001](ADR-001-atlas-vector-search.md) | Atlas Vector Search over a separate vector database | Accepted |
| [002](ADR-002-geohash-string-filters.md) | Geohash string filters instead of geo operators in vector search | Accepted |
| [003](ADR-003-application-side-rrf.md) | Application-side Reciprocal Rank Fusion | Accepted |
| [004](ADR-004-rule-first-extraction.md) | Rule-first, document-level extraction with function calling | Accepted |
| [005](ADR-005-adf-container-apps.md) | Azure Data Factory + Container Apps Jobs instead of Airflow | Superseded for the pet project by ADR-010 |
| [006](ADR-006-cross-cloud.md) | Cross-cloud (BigQuery on GCP, compute on Azure) | Superseded for the pet project by ADR-010 |
| [007](ADR-007-model-substitution.md) | Model substitution: OpenAI via LangChain, deterministic fakes by default | Accepted |
| [008](ADR-008-local-atlas.md) | Local Atlas (mongodb-atlas-local in Docker) | Accepted, gated by P00 capability test |
| [009](ADR-009-offline-gazetteer.md) | Offline gazetteer replaces Azure Maps | Accepted |
| [010](ADR-010-parquet-cli-runner.md) | Local Parquet warehouse + `hcs ingest` CLI runner | Accepted |
| [011](ADR-011-router-in-fastapi.md) | B1 router inside FastAPI, semantic feature flag | Accepted |
| [012](ADR-012-pymongo-direct.md) | Direct pymongo aggregation; LangChain only for models and splitter | Accepted |
| [013](ADR-013-tiered-relaxation.md) | Tiered relaxation keeps stricter-filter hits ahead | Accepted |
| [014](ADR-014-parse-timeout-resilience.md) | Parse-timeout resilience: startup warm-up and location-aware degraded response | Accepted |
| [015](ADR-015-degraded-chunk-lookup.md) | Model-free chunk lookup in the degraded branch | Accepted |

## Adding an ADR
Next number, file `ADR-0NN-<slug>.md`, same four sections. A decision that changes an earlier
one marks the old ADR "Superseded by ADR-0NN" and keeps its text. ADRs never override the
constitution (`docs/constitution.md`, P1-P7).
