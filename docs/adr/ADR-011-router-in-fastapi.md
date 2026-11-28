# ADR-011: B1 router inside FastAPI, semantic feature flag

- Status: Accepted
- Date: 2026-11-28
- Related: P1, P1-LEX; AC-1, AC-9, AC-13; BLUEPRINT D9, D12

## Context
In the design, the B1 router runs in the NestJS contacts service, which sends only
non-name queries to the Search API. The pet project has no NestJS service.

## Decision
- The router is a pure function in `domain/router.py`, called first by `query/service` behind
  `POST /search`.
- Email, phone and short name-like queries (1-3 tokens, no feature or location vocabulary) go to
  the lexical baseline only (D9) and never call `ChatModel` or `Embedder` (AC-1, P1-LEX).
- Other queries take the hybrid path, bounded by `HCS_PARSE_TIMEOUT_MS` and
  `HCS_SEARCH_TIMEOUT_MS`. On timeout or error, the response is the lexical baseline with
  `degraded: true` (AC-9).
- `HCS_SEMANTIC_ENABLED` (default true) is the rollback flag. When false, every query runs the
  lexical baseline exactly (AC-13). No data changes are needed to flip it.
- The router decision is logged as `query_class` in `search_log` (B7, D12).

## Consequences
- One service to run and test; the API contract is what a NestJS caller would use later.
- Lexical and semantic share a process, so P1 relies on routing first and on P1-LEX tests,
  not on process isolation.
