# ADR-013: Tiered relaxation keeps stricter-filter hits ahead

- Status: Accepted
- Date: 2026-11-29
- Related: DESIGN B4, B6; SPEC-04 S04-AC-22, S04-AC-50..53, S04-Q24; P5, P6; ADR-003, ADR-004

## Context
DESIGN B4 relaxes filters in steps when a filtered vector query returns too few chunks: drop the
timeframe, widen geohash6 to geohash5, drop the features. As first built (S04-AC-22), each step
re-ran the vector search and **replaced** the previous hits. A chunk that satisfied every
constraint then competed on raw cosine with chunks that only satisfied the loosened filters.

Evidence (live OpenAI, `gpt-4.1-mini` + `text-embedding-3-small@512`, query H-007 "owner putting
a 5-bed townhouse with a fireplace on the market at Rowan Road", expected `c_10018`):

| Call | Filters | Hits |
|---|---|---|
| strict | geohash6 ring + `fireplace` | `L-1104` (c_10018) 0.7635 |
| widen_geohash5 | geohash5 ring + `fireplace` | `L-1104` 0.7635, `L-1029` 0.7629 |
| drop_features | geohash5 ring | `showing_notes:84410` 0.7737, `showing_notes:84015` 0.7636, then `L-1104` 0.7635 |

The two notes name neither Rowan Road nor a fireplace. They became filter-eligible only after
rule-first place detection gave them geo (ADR-004 amendment, commit 588ab65), so the target fell
from rank 1 to 3.

## Decision
- Each vector call made during relaxation is a tier: tier 0 is the unrelaxed call, tier i the
  call after the i-th applied step.
- The retrieved set is the union of all calls. A chunk keeps the tier and the score of the first
  (strictest) call that returned it. Order is tier ascending, then score descending, then
  `chunk_id`, capped at the existing vector limit (S04-AC-50).
- Contacts rank by their best (tier, score) pair (S04-AC-51). Evidence passages and
  possible-new-lead passages follow the same order (S04-AC-52).
- Unchanged (S04-AC-53): the stop condition (it reads the latest call's hits), step order, the
  `relaxations` list, the security scope and zip/city filters, query-vector reuse, and the
  number of vector calls. RRF and the set-semantics fusion (ADR-003 amendment) consume the
  tiered semantic order. Displayed scores stay the raw similarity scores.
- Rationale: a result that satisfies more of the query's constraints outranks one that
  satisfies fewer. It adds no constants and no calls.

## Consequences
- H-007 returns to rank 1 on both providers. Descriptive MRR / nDCG@10 is 0.9773 / 0.9832 on
  both providers (fake from 0.9129 / 0.9346, OpenAI from 0.9470 / 0.9605).
- Trade-off: location-only hybrid gets worse (fake MRR 0.6063 to 0.5750; OpenAI MRR 0.6500 to
  0.5562, recall@10 1.0 to 0.9375). Widening geohash6 to geohash5 now also creates a tier, so a
  contact found only in a neighbouring geohash5 cell (the planted `neighbour_cell` variant) ranks
  behind strict-cell matches. The release gate still passes. Part of the OpenAI drop may be
  live-parse variance (single run).
- Caveat: H-007 motivated this decision, so its recovery is not independent evidence. All
  numbers come from the same frozen golden set. Details: `verifications/EVAL-REPORT.md`,
  section "Tiered relaxation (2026-11-29)".

## Refinement evaluated and rejected (2026-11-29)
Proposed refinement R2: only content relaxations (`drop_timeframe`, `drop_features`) create a
tier; `widen_geohash5` shares the current tier. It was evaluated by a paired offline replay of
the same captured per-call hits for both providers (84 golden rows each; the replay reproduced
the live R1 output exactly), against acceptance criteria fixed before the replay.

| Hybrid MRR | location_only fake | location_only OpenAI | descriptive fake | descriptive OpenAI |
|---|---|---|---|---|
| R0 replace (original) | 0.6063 | 0.6500 | 0.9129 | 0.9129 |
| R1 tiered (this ADR) | 0.5750 | 0.5875 | 0.9773 | 0.9432 |
| R2 content-only tiers | 0.6063 | 0.6500 | 0.9697 | 0.9432 |

R2 kept H-007 at rank 1 and recovered location_only on both providers, but failed the criterion
"descriptive not lower than R1 on both providers": on the fake provider H-016 fell from rank 2
to 3, because a higher-scoring contact first seen after geohash widening joined tier 0.
Decision (user, 2026-11-29): keep R1. The location_only cost (paired replay: OpenAI MRR 0.650
to 0.588) is accepted. The earlier live figure of 0.556 included live-provider noise.
