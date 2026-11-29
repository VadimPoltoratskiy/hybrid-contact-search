# ADR-003: Application-side Reciprocal Rank Fusion

- Status: Accepted (transcribed from DESIGN.md §4, ADR-3)
- Date: 2026-11-28
- Related: AC-6, ADR-012 (fusion and grouping in pure Python)

## Context
Lexical (BM25-style) and vector (cosine) scores are not comparable. In 2023 there was no native
fusion stage in MongoDB (`$rankFusion` came later).

## Decision
Fuse at contact level in the Search API with Reciprocal Rank Fusion:
`score(c) = sum over r in {lexical, semantic} of 1 / (k + rank_r(c))`, with `k = 60`.

## Consequences
- Two round trips to Atlas, run in parallel.
- No score calibration needed; simple and tunable (`HCS_RRF_K`, default 60).
- Replaceable by `$rankFusion` later without changing the API contract.
- Pet project: implemented in `domain/fusion.py` as a pure function, so AC-6 is tested
  hermetically. Each result reports `lexical_rank` and `semantic_rank` when present.

## Amendment (2026-11-29): a constant-score lexical list is a set

- Status: Accepted (user-requested tuning, approved 2026-11-29)
- Related: SPEC-04 S04-AC-24, S04-AC-47, S04-AC-48, S04-AC-49, S04-Q23; AC-5, AC-6; constitution P7

### Decision
On the hybrid path, when the lexical retriever ran with no name fragment and the fine-location
`geoWithin` circle as its only `should` clause (a place-only lexical list), fusion treats that
list as a set instead of a ranking:

1. If the validated parse carries content beyond the place (`property.type` set,
   `property.beds` not null, `property.features` non-empty, `intent` set or `timeframe` set),
   the lexical list gets no weight in fusion. Only semantic contacts are returned, scored by
   their semantic rank.
2. Otherwise (a place-only query), every lexical member gets lexical rank 1, and RRF with
   `k = HCS_RRF_K` combines that with the semantic positional ranks.

Every other case is unchanged: a name fragment present, the lexical baseline path
(name/email/phone, degraded, eval `lexical` mode) and the semantic flag off all keep positional
ranks. The reported `lexical_rank` stays the positional rank in every case; only the fusion
score changes. The gate reads validated parse fields only, never golden-set labels or classes.
AC-6 (RRF at contact level) is unchanged.

### Rationale
- **Tie diagnosis.** A `geoWithin` clause scores every hit with the same constant, so the
  positional lexical rank of a place-only list is only the `contact_id` tie-break (S04-AC-24).
  Plain RRF therefore rewarded contacts for having a low `contact_id`: the rank carried no
  relevance signal, yet it moved results by up to 1/(k+1) - 1/(k+50).
- **Double counting of place.** The vector retriever already restricts chunks to the location
  cells as its pre-filter (AC-5). When the query also asks for content (a pool, a seller, last
  spring), the geo list counts the place a second time and lets in contacts who merely live
  nearby, which pushes the semantically matched contacts down.
- For a place-only query the geo list is the primary evidence, so it stays, but as a set: every
  member gets the same fusion rank, and contacts in both lists rise above single-list ones.

### Evidence (offline, scratch; recall@10 / MRR / nDCG@10, eval classes)

Fake provider (deterministic, `HCS_TODAY` pinned), C0 = current positional RRF. The C7 rows are
the per-class composition of the two branches, which is exact here because every geo-only
descriptive row has content and every geo-only location-only row is place-only.

| Class | Split | C0 | C7 |
|---|---|---|---|
| descriptive | DEV | 1.000 / 0.518 / 0.637 | 1.000 / 0.894 / 0.921 |
| descriptive | HOLDOUT | 1.000 / 0.686 / 0.762 | 1.000 / 0.932 / 0.948 |
| descriptive | ALL | 1.000 / 0.602 / 0.699 | 1.000 / 0.913 / 0.935 |
| location_only | DEV | 0.938 / 0.442 / 0.535 | 1.000 / 0.521 / 0.640 |
| location_only | HOLDOUT | 1.000 / 0.666 / 0.725 | 1.000 / 0.692 / 0.764 |
| location_only | ALL | 0.969 / 0.554 / 0.630 | 1.000 / 0.606 / 0.702 |
| name, typo | all | 1.000 / 1.000 / 1.000 | unchanged |

OpenAI provider, out of sample (live `gpt-4.1-mini` + `text-embedding-3-small` at 512
dimensions, 72 ranked rows; C0 reproduces the baseline report exactly):

| Class | Split | C0 | C7 |
|---|---|---|---|
| descriptive | DEV | 0.909 / 0.500 / 0.602 | 0.909 / 0.909 / 0.909 |
| descriptive | HOLDOUT | 0.909 / 0.602 / 0.677 | 0.909 / 0.864 / 0.876 |
| descriptive | ALL | 0.909 / 0.551 / 0.640 | 0.909 / 0.886 / 0.892 (= semantic-only) |
| location_only | DEV | 0.938 / 0.567 / 0.617 | 1.000 / 0.583 / 0.673 |
| location_only | HOLDOUT | 0.875 / 0.561 / 0.593 | 0.875 / 0.592 / 0.658 |
| location_only | ALL | 0.906 / 0.564 / 0.605 | 0.938 / 0.588 / 0.666 |
| name, typo | all | 1.000 / 1.000 / 1.000 | unchanged |

On OpenAI, descriptive MRR rises by 0.409 on DEV and 0.262 on HOLDOUT (13 rows better, 0
worse); location-only improves on both splits (6 rows better, 1 worse). Rejected variants:
tie-average lexical ranks for every geo-only list (C2) and a content-gated drop with tie-average
for place-only lists (C6) both lowered location-only MRR; a fixed lexical weight of 0.5 (C4)
collapsed location-only recall to 0.333 and introduced a tuned constant.

Result files (scratch, not part of the repository): `fusion/variants_results.json`,
`fusion/variants2_results.json`, `fusion/c7_openai_results.json`.

### Caveat
The variant was selected after two offline rounds on the same frozen golden set (fake
provider, DEV and HOLDOUT both visible), so the fake-provider numbers are in-sample and
optimistic. C7 was then fixed before it was run on the OpenAI provider, whose lists were
captured independently; that run is the out-of-sample validation. The golden set, planted
cases and metric definitions were not changed (P7), the rule has no tuned constant, and the
gate reads no golden label. The release gate must be re-run with `hcs eval --gate` on both
providers after implementation; these offline numbers are not a substitute for it.

### Consequences
- SPEC-04 gains S04-AC-47..S04-AC-49; S04-AC-24 now defers to them for place-only lists.
- The fusion function needs the validated parse (content fields) and the built lexical clause
  shape (name fragment present, fine-location clause present) as inputs, in addition to the
  two ranked lists.
- `$rankFusion` (Consequences above) would no longer be a drop-in replacement for these cases
  without an equivalent set-semantics step.
