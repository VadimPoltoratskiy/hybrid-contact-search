# ADR-001: Atlas Vector Search over a separate vector database

- Status: Accepted (transcribed from DESIGN.md §4, ADR-1)
- Date: 2026-11-28
- Related: ADR-008 (where Atlas runs locally), ADR-012 (how it is queried)

## Context
Lexical contact search already runs on MongoDB Atlas Search. The semantic path needs a vector
store. Candidates: Pinecone, Qdrant, Vertex AI Vector Search, or Atlas Vector Search.

## Decision
Use Atlas Vector Search on the same cluster that serves Atlas Search. `contact_chunks` carries
the `embedding` field and the filter fields (DESIGN §3.3) in one `contact_chunks_vec` index,
next to the existing `contacts_search` index.

## Consequences
- One store, one access model: the security filter (P2, AC-3) applies to both indexes the same way.
- Filters run on the same documents that hold the vectors; there is no sync job between stores.
- Vector memory must be planned (DESIGN §3.6); it is the main cost driver, not tokens.
- The features were young in 2023 (preview mid-year, `$vectorSearch` late 2023, GA December).
- Pet project: one cluster (atlas-local, ADR-008) holds `contacts`, `contact_chunks`,
  `ingest_state` and `search_log` in one database per provider (ADR-007).
