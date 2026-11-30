# ADR-015: Model-free chunk lookup in the degraded branch

- Status: Accepted (user-approved option 1, change B, 2026-11-30)
- Date: 2026-11-30
- Related: AC-9; SPEC-04 S04-AC-69..79, S04-Q29..31; SPEC-03 S03-AC-26/27; S01-Q14; ADR-013, ADR-014

## Context
The ADR-014 degraded branch fuses the baseline with contacts whose home address lies near the
place the query names. A descriptive target is usually linked to chunks at the place (showing,
listing, open-house sign-in), not living there. Investigation (2026-11-30): only 2/22 ranked
descriptive targets (H-008, P-pc_brk_002_descriptive_04) are in the place contact set (median
size 5, max 7), and exactly those 2 recovered under a forced degrade. A simulated model-free
chunk lookup (tenant scope plus the place's geohash6 cells, widened to geohash5; contacts ranked
by rule-recognised feature, type and intent matches) put every target at rank 1 (22/22). That is
not evidence: S01-AC-13 and the planting make every descriptive case unique on a reserved street
no other keyed row names, so strict cells hold 1-5 contacts. The same construction flatters the
normal descriptive score (MRR 0.977).

## Decision
When a hybrid-path search degrades and the degraded gazetteer scan finds a place, derive content
constraints with the P00 vocabulary rules only (features, property type, intent, relative date
resolved with `today`; no beds, no parse output). With content, replace the place lexical query
by one plain scoped query on `contact_chunks` (geohash6 cells for a fine place, `zip`/`city`
equality for a coarse one; below 10 chunks a fine place is widened once to geohash5). No
`$vectorSearch`, no model or embedding call. Chunks are ordered by rule match count, then
`event_date` descending, then `chunk_id`, capped at 50, grouped and hydrated as on the normal path
(1-3 evidence passages, unlinked chunks as possible new leads), and fused with the baseline by
positional RRF `k` = `HCS_RRF_K`. A place-only query keeps ADR-014; a failed lookup falls back to
it. Still `degraded: true`, `descriptive`, no relaxations. Router, flag-off and eval
`lexical`/`semantic` paths unchanged (P1-LEX). Four `contact_chunks` secondary indexes,
(`tenant_id`, geohash6/geohash5/zip/city), applied idempotently by `hcs indexes apply`.

## Consequences
- Degraded answers can carry evidence and leads; mongod serves the lookup, even with no vector index.
- Cost: four more index entries per chunk write, their storage, a one-off build on existing
  databases. Ranking ignores the strict/widened cell tier, unlike ADR-013 (as approved). SPEC-06's
  degraded notice ("name, email and phone matches only") is now further off; open there.
- Honest note: the `shared_place` cases (S01-Q14, stage A) were planted and frozen before this
  lookup was built, so they are not tuned to it; but one investigation motivated both. Judge
  change B on the forced-degrade `descriptive/shared_place` slice, not on the 22/22 simulation.
