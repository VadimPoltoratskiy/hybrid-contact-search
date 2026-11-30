# ADR-014: Parse-timeout resilience: startup warm-up and location-aware degraded response

- Status: Accepted (user-approved options 1 and 2, 2026-11-30)
- Date: 2026-11-30
- Related: AC-9, AC-13; SPEC-04 S04-AC-9, S04-AC-34, S04-AC-57, S04-AC-58 (amended),
  S04-AC-59..S04-AC-68, S04-Q27, S04-Q28; BLUEPRINT D4, D9; P1, P2, P3, P5; ADR-003 amendment,
  ADR-007, ADR-009 amendment, ADR-011

## Context
The parse call is bounded by `HCS_PARSE_TIMEOUT_MS` (1500 ms for OpenAI, D4) and makes no
retry. Measured with live `gpt-4.1-mini` on the 83 distinct golden queries (2026-11-30):

| Measure | Result | Budget |
|---|---|---|
| Sequential parse, per pass | p50 0.80-0.92 s, p95 1.30-1.33 s, max 1.53-1.95 s; 1/83 over | 1500 ms parse |
| 40 concurrent parses | p95 1.55 s; 3/40 over | 1500 ms parse |
| First parse call of a process (imports, lazy init, TLS) | 2.21 s, one-off | 1500 ms parse |
| Fresh client in a warm process | 0.7-1.1 s | 1500 ms parse |
| Query embedding | 0.14-0.51 s | 3000 ms search |

So the cold start pushes the first descriptive search after start over the budget, and tail
latency degrades about 1% of sequential (1/83) and 7.5% of concurrent (3/40) parses. A parse timeout degrades before any location
plan exists, so the response was the name/email/phone baseline only and the query-side gazetteer
fallback (ADR-009 amendment) never ran. Forced degrade, fake provider: "contacts around Olive
Way" returned 0 results; the H-007 query returned 3 contacts whose names fuzzy-matched query words.

## Decision
1. **Startup warm-up.** When the API starts (semantic flag on) and when an eval run that selects
   `semantic` or `hybrid` starts, the composition root makes one parse call and one embedding
   call with fixed built-in texts, each bounded by 10 s, before the first request or query. Never
   fatal: a timeout or error is logged with call, cause and error type only (no prompt text, no
   keys) and startup continues. Outputs are discarded, never cached, never logged. The fake
   provider makes no network call; flag off makes no call (AC-13).
2. **Location-aware degraded response (hybrid path only).** On any AC-9 degradation the degraded
   branch starts without waiting for the failed call and uses no parse output. It scans the
   normalised query with the same gazetteer scan and fine-first rule as the fallback; with a
   place, it runs one scoped place lexical query (`geoWithin` 2000 m for a point, `zip`/`city`
   equality for a coarse place) next to the baseline and fuses them by RRF `k` = `HCS_RRF_K`:
   baseline positional, place list a set (every member rank 1, as the ADR-003 amendment). The
   response stays degraded (no evidence, leads or relaxations); the trace records
   `location_source` `gazetteer_fallback`. No place, or a failed place query, gives the
   unchanged baseline response. No model, embedding or vector call in the degraded branch.
   Router classes, flag off, eval `lexical` and eval `semantic` modes are unchanged (P1-LEX).

This refines, without superseding: ADR-011 (degraded is still lexical-only and `degraded: true`),
the ADR-009 amendment ("degraded never scans" now means the S04-AC-54 fallback; the degraded
branch has its own scan) and the ADR-003 amendment (the degraded baseline stays positional).

## Rejected options
- **Hedged parse** (a second parse request after a delay): at p50 0.8 s a hedge fired late
  cannot finish inside the 1500 ms budget, and it doubles parse cost on slow queries.
- **Parallel raw-query embedding** (embed the normalised query alongside the parse): changes
  normal-path quality, because the vector would no longer come from `semantic_text`.
- **Raising `HCS_PARSE_TIMEOUT_MS` / `HCS_SEARCH_TIMEOUT_MS`**: left to the user; the settings
  already allow it and no default changes here.

## Consequences
- The cold start no longer falls on the first user search; process start may take up to about
  20 s longer when the provider is unreachable (two bounded calls).
- Tail timeouts still degrade, but a place-naming query keeps its place contacts. Place-set
  members score 1/(k+1) and so outrank every baseline contact below baseline rank 1 that is not
  at the place; the 20-result cap can drop such baseline contacts.
- SPEC-06's fixed degraded notice ("name, email and phone matches only") becomes inaccurate for
  a degraded response with a place list; SPEC-06 is not changed by this ADR (S04-Q27).
- `lexical_rank` on such a response is the fused position (S04-Q28, pending confirmation).
