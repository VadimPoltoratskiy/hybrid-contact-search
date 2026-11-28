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
