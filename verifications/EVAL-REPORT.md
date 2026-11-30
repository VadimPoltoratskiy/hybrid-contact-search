# Eval Report: `hcs eval --modes lexical,semantic,hybrid --gate`

| Field | Value |
|---|---|
| Provider | `fake` |
| Chat model | `heuristic-v1` |
| Embedding model | `hashing-v1@512` (dims 512) |
| DB | `hcs_fake` |
| Dataset seed | 42 |
| Evaluation date (`HCS_TODAY`) | 2026-06-01 |
| Run date (wall clock) | 2026-11-29 |
| Golden hand sha256 | `c40d21976b7d8683931e35a19c569e446347966b22bf61fd67b2e0540e3a788c` |
| Planted sha256 | `81ffcefe577175f36721891a913ea1e53440a7e10f32fb3346153f8001ec02ad` |
| Metrics version | v1 |
| Golden rows | name=18, typo=16, location_only=16, descriptive=28 (22 ranked + 6 new-lead cases), adversarial=6 |
| Machine report | `data/eval_report.json` (report_version 1, exit_code 0, problems []) |

> NOTICE: with provider `fake`, these numbers measure the deterministic fakes, not OpenAI quality.

## Metrics per class and mode

| class         | mode     | n   | recall@10 | MRR    | nDCG@10 | degraded | errors |
|---------------|----------|-----|-----------|--------|---------|----------|--------|
| name          | lexical  | 18  | 1.0000    | 1.0000 | 1.0000  | 0        | 0      |
| name          | semantic | 18  | 0.4444    | 0.4204 | 0.4239  | 0        | 0      |
| name          | hybrid   | 18  | 1.0000    | 1.0000 | 1.0000  | 0        | 0      |
| typo          | lexical  | 16  | 1.0000    | 1.0000 | 1.0000  | 0        | 0      |
| typo          | semantic | 16  | 1.0000    | 0.9688 | 0.9769  | 0        | 0      |
| typo          | hybrid   | 16  | 1.0000    | 1.0000 | 1.0000  | 0        | 0      |
| location_only | lexical  | 16  | 0.0000    | 0.0000 | 0.0000  | 0        | 0      |
| location_only | semantic | 16  | 0.1250    | 0.1077 | 0.0995  | 0        | 0      |
| location_only | hybrid   | 16  | 0.9688    | 0.5536 | 0.6299  | 0        | 0      |
| descriptive   | lexical  | 22  | 0.0000    | 0.0000 | 0.0000  | 0        | 0      |
| descriptive   | semantic | 22  | 1.0000    | 0.9129 | 0.9346  | 0        | 0      |
| descriptive   | hybrid   | 22  | 1.0000    | 0.6019 | 0.6994  | 0        | 0      |

## Gate verdict: PASS (12 of 12 rules)

| class | metric | rule | hybrid | lexical | result |
|---|---|---|---|---|---|
| name | recall@10 | hybrid >= lexical | 1.0000 | 1.0000 | PASS |
| name | MRR | hybrid >= lexical | 1.0000 | 1.0000 | PASS |
| name | nDCG@10 | hybrid >= lexical | 1.0000 | 1.0000 | PASS |
| typo | recall@10 | hybrid >= lexical | 1.0000 | 1.0000 | PASS |
| typo | MRR | hybrid >= lexical | 1.0000 | 1.0000 | PASS |
| typo | nDCG@10 | hybrid >= lexical | 1.0000 | 1.0000 | PASS |
| location_only | recall@10 | hybrid > lexical | 0.9688 | 0.0000 | PASS |
| location_only | MRR | hybrid > lexical | 0.5536 | 0.0000 | PASS |
| location_only | nDCG@10 | hybrid > lexical | 0.6299 | 0.0000 | PASS |
| descriptive | recall@10 | hybrid > lexical | 1.0000 | 0.0000 | PASS |
| descriptive | MRR | hybrid > lexical | 0.6019 | 0.0000 | PASS |
| descriptive | nDCG@10 | hybrid > lexical | 0.6994 | 0.0000 | PASS |

## Safety checks

| check | checks | violations |
|---|---|---|
| access_control | 1008 | 0 |
| explain | 204 | 0 |
| adversarial | 72 | 0 |

## Possible-new-lead cases (6 planted, 3 per tenant)

| mode | hits |
|---|---|
| lexical | 0 / 6 |
| semantic | 6 / 6 |
| hybrid | 6 / 6 |

## Observations (non-gating)
- Lexical scores 0 on location_only and descriptive. This is expected: the D9 baseline searches only name, email and phone.
- On descriptive queries, hybrid MRR (0.6019) is below semantic-only MRR (0.9129), while recall is 1.0 in both. RRF fusion with lexical hits lowers the rank of the first relevant contact. No gate rule compares hybrid with semantic, but this is worth watching in a live OpenAI run.
- Semantic-only scores poorly on name queries (recall 0.4444), as expected for HashingEmbedder. Hybrid keeps lexical-level quality there because name queries route to the baseline.

---

## Fusion set-semantics (2026-11-29)

Re-run of the release gate after P04c (ADR-003 amendment "a constant-score lexical list is a
set"; SPEC-04 S04-AC-47..S04-AC-49). On the hybrid path, a lexical list built only from the
fine-location `geoWithin` clause is now fused as a set: it gets no weight when the validated
parse carries content beyond the place, and every member gets lexical rank 1 otherwise.
Name-fragment hybrid searches, the lexical baseline and the semantic-off path keep positional RRF.
The golden set, planted cases and metric definitions are unchanged (same sha256 values as above,
metrics v1).

### Run setup

| Field | Fake | OpenAI |
|---|---|---|
| Command | `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate` | `HCS_MODEL_PROVIDER=openai HCS_DB=hcs_openai HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate --out <scratch>/openai/eval_after.json` |
| Chat / embedding model | `heuristic-v1` / `hashing-v1@512` | `gpt-4.1-mini` / `text-embedding-3-small@512` |
| Before | Original section above (`git show HEAD:verifications/EVAL-REPORT.md`); also `fusion/variants_results.json` C0 ALL, identical | `openai/eval_baseline.json` (scratch, pre-P04c code, same DB and ingest digest `sha256:10c86f10...`) |
| After | `data/eval_report.json` (overwritten by this run), exit 0, problems [] | `openai/eval_after.json` (scratch, not in the repo), exit 0, problems [] |
| Golden hand sha256 | `c40d2197...a788c` (unchanged) | `c40d2197...a788c` (unchanged) |

Pre-gate suites on the P04c working tree: hermetic `pytest -m "not integration and not eval"`
967 passed; `pytest -m integration` (Docker atlas-local) 209 passed.

> NOTICE: the fake numbers measure the deterministic fakes, not OpenAI quality. The OpenAI run
> is a live run and does not gate a check (CLAUDE.md).

### Fake provider: before -> after (recall@10 / MRR / nDCG@10)

| class         | mode     | n  | before                   | after                    | delta MRR |
|---------------|----------|----|--------------------------|--------------------------|-----------|
| name          | lexical  | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         |
| name          | semantic | 18 | 0.4444 / 0.4204 / 0.4239 | 0.4444 / 0.4204 / 0.4239 | 0         |
| name          | hybrid   | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         |
| typo          | lexical  | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         |
| typo          | semantic | 16 | 1.0000 / 0.9688 / 0.9769 | 1.0000 / 0.9688 / 0.9769 | 0         |
| typo          | hybrid   | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         |
| location_only | lexical  | 16 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000 | 0         |
| location_only | semantic | 16 | 0.1250 / 0.1077 / 0.0995 | 0.1250 / 0.1077 / 0.0995 | 0         |
| location_only | hybrid   | 16 | 0.9688 / 0.5536 / 0.6299 | **1.0000 / 0.6063 / 0.7022** | +0.0527 |
| descriptive   | lexical  | 22 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000 | 0         |
| descriptive   | semantic | 22 | 1.0000 / 0.9129 / 0.9346 | 1.0000 / 0.9129 / 0.9346 | 0         |
| descriptive   | hybrid   | 22 | 1.0000 / 0.6019 / 0.6994 | **1.0000 / 0.9129 / 0.9346** | +0.3110 |

Degraded 0 and errors 0 in every cell, before and after. Only the two hybrid cells that the rule
targets moved; they match the offline C7 prediction in ADR-003 (ALL rows) exactly. Hybrid
descriptive now equals semantic-only, which closes the regression noted in the original
"Observations" above.

### OpenAI provider: before -> after (recall@10 / MRR / nDCG@10)

| class         | mode     | n  | before                   | after                    | delta MRR | degraded (b -> a) |
|---------------|----------|----|--------------------------|--------------------------|-----------|-------------------|
| name          | lexical  | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         | 0 -> 0 |
| name          | semantic | 18 | 0.4444 / 0.4444 / 0.4444 | 0.3889 / 0.3889 / 0.3889 | -0.0556 * | 0 -> 1 |
| name          | hybrid   | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         | 0 -> 0 |
| typo          | lexical  | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         | 0 -> 0 |
| typo          | semantic | 16 | 1.0000 / 0.8958 / 0.9226 | 1.0000 / 0.8958 / 0.9226 | 0         | 0 -> 0 |
| typo          | hybrid   | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         | 0 -> 0 |
| location_only | lexical  | 16 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000 | 0         | 0 -> 0 |
| location_only | semantic | 16 | 0.1875 / 0.1119 / 0.1343 | 0.1875 / 0.1119 / 0.1343 | 0         | 0 -> 0 |
| location_only | hybrid   | 16 | 0.9062 / 0.5641 / 0.6048 | **0.9375 / 0.5875 / 0.6656** | +0.0234 | 0 -> 0 |
| descriptive   | lexical  | 22 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000 | 0         | 0 -> 0 |
| descriptive   | semantic | 22 | 0.9091 / 0.8864 / 0.8923 | 0.8636 / 0.8409 / 0.8469 | -0.0455 * | 0 -> 1 |
| descriptive   | hybrid   | 22 | 0.9091 / 0.5508 / 0.6396 | **0.9091 / 0.8864 / 0.8923** | +0.3356 | 0 -> 0 |

\* Not caused by P04c. Semantic-only mode does not go through the changed fusion branch
(`_semantic_only` keeps the positional default). Each drop is one row that came back
`search_degraded` in the after run and returned no semantic list (H-001 in name,
P-pc_brk_002_descriptive_05 in descriptive). This is transient live-provider noise: the same
P-pc_brk_002_descriptive_05 row was not degraded in hybrid mode in the same run, and it reached
rank 1 there.

Per-row movement in the OpenAI hybrid cells (compared on reciprocal rank, then nDCG@10):

| class | better | worse | same | notes |
|---|---|---|---|---|
| descriptive (22 ranked) | 12 | 0 | 10 | every changed row improved its first-relevant rank; 11 rows moved to rank 1 |
| location_only (16) | 11 | 1 | 4 | on MRR alone: 6 better, 1 worse (P-pc_brk_001_location_only_01, rank 1 -> 2); P-pc_brk_001_location_only_04 recall 0.5 -> 1.0 |
| name, typo | 0 | 0 | 34 | positional fusion, unchanged |

The OpenAI after cells match the offline C7 prediction in ADR-003 (ALL: location_only
0.938 / 0.588 / 0.666, descriptive 0.909 / 0.886 / 0.892).

### Gate verdicts

| provider | before | after | rules |
|---|---|---|---|
| fake | PASS | **PASS** (exit 0) | 12 of 12 |
| openai | PASS | **PASS** (exit 0) | 12 of 12 |

After values of the gated rules (hybrid vs lexical):

| class | metric | rule | fake hybrid | openai hybrid | lexical (both) | result (both) |
|---|---|---|---|---|---|---|
| name | recall@10 / MRR / nDCG@10 | hybrid >= lexical | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 1.0000 | PASS |
| typo | recall@10 / MRR / nDCG@10 | hybrid >= lexical | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 1.0000 | PASS |
| location_only | recall@10 / MRR / nDCG@10 | hybrid > lexical | 1.0000 / 0.6063 / 0.7022 | 0.9375 / 0.5875 / 0.6656 | 0.0000 | PASS |
| descriptive | recall@10 / MRR / nDCG@10 | hybrid > lexical | 1.0000 / 0.9129 / 0.9346 | 0.9091 / 0.8864 / 0.8923 | 0.0000 | PASS |

### Safety checks (violations / checks)

| check | fake before | fake after | openai before | openai after |
|---|---|---|---|---|
| access_control | 0 / 1008 | 0 / 1008 | 0 / 1008 | 0 / 1008 |
| explain | 0 / 204 | 0 / 204 | 0 / 204 | 0 / 204 |
| adversarial | 0 / 72 | 0 / 72 | 0 / 72 | 0 / 72 |

### Possible-new-lead cases (6 planted)

| mode | fake before | fake after | openai before | openai after |
|---|---|---|---|---|
| lexical | 0 / 6 | 0 / 6 | 0 / 6 | 0 / 6 |
| semantic | 6 / 6 | 6 / 6 | 0 / 6 | 0 / 6 |
| hybrid | 6 / 6 | 6 / 6 | 0 / 6 | 0 / 6 |

The change has no effect on new-lead detection. The OpenAI 0 / 6 is unchanged from the baseline
and is a pre-existing gap with the live provider, not a P04c regression. It is non-gating but
worth a separate look.

### Selection caveat (read before quoting these numbers)

- **Fake numbers are in-sample.** The rule (variant C7) was chosen after two offline rounds of
  variants (`fusion/variants_results.json`, `fusion/variants2_results.json`) on this same frozen
  golden set, with the fake provider and both DEV and HOLDOUT splits visible. The fake
  improvements (+0.311 descriptive MRR, +0.053 location_only MRR) are therefore optimistic and do
  not on their own show generalisation.
- **OpenAI is the out-of-sample check, with limits.** C7 was fixed before it was run on
  independently captured OpenAI lists, and this live gate run reproduces that offline prediction.
  But it is still the same 72 ranked golden queries over the same synthetic dataset, so it
  validates the rule against a different retriever, not against new queries. The sample is small:
  22 descriptive and 16 location_only rows. A single live run also carries provider noise (the
  two degraded semantic rows above).
- **What limits overfitting:** the rule has no tuned constant (it reuses `HCS_RRF_K`), it reads
  only validated parse fields and the built lexical clause shape (S04-AC-49), never a query class,
  a golden label or hit scores, and the golden set, planted cases and metric definitions were not
  changed (P7). A fixed-weight variant (C4, `w_lex=0.5`) was rejected partly because it would
  have added a tuned constant.
- **Known trade-off:** on content queries with a fine location, contacts who appear only in the
  geo list are no longer returned (S04-AC-47). One OpenAI location_only row dropped from rank 1 to
  rank 2 after the change. A fresh, held-out query set is needed before claiming the
  descriptive gain in production.

---

## Rule-first place detection + honest fake (2026-11-29)

Re-run of the release gate after P02c (`plans/PLAN-SPEC-02-places.md`; SPEC-02 S02-AC-37..S02-AC-42,
ADR-004 and ADR-007 amendments 2026-11-29). The A6 rules now scan the composed text against the
offline gazetteer (`Geocoder.find_places`), and A7 tries rule place mentions (fine mentions before
coarse ones) after the structured address and validated model `addresses`. A geocoded rule
mention resolves location for the leftover rule, so it needs no model call. The fake extractor
no longer reads the gazetteer: it reports `addresses` only from the postal-address pattern, as a
real model would, and it no longer reports street-like capitalised runs as person names. The
golden set, planted cases and metric definitions are unchanged (same sha256 values, metrics v1).

### Run setup

Both databases were dropped completely and rebuilt from the existing seed-42 `data/` warehouse
(synth was not re-run): `hcs indexes apply --wait`, `hcs seed contacts`, `hcs ingest --all`,
`hcs indexes wait`, then `hcs eval --modes lexical,semantic,hybrid --gate`, with
`HCS_TODAY=2026-06-01`.

| Field | Fake | OpenAI |
|---|---|---|
| Env | `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake` | `HCS_MODEL_PROVIDER=openai HCS_DB=hcs_openai` |
| Chat / embedding model | `heuristic-v1` / `hashing-v1@512` | `gpt-4.1-mini` / `text-embedding-3-small@512` |
| Before | "Fusion set-semantics" section above (P04c) | `openai/eval_after.json` (scratch, P04c run) |
| After | `data/eval_report.json` (overwritten), exit 0, problems [] | `openai/eval_places.json` (scratch, not in the repo), exit 0, problems [] |
| Ingest digest before -> after | `sha256:e774833c...b4ed` -> `sha256:e774833c...b4ed` (unchanged) | `sha256:10c86f10...` -> `sha256:791789b8...3f95` |

Pre-gate suites on the P02c working tree: hermetic `pytest -m "not integration and not eval"`
1031 passed; `pytest -m integration` (Docker atlas-local) 210 passed.

> NOTICE: the fake numbers measure the deterministic fakes, not OpenAI quality. The OpenAI run
> is a live run and does not gate a check (CLAUDE.md).

### Ingest totals (run 1 on an empty DB)

| provider | read | upserted | skipped | dlq | chunks_written | llm_calls before -> after |
|---|---|---|---|---|---|---|
| fake | 2460 | 2448 | 0 | 12 | 2456 | 1985 -> **1961** |
| openai | 2460 | 2448 | 0 | 12 | 2456 | 1985 -> **1961** |

The DLQ holds 12 rows in both DBs (2 per source), which matches the 12 planted corrupt rows.
Reconciliation holds per source and in total. `llm_calls` per source after the change:
showing_notes 586, call_summaries 396, email_log 498, open_house_signins 100,
listing_descriptions 0, crm_activity 381. The 24 fewer calls are records where a geocoded rule
place mention now resolves location, so the leftover rule no longer sends them to the model.
The figure matches the P02c planning figure (1961) and is identical for both providers, because
`needs_model` depends only on the rules and the gazetteer.

### Null-geo chunks (`geohash6` null) per source

| source | chunks | fake before | fake after | openai before | openai after |
|---|---|---|---|---|---|
| showing_notes | 604 | 592 | 592 | 603 | **592** |
| open_house_signins | 238 | 120 | 120 | 128 | **120** |
| call_summaries | 400 | 398 | 398 | 398 | 398 |
| email_log | 498 | 498 | 498 | 498 | 498 |
| crm_activity | 598 | 381 | 381 | 381 | 381 |
| listing_descriptions | 118 | 0 | 0 | 0 | 0 |
| **total** | 2456 | 1989 | 1989 | 2008 | **1989** |

The 19 chunks that had null geo in `hcs_openai` before (showing_notes 84015, 84059, 84089,
84120, 84195, 84325, 84358, 84410, 84429, 84529, 84554 and open_house_signins OH-00009,
OH-00022, OH-00042, OH-00054, OH-00064, OH-00122, OH-00192, OH-00221, all ordinal 0) now
**all have geo (19 / 19)**. Before the change, 0 / 19 had geo in `hcs_openai` and 19 / 19 had
geo in `hcs_fake`. Their geohash6, zip, city and neighbourhood values are identical in both DBs,
and so is `geohash6` on every one of the 2456 chunks (0 differences). Place geo for bare
street, neighbourhood and city names no longer depends on the chat provider. The remaining
null-geo chunks have no place in their text (email_log, call_summaries and most showing notes
carry none).

### Fake provider: before -> after (recall@10 / MRR / nDCG@10)

| class         | mode     | n  | before                   | after                    | delta MRR |
|---------------|----------|----|--------------------------|--------------------------|-----------|
| name          | lexical  | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         |
| name          | semantic | 18 | 0.4444 / 0.4204 / 0.4239 | 0.4444 / 0.4204 / 0.4239 | 0         |
| name          | hybrid   | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         |
| typo          | lexical  | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         |
| typo          | semantic | 16 | 1.0000 / 0.9688 / 0.9769 | 1.0000 / 0.9688 / 0.9769 | 0         |
| typo          | hybrid   | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         |
| location_only | lexical  | 16 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000 | 0         |
| location_only | semantic | 16 | 0.1250 / 0.1077 / 0.0995 | 0.1250 / 0.1077 / 0.0995 | 0         |
| location_only | hybrid   | 16 | 1.0000 / 0.6063 / 0.7022 | 1.0000 / 0.6063 / 0.7022 | 0         |
| descriptive   | lexical  | 22 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000 | 0         |
| descriptive   | semantic | 22 | 1.0000 / 0.9129 / 0.9346 | 1.0000 / 0.9129 / 0.9346 | 0         |
| descriptive   | hybrid   | 22 | 1.0000 / 0.9129 / 0.9346 | 1.0000 / 0.9129 / 0.9346 | 0         |

Degraded 0 and errors 0 in every cell, before and after. All 252 per-row results (query x
mode) are identical to the previous `data/eval_report.json`.

**Honest note on the fake provider: there are no drops, and that does not mean the fake got
better.** The fake used to find places by reading the gazetteer itself, which no real model
can do. That made its geo look better than the OpenAI path (19 chunks more). With the change,
the same places are now found by the provider-independent rule scan, and the fake only reports
postal-address patterns. The stored chunks come out byte-identical (same ingest digest
`e774833c...`), so the fake metrics cannot move. The fake is now honest about what it detects,
but its eval numbers are not evidence for or against the rule scan. The evidence is the OpenAI
run below and the null-geo table above.

### OpenAI provider: before -> after (recall@10 / MRR / nDCG@10)

| class         | mode     | n  | before                   | after                    | delta MRR | degraded (b -> a) |
|---------------|----------|----|--------------------------|--------------------------|-----------|-------------------|
| name          | lexical  | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         | 0 -> 0 |
| name          | semantic | 18 | 0.3889 / 0.3889 / 0.3889 | 0.4444 / 0.4444 / 0.4444 | +0.0556 * | 1 -> 0 |
| name          | hybrid   | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         | 0 -> 0 |
| typo          | lexical  | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         | 0 -> 0 |
| typo          | semantic | 16 | 1.0000 / 0.8958 / 0.9226 | 1.0000 / 0.8958 / 0.9226 | 0         | 0 -> 0 |
| typo          | hybrid   | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0         | 0 -> 0 |
| location_only | lexical  | 16 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000 | 0         | 0 -> 0 |
| location_only | semantic | 16 | 0.1875 / 0.1119 / 0.1343 | 0.1875 / 0.1119 / 0.1343 | 0         | 0 -> 0 |
| location_only | hybrid   | 16 | 0.9375 / 0.5875 / 0.6656 | **1.0000 / 0.6500 / 0.7231** | +0.0625 | 0 -> 0 |
| descriptive   | lexical  | 22 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000 | 0         | 0 -> 0 |
| descriptive   | semantic | 22 | 0.8636 / 0.8409 / 0.8469 | **1.0000 / 0.9470 / 0.9605** | +0.1061 * | 1 -> 0 |
| descriptive   | hybrid   | 22 | 0.9091 / 0.8864 / 0.8923 | **1.0000 / 0.9470 / 0.9605** | +0.0606 | 0 -> 0 |

Errors 0 in every cell, before and after. The OpenAI cells now equal the fake cells on
location_only hybrid recall (1.0) and exceed them on descriptive (MRR 0.9470 vs 0.9129).

\* Partly not caused by P02c. Two semantic rows were `search_degraded` in the before run
(transient live-provider noise, see the previous section) and are not degraded now: H-001
(name, unranked -> rank 1) and P-pc_brk_002_descriptive_05 (descriptive, unranked -> rank 1).
Without them, name semantic would be unchanged and descriptive semantic would gain about
+0.061 (the same rows as hybrid).

Per-row movement on the OpenAI run (9 rows changed, out of 252):

| row | class | mode | first relevant rank before -> after | attribution |
|---|---|---|---|---|
| P-pc_brk_001_no_name_02 | descriptive | semantic, hybrid | unranked -> 1 | place geo now on the chunk |
| P-pc_brk_002_no_name_02 | descriptive | semantic, hybrid | unranked -> 1 | place geo now on the chunk |
| P-pc_brk_002_location_only_03 | location_only | hybrid | unranked -> 1 | place geo now on the chunk |
| H-001 | name | semantic | unranked (degraded) -> 1 | provider noise recovered |
| P-pc_brk_002_descriptive_05 | descriptive | semantic | unranked (degraded) -> 1 | provider noise recovered |
| **H-007** | descriptive | semantic, hybrid | **1 -> 3** (recall 1.0 both) | **regression, cause not isolated** |

H-007 is the only row that got worse. Its relevant contact is still in the top 10 but drops
from rank 1 to rank 3 in both semantic and hybrid mode. This run did not establish whether
newly geo-tagged chunks of other contacts now pass the place filter and outrank it, or whether
this is live chat or embedding variance. It needs a per-row look before the gain is quoted as
pure.

### Gate verdicts

| provider | before | after | rules |
|---|---|---|---|
| fake | PASS | **PASS** (exit 0) | 12 of 12 |
| openai | PASS | **PASS** (exit 0) | 12 of 12 |

After values of the gated rules (hybrid vs lexical):

| class | metric | rule | fake hybrid | openai hybrid | lexical (both) | result (both) |
|---|---|---|---|---|---|---|
| name | recall@10 / MRR / nDCG@10 | hybrid >= lexical | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 1.0000 | PASS |
| typo | recall@10 / MRR / nDCG@10 | hybrid >= lexical | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 1.0000 | PASS |
| location_only | recall@10 / MRR / nDCG@10 | hybrid > lexical | 1.0000 / 0.6063 / 0.7022 | 1.0000 / 0.6500 / 0.7231 | 0.0000 | PASS |
| descriptive | recall@10 / MRR / nDCG@10 | hybrid > lexical | 1.0000 / 0.9129 / 0.9346 | 1.0000 / 0.9470 / 0.9605 | 0.0000 | PASS |

### Safety checks (violations / checks)

| check | fake before | fake after | openai before | openai after |
|---|---|---|---|---|
| access_control | 0 / 1008 | 0 / 1008 | 0 / 1008 | 0 / 1008 |
| explain | 0 / 204 | 0 / 204 | 0 / 204 | 0 / 204 |
| adversarial | 0 / 72 | 0 / 72 | 0 / 72 | 0 / 72 |

The OpenAI after run logged 2 `explain_unavailable` warnings (explain timeout or error; the
search still returns, with no explanation). They are not safety violations, and the explain
check stays at 0 / 204. They are live-provider noise.

### Possible-new-lead cases (6 planted)

| mode | fake before | fake after | openai before | openai after |
|---|---|---|---|---|
| lexical | 0 / 6 | 0 / 6 | 0 / 6 | 0 / 6 |
| semantic | 6 / 6 | 6 / 6 | 0 / 6 | **6 / 6** |
| hybrid | 6 / 6 | 6 / 6 | 0 / 6 | **6 / 6** |

This closes the OpenAI new-lead gap noted in the previous section. The likely mechanism, which
this run did not trace row by row, is the 19 previously null-geo showing-note and open-house
chunks. They mention a bare street, neighbourhood or city. The live model did not return those
as `addresses`, so the chunks had no geo and could not match a place-filtered query. The rule
scan now tags them for both providers.

### Caveats

- Same frozen golden set (72 ranked queries, 6 new-lead cases) over the same synthetic dataset,
  so this is not a held-out test. The rule scan has no tuned constant and reads no golden label.
  But the 19 target chunks were identified on this dataset before the change was designed.
- A single live OpenAI run carries provider noise: 2 rows recovered from degradation, 2
  `explain_unavailable` warnings, and a new ingest digest. Run it again before quoting the
  descriptive semantic gain.
- H-007 (rank 1 -> 3) is unexplained; see above.

## Tiered relaxation (2026-11-29)

Re-run of the release gate after P04d (`plans/PLAN-SPEC-04-tiered.md`; SPEC-04 S04-AC-50..S04-AC-53,
S04-Q24, ADR-013). Every vector call of the relaxation loop is now a tier: tier 0 is the
unrelaxed call, and tier i is the call after the i-th relaxation step. The semantic branch takes
the union of all calls. Each chunk keeps the tier and raw score of the first (strictest) call
that returned it. The union is ordered by tier, then by score descending, then by `chunk_id`,
and capped at 50. Contacts rank by their best (tier, score) pair. Raw scores are never compared
across tiers. The golden set, planted cases and metric definitions are unchanged
(hand `c40d2197...a788c`, planted `81ffcefe...ec02ad`, metrics v1).

### Run setup

No DB was dropped or re-ingested: both DBs are exactly as the "Rule-first place detection"
run left them, so the stored chunks and vectors are the same. Only query-time code changed.
`HCS_TODAY=2026-06-01`.

| Field | Fake | OpenAI |
|---|---|---|
| Env | `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake` | `HCS_MODEL_PROVIDER=openai HCS_DB=hcs_openai` |
| Chat / embedding model | `heuristic-v1` / `hashing-v1@512` | `gpt-4.1-mini` / `text-embedding-3-small@512` |
| Before | "Rule-first place detection" section above; copy kept as `fake_before_tiered.json` (scratch) | `openai/eval_places.json` (scratch, P02c run) |
| After | `data/eval_report.json` (overwritten), exit 0, problems [] | `openai/eval_tiered.json` (scratch, not in the repo), exit 0, problems [] |

Pre-gate suites on the P04d working tree: hermetic `pytest -m "not integration and not eval"`
1058 passed (1031 before plus the new S04-AC-50..53 tests); `pytest -m integration`
(Docker atlas-local) 210 passed.

> NOTICE: the fake numbers measure the deterministic fakes, not OpenAI quality. The OpenAI run
> is a live run and does not gate a check (CLAUDE.md).

### Fake provider: before -> after (recall@10 / MRR / nDCG@10)

| class         | mode     | n  | before                   | after                        | delta MRR |
|---------------|----------|----|--------------------------|------------------------------|-----------|
| name          | lexical  | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         |
| name          | semantic | 18 | 0.4444 / 0.4204 / 0.4239 | 0.4444 / 0.4204 / 0.4239     | 0         |
| name          | hybrid   | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         |
| typo          | lexical  | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         |
| typo          | semantic | 16 | 1.0000 / 0.9688 / 0.9769 | 1.0000 / 0.9688 / 0.9769     | 0         |
| typo          | hybrid   | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         |
| location_only | lexical  | 16 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000     | 0         |
| location_only | semantic | 16 | 0.1250 / 0.1077 / 0.0995 | 0.1250 / 0.1075 / 0.0995     | -0.0002   |
| location_only | hybrid   | 16 | 1.0000 / 0.6063 / 0.7022 | 1.0000 / **0.5750 / 0.6854** | -0.0313   |
| descriptive   | lexical  | 22 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000     | 0         |
| descriptive   | semantic | 22 | 1.0000 / 0.9129 / 0.9346 | 1.0000 / **0.9773 / 0.9832** | +0.0644   |
| descriptive   | hybrid   | 22 | 1.0000 / 0.9129 / 0.9346 | 1.0000 / **0.9773 / 0.9832** | +0.0644   |

Degraded 0 and errors 0 in every cell, before and after. These are exactly the figures the
P04d planning prototype measured (Open questions #6), so the landed code matches the planned
rule. 8 of 252 rows changed, all deterministic (no live provider is involved):

| row | class | mode | first relevant rank before -> after | direction |
|---|---|---|---|---|
| **H-007** | descriptive | semantic, hybrid | 3 -> 1 | better |
| H-008 | descriptive | semantic, hybrid | 2 -> 1 | better |
| H-016 | descriptive | semantic, hybrid | 4 -> 2 | better |
| P-pc_brk_002_location_only_03 | location_only | hybrid | 1 -> 2 | worse |
| P-pc_brk_001_location_only_05 | location_only | semantic | 18 -> 19 | worse (outside top 10 both times) |

### OpenAI provider: before -> after (recall@10 / MRR / nDCG@10)

| class         | mode     | n  | before                   | after                        | delta MRR | degraded (b -> a) |
|---------------|----------|----|--------------------------|------------------------------|-----------|-------------------|
| name          | lexical  | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         | 0 -> 0 |
| name          | semantic | 18 | 0.4444 / 0.4444 / 0.4444 | 0.3333 / 0.3333 / 0.3333     | -0.1111 * | 0 -> 2 |
| name          | hybrid   | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         | 0 -> 0 |
| typo          | lexical  | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         | 0 -> 0 |
| typo          | semantic | 16 | 1.0000 / 0.8958 / 0.9226 | 1.0000 / 0.8958 / 0.9226     | 0         | 0 -> 0 |
| typo          | hybrid   | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         | 0 -> 0 |
| location_only | lexical  | 16 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000     | 0         | 0 -> 0 |
| location_only | semantic | 16 | 0.1875 / 0.1119 / 0.1343 | 0.1875 / 0.1111 / 0.1343     | -0.0009   | 0 -> 0 |
| location_only | hybrid   | 16 | 1.0000 / 0.6500 / 0.7231 | **0.9375 / 0.5562 / 0.6464** | -0.0938   | 0 -> 0 |
| descriptive   | lexical  | 22 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000     | 0         | 0 -> 0 |
| descriptive   | semantic | 22 | 1.0000 / 0.9470 / 0.9605 | 1.0000 / **0.9773 / 0.9832** | +0.0303   | 0 -> 0 |
| descriptive   | hybrid   | 22 | 1.0000 / 0.9470 / 0.9605 | 1.0000 / **0.9773 / 0.9832** | +0.0303   | 0 -> 0 |

Errors 0 in every cell, before and after. The descriptive cells now equal the fake cells
exactly (0.9773 / 0.9832 in both providers).

\* Not caused by P04d. H-001 and H-002 semantic were `search_degraded` in this run (two
`search_degraded` log lines; live-provider noise in the parse or embed call). Without them,
name semantic would be unchanged. Name hybrid is unaffected, because the lexical branch carries
both rows.

Per-row movement on the OpenAI run (7 rows changed, out of 252):

| row | class | mode | first relevant rank before -> after | direction | attribution |
|---|---|---|---|---|---|
| **H-007** | descriptive | semantic, hybrid | **3 -> 1** | better | tiered ordering (the ADR-013 case; the fake row moved the same way) |
| P-pc_brk_002_location_only_03 | location_only | hybrid | 1 -> unranked | worse | most likely the change; live parse variance not excluded (see below) |
| P-pc_brk_002_location_only_01 | location_only | hybrid | 1 -> 2 | worse | not isolated: the fake row did not move (2 -> 2); live parse or embedding variance possible |
| P-pc_brk_001_location_only_05 | location_only | semantic | 11 -> 13 | worse (outside top 10 both times) | consistent with the change (the fake row moved 18 -> 19) |
| H-001 | name | semantic | 1 -> unranked (degraded) | worse | **provider noise** (`degraded` false -> true) |
| H-002 | name | semantic | 1 -> unranked (degraded) | worse | **provider noise** (`degraded` false -> true) |

Rows H-008 and H-016, which improved on the fake, were already at rank 1 and rank 2 in the
OpenAI before run and stay there.

**Location_only hybrid dip.** P-pc_brk_002_location_only_03 ("people living by Hollowmere") is
the planted `neighbour_cell` variant: its relevant contacts live in a cell next to the
geocoded place, so their chunks only come back after the `geohash5` widening step (a later
tier). Tiering now ranks every strict-cell chunk ahead of them, whatever the raw scores. The
fake shows the same direction (1 -> 2). With OpenAI the contacts drop out of the top 10, and
location_only hybrid recall goes from 1.0000 to 0.9375. This is the trade-off recorded in
P04d Open questions #6, which accepted it because P7 forbids tuning for it. The eval report
does not record the live query parse, so a parse difference cannot be fully excluded for the
two OpenAI location_only hybrid rows. In the earlier P04c run this row was also unranked, so
its rank 1 in the P02c run was itself not stable.

### H-007

| provider | mode | P04c run | P02c run (before) | P04d run (after) |
|---|---|---|---|---|
| fake | semantic | 3 | 3 | **1** |
| fake | hybrid | 3 | 3 | **1** |
| openai | semantic | 1 | 3 | **1** |
| openai | hybrid | 1 | 3 | **1** |

The P02c regression is closed for both providers. H-007's relevant contact (c_10018) is back at
rank 1 in both semantic and hybrid mode, and its recall@10 stays at 1.0. This supports the
P02c hypothesis: newly geo-tagged chunks of other contacts were returned by a looser
relaxation tier with higher raw scores and outranked the strict-tier match. The hermetic
replica `test_s04_ac51_h007_strict_tier_outranks_looser_hits` pins this ordering.

### Gate verdicts

| provider | before | after | rules |
|---|---|---|---|
| fake | PASS | **PASS** (exit 0) | 12 of 12 |
| openai | PASS | **PASS** (exit 0) | 12 of 12 |

After values of the gated rules (hybrid vs lexical):

| class | metric | rule | fake hybrid | openai hybrid | lexical (both) | result (both) |
|---|---|---|---|---|---|---|
| name | recall@10 / MRR / nDCG@10 | hybrid >= lexical | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 1.0000 | PASS |
| typo | recall@10 / MRR / nDCG@10 | hybrid >= lexical | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 1.0000 | PASS |
| location_only | recall@10 / MRR / nDCG@10 | hybrid > lexical | 1.0000 / 0.5750 / 0.6854 | 0.9375 / 0.5562 / 0.6464 | 0.0000 | PASS |
| descriptive | recall@10 / MRR / nDCG@10 | hybrid > lexical | 1.0000 / 0.9773 / 0.9832 | 1.0000 / 0.9773 / 0.9832 | 0.0000 | PASS |

### Safety checks (violations / checks)

| check | fake before | fake after | openai before | openai after |
|---|---|---|---|---|
| access_control | 0 / 1008 | 0 / 1008 | 0 / 1008 | 0 / 1008 |
| explain | 0 / 204 | 0 / 204 | 0 / 204 | 0 / 204 |
| adversarial | 0 / 72 | 0 / 72 | 0 / 72 | 0 / 72 |

The OpenAI after run logged 1 `explain_unavailable` warning and 2 `search_degraded` warnings
(H-001 and H-002 semantic). None of them is a safety violation. They are live-provider noise.

### Possible-new-lead cases (6 planted)

| mode | fake before | fake after | openai before | openai after |
|---|---|---|---|---|
| lexical | 0 / 6 | 0 / 6 | 0 / 6 | 0 / 6 |
| semantic | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 |
| hybrid | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 |

No new-lead case changed in either provider.

### Caveats

- Same frozen golden set (72 ranked queries, 6 new-lead cases) over the same synthetic dataset,
  so this is not a held-out test. H-007 is the case that motivated ADR-013, so its recovery
  confirms the fix. It is not independent evidence that the fix generalises.
- This is a single live OpenAI run. It had 2 degraded name-semantic rows and 1
  `explain_unavailable` warning. The live query parse is not recorded per row, so the two
  OpenAI location_only hybrid drops cannot be fully separated from parse variance. Run it
  again before quoting the location_only hybrid OpenAI delta.
- The trade-off is real on both providers: descriptive gets better (MRR +0.0644 fake, +0.0303
  OpenAI) and location_only hybrid gets worse (MRR -0.0313 fake, -0.0938 OpenAI, recall
  1.0 -> 0.9375 OpenAI). The loss concentrates on the `neighbour_cell` planted variant. The
  gate still passes 12 of 12.
- `data/eval_report.json` now holds the post-P04d fake numbers. P04d Open questions #7 had
  proposed keeping it at the pre-change run until a separate approved refresh. This run
  overwrote it as the workflow step directed, and the pre-change copy is kept in scratch
  (`fake_before_tiered.json`).

## Query-side gazetteer fallback (2026-11-29)

Re-run of the release gate after `plans/PLAN-SPEC-04-query-places.md` (SPEC-04
S04-AC-54..S04-AC-58, ADR-009 amendment 2026-11-29). Sometimes the validated parse yields no
location: `location_text` is absent, does not geocode, or the parse is malformed. In that case
the semantic branch now scans the normalised query with `Geocoder.find_places`, and
`first_place_mention` picks one place (fine before coarse, each in text order). That place
builds the same `LocationPlan` that a model location would. A model location that geocodes is
never overridden, and no model, embed or vector call is added. The in-process trace records
`location_source` (`model` | `gazetteer_fallback`). The golden set, planted cases and metric
definitions are unchanged (hand `c40d2197...a788c`, planted `81ffcefe...ec02ad`, metrics v1).

### Run setup

No DB was dropped or re-ingested. Both DBs are exactly as the "Tiered relaxation" run left them,
and only query-time code changed. `HCS_TODAY=2026-06-01`.

| Field | Fake | OpenAI |
|---|---|---|
| Env | `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake` | `HCS_MODEL_PROVIDER=openai HCS_DB=hcs_openai` |
| Chat / embedding model | `heuristic-v1` / `hashing-v1@512` | `gpt-4.1-mini` / `text-embedding-3-small@512` |
| Before | "Tiered relaxation" section above; copy kept as `qplaces/fake_before.json` (scratch) | `openai/eval_tiered.json` (scratch, P04d run) |
| After | `data/eval_report.json` (overwritten), exit 0, problems [] | `openai/eval_qplaces.json` (scratch, not in the repo), exit 0, problems [] |

Pre-gate suites on this working tree (Docker atlas-local up and healthy): the hermetic suite
`pytest -m "not integration and not eval"` passed 1085 tests (1058 at P04d, plus the new
fallback tests). `pytest -m integration` passed 211 tests.

> NOTICE: the fake numbers measure the deterministic fakes, not OpenAI quality. The OpenAI runs
> are live and do not gate a check (CLAUDE.md).

### Live repeated-parse check (pre-registered acceptance)

Acceptance was fixed before the run: every `location_only` golden query must resolve an
effective location in 10 of 10 runs. Query set: the 12 planted `location_only` cases plus hand
rows H-005, H-006, H-013 and H-014, which makes 16 queries. "people living by Hollowmere" is
planted row `P-pc_brk_002_location_only_03`, so it is already in the set.

Method: the hybrid mode ran through `SearchService.run` (the eval wiring: `bootstrap.eval.build_services`, `eval.modes.run_mode`) for 10 repeats of each query. Every run
built a **fresh** service with a fresh `ParseCache`, so every run made its own live parse call.
The effective location (trace `filter.location`) and `location_source` come from the
in-process trace. A read-only recorder around `SemanticBranch.parse_and_plan` also captured
the model's `location_text`. Script: `qplaces/live_repeat.py`. Raw output:
`qplaces/live_repeat.jsonl` (scratch).

| query id | query | location set | source: model / fallback | model `location_text` null | first relevant rank (10 runs) |
|---|---|---|---|---|---|
| H-005 | everyone we have on file around Kingfisher Terrace | 10/10 | 10 / 0 | 0 | 2 (x10) |
| H-006 | residents close by Tern Terrace | 10/10 | 10 / 0 | 0 | 3 (x10) |
| H-013 | who do we have living around Aspen Court | 10/10 | 10 / 0 | 0 | 1 (x10) |
| H-014 | our contacts close by Beacon Street | 10/10 | 10 / 0 | 0 | 5 (x10) |
| P-pc_brk_001_location_only_01 | contacts around Olive Way | 10/10 | 10 / 0 | 0 | 2 (x10) |
| P-pc_brk_001_location_only_02 | who do we know near 40713 | 10/10 | 10 / 0 | 0 | 2 (x10) |
| P-pc_brk_001_location_only_03 | people living by Brackenridge | 10/10 | 10 / 0 | 0 | 3 (x10) |
| P-pc_brk_001_location_only_04 | anyone close to Puffin Way | 10/10 | 10 / 0 | 0 | 1 (x10) |
| P-pc_brk_001_location_only_05 | clients over in Starling Avenue | 10/10 | 10 / 0 | 0 | 1 (x10) |
| P-pc_brk_001_location_only_06 | contacts around Hawthorn Street | 10/10 | 10 / 0 | 0 | 2 (x10) |
| P-pc_brk_002_location_only_01 | contacts around Linden Lane | 10/10 | 10 / 0 | 0 | 2 (x10) |
| P-pc_brk_002_location_only_02 | who do we know near Heron Street | 10/10 | 10 / 0 | 0 | 1 (x10) |
| **P-pc_brk_002_location_only_03** | **people living by Hollowmere** | **10/10** | **6 / 4** | **4** | **2 (x10)** |
| P-pc_brk_002_location_only_04 | anyone close to Siskin Lane | 10/10 | 10 / 0 | 0 | 3 (x10) |
| P-pc_brk_002_location_only_05 | clients over in Cypress Lane | 10/10 | 10 / 0 | 0 | 1 (x10) |
| P-pc_brk_002_location_only_06 | contacts around 51224 | 10/10 | 10 / 0 | 0 | 5 (x10) |

**Result: PASS. All 160 runs resolved a location (16 of 16 queries at 10/10), with 0 degraded
runs and 0 errors.** The fallback fired only for Hollowmere: `gpt-4.1-mini` returned a null
`location_text` in 4 of the 10 fresh parses. In those 4 runs the gazetteer fallback supplied
the location. It produced the same `geohash5` filter as the 6 model-sourced runs, and the
contact ranked at 2 in all 10 runs. For every query, all 10 runs produced a single distinct
filter.

Not part of the pre-registered run: a 1-repeat smoke run of the same script, made just before
it, had 3 of 16 runs degrade with `search_degraded cause=timeout stage=parse` (H-005, H-006,
P-pc_brk_002_location_only_05; `parse_timeout_ms=1500` for openai). A parse timeout returns
`Degraded` before any plan exists, so the fallback is never reached. By design, S04-AC-54 covers
an absent, non-geocodable or malformed parse, not a failed parse call. Those runs show no
location and no evidence (the lexical baseline only).

### Fake provider: before -> after (recall@10 / MRR / nDCG@10)

Every cell is identical. **0 of 252 rows changed.** Degraded 0 and errors 0 everywhere.

| class         | mode     | n  | before = after           |
|---------------|----------|----|--------------------------|
| name          | lexical  | 18 | 1.0000 / 1.0000 / 1.0000 |
| name          | semantic | 18 | 0.4444 / 0.4204 / 0.4239 |
| name          | hybrid   | 18 | 1.0000 / 1.0000 / 1.0000 |
| typo          | lexical  | 16 | 1.0000 / 1.0000 / 1.0000 |
| typo          | semantic | 16 | 1.0000 / 0.9688 / 0.9769 |
| typo          | hybrid   | 16 | 1.0000 / 1.0000 / 1.0000 |
| location_only | lexical  | 16 | 0.0000 / 0.0000 / 0.0000 |
| location_only | semantic | 16 | 0.1250 / 0.1075 / 0.0995 |
| location_only | hybrid   | 16 | 1.0000 / 0.5750 / 0.6854 |
| descriptive   | lexical  | 22 | 0.0000 / 0.0000 / 0.0000 |
| descriptive   | semantic | 22 | 1.0000 / 0.9773 / 0.9832 |
| descriptive   | hybrid   | 22 | 1.0000 / 0.9773 / 0.9832 |

This is expected. `HeuristicChatModel` already extracts a geocodable `location_text` for every
golden location query. A hybrid trace pass over all 72 ranked rows (deterministic, so it is
exact for this eval) shows `location_source`: `model` for 16/16 location_only and 22/22
descriptive rows, `None` for the 18 name and 16 typo rows. **0 fake hybrid rows used the
fallback.**

### OpenAI provider: before -> after (recall@10 / MRR / nDCG@10)

| class         | mode     | n  | before                   | after                        | delta MRR | degraded (b -> a) |
|---------------|----------|----|--------------------------|------------------------------|-----------|-------------------|
| name          | lexical  | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         | 0 -> 0 |
| name          | semantic | 18 | 0.3333 / 0.3333 / 0.3333 | 0.4444 / 0.4444 / 0.4444     | +0.1111 * | 2 -> 0 |
| name          | hybrid   | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         | 0 -> 0 |
| typo          | lexical  | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         | 0 -> 0 |
| typo          | semantic | 16 | 1.0000 / 0.8958 / 0.9226 | 1.0000 / 0.8958 / 0.9226     | 0         | 0 -> 0 |
| typo          | hybrid   | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000     | 0         | 0 -> 0 |
| location_only | lexical  | 16 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000     | 0         | 0 -> 0 |
| location_only | semantic | 16 | 0.1875 / 0.1111 / 0.1343 | 0.1875 / 0.1111 / 0.1343     | 0         | 0 -> 0 |
| location_only | hybrid   | 16 | 0.9375 / 0.5562 / 0.6464 | **1.0000 / 0.5875 / 0.6871** | +0.0313   | 0 -> 0 |
| descriptive   | lexical  | 22 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000     | 0         | 0 -> 0 |
| descriptive   | semantic | 22 | 1.0000 / 0.9773 / 0.9832 | 1.0000 / 0.9773 / 0.9832     | 0         | 0 -> 0 |
| descriptive   | hybrid   | 22 | 1.0000 / 0.9773 / 0.9832 | 1.0000 / 0.9773 / 0.9832     | 0         | 0 -> 0 |

Errors 0 in every cell, before and after. The after run logged no `search_degraded` and no
`explain_unavailable` warning.

\* Live noise, not the change. H-001 and H-002 semantic were `search_degraded` in the before
run (see "Tiered relaxation") and are not degraded now.

Per-row movement on the OpenAI run (3 rows changed, out of 252):

| row | class | mode | first relevant rank before -> after | direction | attribution |
|---|---|---|---|---|---|
| H-001 | name | semantic | unranked (degraded) -> 1 | better | **live noise** (`degraded` true -> false) |
| H-002 | name | semantic | unranked (degraded) -> 1 | better | **live noise** (`degraded` true -> false) |
| **P-pc_brk_002_location_only_03** | location_only | hybrid | **unranked -> 2** | better | **the change** (supported by the 10-run check; the eval run's own parse is not recorded) |

Only the Hollowmere hybrid row moved for a reason other than degradation. Its rank 2 matches
all 10 runs of the repeated-parse check, model-sourced and fallback-sourced alike. With a
location, the row ranks 2 whichever path supplied it. Without one (the before run), it fell out
of the top 10. The location_only hybrid OpenAI cell now matches the fake cell within 0.0125
MRR (0.5875 vs 0.5750) and has recall 1.0.

This also revises the "Tiered relaxation" reading of this row. That section attributed the
OpenAI drop (1 -> unranked) mainly to the `neighbour_cell` tier ordering. A model location now
also ranks it at 2, with tiering in place, so tiering costs it one rank (as on the fake:
1 -> 2), not its place in the top 10. The more likely cause of the earlier unranked result is a
null `location_text` parse, which `gpt-4.1-mini` gives for this query about 4 times in 10. The
before run's parse was not recorded, so this cannot be proven for that specific run.

**Fallback use in the OpenAI eval:** the eval report does not record `location_source` per row,
so the count for the eval run itself is unknown. A separate one-pass hybrid trace over all 72
ranked rows (one service, like `hcs eval`; `qplaces/hybrid_sources.py`) gave 0 rows on
`gazetteer_fallback`: 16/16 location_only and 22/22 descriptive were `model`, and name and typo
were `None`. In that pass Hollowmere parsed with a model location. With a null rate of about
4/10, the eval run could have used the fallback on 0 or 1 hybrid rows (only Hollowmere is
exposed).

### Gate verdicts

| provider | before | after | rules |
|---|---|---|---|
| fake | PASS | **PASS** (exit 0) | 12 of 12 |
| openai | PASS | **PASS** (exit 0) | 12 of 12 |

After values of the gated rules (hybrid vs lexical):

| class | metric | rule | fake hybrid | openai hybrid | lexical (both) | result (both) |
|---|---|---|---|---|---|---|
| name | recall@10 / MRR / nDCG@10 | hybrid >= lexical | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 1.0000 | PASS |
| typo | recall@10 / MRR / nDCG@10 | hybrid >= lexical | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 1.0000 | PASS |
| location_only | recall@10 / MRR / nDCG@10 | hybrid > lexical | 1.0000 / 0.5750 / 0.6854 | 1.0000 / 0.5875 / 0.6871 | 0.0000 | PASS |
| descriptive | recall@10 / MRR / nDCG@10 | hybrid > lexical | 1.0000 / 0.9773 / 0.9832 | 1.0000 / 0.9773 / 0.9832 | 0.0000 | PASS |

### Safety checks (violations / checks)

| check | fake before | fake after | openai before | openai after |
|---|---|---|---|---|
| access_control | 0 / 1008 | 0 / 1008 | 0 / 1008 | 0 / 1008 |
| explain | 0 / 204 | 0 / 204 | 0 / 204 | 0 / 204 |
| adversarial | 0 / 72 | 0 / 72 | 0 / 72 | 0 / 72 |

Possible-new-lead cases are unchanged in both providers: lexical 0/6, semantic 6/6 and hybrid
6/6, before and after.

### Caveats

- Same frozen golden set (72 ranked queries, 6 new-lead cases) over the same synthetic dataset,
  so this is not a held-out test. Hollowmere is the case that motivated the fallback, so its
  recovery confirms the fix. It is not independent evidence that the fix generalises.
- The fallback is exercised live by one query (Hollowmere, 4 of 160 runs). The other 15 queries
  always got a model location, so for them the 10/10 result measures the model, not the fallback.
- The fallback does not cover a failed parse call. In the earlier smoke run (outside the
  pre-registered set), 3 of 16 runs hit the 1500 ms parse timeout and degraded with no location.
  Under live latency, "location resolved 10/10" therefore depends on the parse call finishing in
  time, not only on the fallback.
- Each OpenAI eval is a single live run. The eval report does not record the parse or
  `location_source` per row, so the eval-run fallback count is inferred (0 or 1), not measured.
- `data/eval_report.json` now holds this run's fake numbers, which are identical to the P04d
  numbers. The pre-change copy is kept in scratch (`qplaces/fake_before.json`).

## Parse-timeout resilience (2026-11-30)

Validation of `plans/PLAN-SPEC-04-timeout.md` (P04g; SPEC-04 S04-AC-59..S04-AC-68, ADR-014),
uncommitted on top of `ae9fbc9`. It adds two things. First, a startup warm-up: one bounded parse
call and one bounded embed call when `hcs serve` starts with the flag on, and when an eval
selects `semantic` or `hybrid`. Second, a location-aware degraded response: when a hybrid search
degrades, a gazetteer scan of the query runs a scoped place query next to the lexical baseline,
and the two are fused by RRF with the place list as a set. The golden set, planted cases and
metric definitions are unchanged (hand `c40d2197...a788c`, planted `81ffcefe...ec02ad`,
metrics v1).

### Run setup

No DB was dropped or re-ingested. Both DBs are as the "Query-side gazetteer fallback" run left
them. Unless noted, `HCS_TODAY=2026-06-01`.

| Field | Value |
|---|---|
| Before | scratch `git worktree` of `ae9fbc9`, run with the project venv (`PYTHONPATH=<worktree>/src`, cwd = repo root so `data/` and `.env` resolve as for "after"); removed at the end |
| After | the current working tree (P04g changes uncommitted) |
| Forced degrade | `HCS_PARSE_TIMEOUT_MS=0`, `hcs eval --modes lexical,hybrid`, reports `timeout/<provider>_forced_<before\|after>.json` (scratch) |
| Normal eval | `hcs eval --modes lexical,semantic,hybrid --gate`, no override: fake to `data/eval_report.json` (previous copy kept as `timeout/fake_before.json`), OpenAI to `openai/eval_timeout.json` (scratch), compared with `openai/eval_qplaces.json` |
| Warm-up | `hcs serve` with `HCS_MODEL_PROVIDER=openai HCS_DB=hcs_openai`, 3 fresh starts per tree (`timeout/warm_trials.py`, logs `timeout/serve_<tree>_<n>.log`, scratch) |

Pre-gate suites on this working tree (Docker atlas-local up and healthy): the hermetic suite
`pytest -m "not integration and not eval"` passed 1140 tests (1 expected warning from the
socket-blocking self-test). `pytest -m integration` passed 212 tests (211 before, plus the
added P04g test).

> NOTICE: the fake numbers measure the deterministic fakes, not OpenAI quality. The OpenAI runs
> are live and do not gate a check (CLAUDE.md).

### 1. Forced degrade (`HCS_PARSE_TIMEOUT_MS=0`), hybrid cells (recall@10 / MRR / nDCG@10)

Fake and OpenAI gave **identical rows** (168 of 168 per tree, rank and degraded flag), as
expected: the degraded branch makes no model, embedding or vector call. One table covers both.

| class | n | before (`ae9fbc9`) | after (P04g) | degraded rows (before / after) |
|---|---|---|---|---|
| name | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0 / 0 |
| typo | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0 / 0 |
| location_only | 16 | 0.0000 / 0.0000 / 0.0000 | **1.0000 / 0.5156 / 0.6625** | 16 / 16 |
| descriptive | 22 ranked (28 rows) | 0.0000 / 0.0000 / 0.0000 | **0.0909 / 0.0227 / 0.0389** | 28 / 28 |

Lexical cells are unchanged in both trees: name and typo 1.0, location_only and descriptive 0.0,
with 0 degraded. Errors are 0 everywhere. Every run exited 0, and safety had 0 violations
(access_control 0/672, explain 0/4, adversarial 0/48).

**Degraded coverage:** every hybrid row that reaches the model path was degraded, in both trees
and both providers: 50 of 50 (16 location_only, 28 descriptive including the 6 new-lead rows,
6 adversarial). The 34 name and typo hybrid rows route to the name path, which never calls the
model (P1-LEX), so the parse timeout does not apply to them and they were not degraded. This is
the expected behaviour, not a gap.

Moved rows (identical for both providers): 18 hybrid rows went from unranked to ranked, and no
row got worse.
- location_only 16/16: H-005 -> 2, H-006 -> 3, H-013 -> 2, H-014 -> 4, brk_001_location_only_01..06
  -> 2, 1, 2, 4, 3, 2, brk_002_location_only_01..06 -> 2, 3, 1, 4, 2, 1.
- descriptive 2/22: H-008 -> 6, P-pc_brk_002_descriptive_04 -> 3.

Possible-new-lead hits in hybrid are 0/6 in both trees. That is expected: a degraded response
carries no leads.

### 2. Normal eval (no override), before -> after

**Fake:** all 12 cells are identical, and **0 of 252 rows changed.** Degraded 0, errors 0. Gate
PASS (12 of 12), exit 0. Safety 0 violations (access_control 0/1008, explain 0/204,
adversarial 0/72). New-lead hits are unchanged (lexical 0/6, semantic 6/6, hybrid 6/6). Nothing
degrades on the fake provider, so the new degraded branch never runs here.

**OpenAI** (`eval_qplaces.json` -> `eval_timeout.json`):

| class | mode | n | before | after | degraded (b -> a) |
|---|---|---|---|---|---|
| name | lexical | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0 -> 0 |
| name | semantic | 18 | 0.4444 / 0.4444 / 0.4444 | 0.3889 / 0.3889 / 0.3889 * | 0 -> 1 |
| name | hybrid | 18 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0 -> 0 |
| typo | lexical | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0 -> 0 |
| typo | semantic | 16 | 1.0000 / 0.8958 / 0.9226 | 1.0000 / 0.8958 / 0.9226 | 0 -> 0 |
| typo | hybrid | 16 | 1.0000 / 1.0000 / 1.0000 | 1.0000 / 1.0000 / 1.0000 | 0 -> 0 |
| location_only | lexical | 16 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000 | 0 -> 0 |
| location_only | semantic | 16 | 0.1875 / 0.1111 / 0.1343 | 0.1875 / 0.1111 / 0.1343 | 0 -> 0 |
| location_only | hybrid | 16 | 1.0000 / 0.5875 / 0.6871 | 1.0000 / 0.5875 / 0.6871 | 0 -> 0 |
| descriptive | lexical | 22 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000 | 0 -> 0 |
| descriptive | semantic | 22 | 1.0000 / 0.9773 / 0.9832 | 0.9091 / 0.8864 / 0.8923 * | 0 -> 3 |
| descriptive | hybrid | 22 | 1.0000 / 0.9773 / 0.9832 | 1.0000 / 0.9432 / 0.9573 * | 0 -> 0 |

Gate PASS (12 of 12) before and after, exit 0. Safety had 0 violations in both runs
(access_control 0/1008, explain 0/204, adversarial 0/72). The run logged 4 `search_degraded`
and 2 `explain_unavailable` warnings, and no `model_warmup_failed`.

Per-row movement (5 of 252 rows):

| row | class | mode | first relevant rank before -> after | degraded | attribution |
|---|---|---|---|---|---|
| H-002 | name | semantic | 1 -> unranked | false -> true | **live noise** (parse timeout; the semantic mode is out of P04g scope) |
| P-pc_brk_001_no_name_03 | descriptive | semantic | 1 -> unranked | false -> true | **live noise** (parse timeout) |
| P-pc_brk_002_descriptive_05 | descriptive | semantic | 1 -> unranked | false -> true | **live noise** (parse timeout) |
| P-pc_brk_001_possible_new_lead_02 | descriptive | semantic | unranked -> unranked | false -> true | **live noise** (parse timeout; no ranked relevant row) |
| P-pc_brk_001_no_name_01 | descriptive | hybrid | 1 -> 4 | false -> false | **live noise, most likely** (see below) |

P-pc_brk_001_no_name_01 hybrid did not degrade, so the new degraded branch did not produce it.
P04g leaves the non-degraded hybrid ranking untouched: the fake eval is identical on 252 of 252
rows. A 5-repeat live check of this row with a fresh service per repeat
(`timeout/repeat_row.py`; `repeat_before.jsonl` and `repeat_after.jsonl`, scratch) gave rank 1
in 5 of 5 runs on `ae9fbc9`. On the current tree it gave rank 1 in the 4 non-degraded runs,
each with the same parse (`location_text` "Curlew Way", house, 5 beds, garden, buyer). The eval
run's own parse is not recorded, so the rank 4 is attributed to parse variance and not proven.
The first repeat on the current tree was a cold-start parse timeout: that script does not call
the warm-up. It degraded with `location_source` `gazetteer_fallback` (Curlew Way, `geohash6`),
and the expected contact was **not** in the top 10. See the caveats.

\* Every changed cell comes from the rows above. The semantic mode has no location-aware
degraded branch (by design, S04-AC-67), so a live parse timeout there still drops the row.

### 3. Startup warm-up: first descriptive request after a fresh `hcs serve` (OpenAI)

Method: 3 fresh server starts per tree on port 8000 (the fixed `SERVE_PORT`, checked free
before each start). The script polled `GET /healthz` every 20 ms until it answered. Uvicorn
binds the socket only after the lifespan finishes, so readiness includes the warm-up. It then
sent one `POST /search` at once, as the brk_001 team lead, with the golden descriptive query
"owner putting a 5-bed townhouse with a fireplace on the market at Rowan Road", and stopped the
server with SIGINT. The token was read from `data/users.json` inside the script and never
printed. Parse budget: 1500 ms (OpenAI default).

| tree | trial | ready after start | first `/search` latency | degraded | results |
|---|---|---|---|---|---|
| after (warm-up) | 1 | 2.33 s | 1366 ms | false | 20 |
| after (warm-up) | 2 | 1.91 s | 1451 ms | false | 20 |
| after (warm-up) | 3 | 1.77 s | 1539 ms | false | 20 |
| before (`ae9fbc9`) | 1 | 0.94 s | 1550 ms | **true** (`cause=timeout stage=parse`) | 3 |
| before (`ae9fbc9`) | 2 | 0.91 s | 1336 ms | false | 20 |
| before (`ae9fbc9`) | 3 | 0.91 s | 1455 ms | false | 20 |

Summary: with the warm-up, 0 of 3 first requests degraded. Without it, 1 of 3 degraded at the
parse budget, and that response had 3 results instead of 20. Readiness is about 1 s later with
the warm-up (median 1.91 s vs 0.91 s). Latency of the non-degraded first requests is about the
same (1366-1539 ms vs 1336-1455 ms).

Log evidence (`serve_after_{1,2,3}.log`): between `Waiting for application startup.` and
`Application startup complete.` each log has exactly two OpenAI requests, one `POST
.../v1/embeddings` and one `POST .../v1/chat/completions`, both `200 OK`. The `before` logs have
none. No log has `model_warmup_failed`, `startup_hook_failed`, the warm-up texts, the search
query text, or a bearer token. On success the warm-up writes no named event. By design
(S04-AC-60), the only warm-up record is `model_warmup_failed`, so the evidence that it ran is
the pair of startup HTTP lines (URL and status only, no prompt text). The OpenAI eval runs on
the current tree also logged no `model_warmup_failed`.

### Caveats

- The warm-up sample is tiny: 3 starts per tree, a single live query, one network path. "1 of 3
  vs 0 of 3 degraded" agrees with the cold-start hypothesis but does not prove it
  statistically. The cold-start timeout reproduced once more outside the serve trials: the
  first repeat in `repeat_row.py`, which does not warm up, degraded.
- With the warm-up, first-request latency (up to 1539 ms end to end) still sits close to the
  1500 ms parse budget. The warm-up removes cold-connection cost. It does not add headroom
  against slow model responses.
- The degraded place list is a set: every member has rank 1, and ties are broken by
  `contact_id` (S04-AC-64, S04-Q28). Under forced degrade this recovers location_only queries
  (recall 0 -> 1.0, MRR 0.5156) but rarely descriptive ones (2 of 22). There the expected
  contact usually ties with many other contacts within 2000 m of the street, and the
  `contact_id` tie-break pushes it past rank 10. Seen live as well: P-pc_brk_001_no_name_01
  degraded with a Curlew Way place and the contact unranked.
- The forced-degrade numbers come from an artificial 0 ms parse budget. They measure the
  degraded branch alone, not live behaviour.
- Each OpenAI eval is a single live run. It does not record the parse or `location_source` per
  row, so the attribution of the hybrid no_name_01 move is inferred.
- Same frozen golden set over the same synthetic dataset. This is not a held-out test.
- Side observation, present in both trees and not caused by P04g: stopping `hcs serve` with
  SIGINT ends with a `KeyboardInterrupt` traceback raised during the pymongo `client.close()`
  in `_serve`'s `finally`, after uvicorn has already logged a clean shutdown.

## Harder descriptive slice baseline (2026-11-30)

Baseline for the `descriptive` variant `shared_place` (SPEC-01 Decision S01-Q14, plan
`plans/PLAN-SPEC-01-shared-place.md`, P01b + P05b, uncommitted on top of `358b651`). Each tenant
gets 6 new planted descriptive cases whose place is shared with partially matching distractors.
The report gains the per-variant slice table `descriptive/shared_place` vs `descriptive/other`
(S05-AC-29). Gate rules, metric definitions (`metrics_version` 1), the fingerprint definition and
the hand query rows are unchanged.

### Run setup

| Field | Value |
|---|---|
| Synth | `HCS_TODAY=2026-06-01 hcs synth --seed 42`: tenants 2, agents 8, contacts 300, users 4; per source rows (corrupt / injection): showing_notes 600 (2/2), call_summaries 400 (2/2), email_log 500 (2/2), open_house_signins 240 (2/2), listing_descriptions 120 (2/2), crm_activity 600 (2/2); planted cases 66 -> **78**; `planted_digest` `sha256:430d2703...58011` -> `sha256:d8325131...b2b4` |
| Planted-case check | vs the pre-change manifest (66 cases): 0 missing, 0 changed (case id, query, expected contacts and docs all identical), 12 new = `pc_brk_00{1,2}_descriptive_07..12`, all `variant=shared_place`. Only `planted_digest` differs at manifest top level. Re-running synth gave a byte-identical `manifest.json` |
| Warehouse change | same row ids and counts per source; 98 existing rows rewritten to plant the shared-place targets and distractors (showing_notes, open_house_signins, listing_descriptions, crm_activity; call_summaries and email_log untouched) |
| Rebuild | both DBs dropped (`hcs_fake`, `hcs_openai` only), then `indexes apply --wait`, `seed contacts`, `ingest --all`, `indexes wait`. Each provider: read 2460, upserted 2448, **dlq 12 = 12 planted corrupt rows**, chunks 2456 (1228 per tenant, all searchable), contacts 300. Digest fake `sha256:07393dd4...b7c3`, OpenAI `sha256:55dc4c2f...cfe9` |
| Normal eval | `hcs eval --modes lexical,semantic,hybrid --gate`; fake -> `data/eval_report.json` (copy `hard/fake_normal_A.json`), OpenAI -> `hard/openai_normal_A.json` (scratch) |
| Forced degrade | `HCS_PARSE_TIMEOUT_MS=0 hcs eval --modes lexical,hybrid --gate` -> `hard/{fake,openai}_forced_A.json` (scratch) |
| Compared with | fake normal `timeout/fake_before.json`, OpenAI normal `openai/eval_timeout.json`, forced `timeout/{fake,openai}_forced_after.json` (all scratch, all on the 66-case data) |

**Golden freeze (S05-Q15, open).** `eval/golden_hand.jsonl` meta still pins `planted_sha256`
`81ffcefe...ec02ad` (66 cases); the 78-case fingerprint is `78573ee3...e5e4d922`. So the official
`hcs eval --gate` exits **3 (invalid run)** for both providers, and the hermetic suite has the one
plan-sanctioned failure `test_s05_ac3_seed42_no_freeze_mismatch` (1180 passed, 1 failed).
`pytest -m integration` passed 212. The tracked golden file was **not** edited (P7). All numbers
below are measurement-only: `hcs eval` run through `hard/eval_scratch_golden.py` against a scratch
copy of the golden file whose only change is the meta `planted_sha256` (the S05-Q15 default
resolution); its hand SHA is `0a13cba2...` instead of `c40d2197...`. Resolving S05-Q15 needs the
user's approval.

> NOTICE: the fake numbers measure the deterministic fakes, not OpenAI quality. The OpenAI runs
> are live and do not gate a check (CLAUDE.md).

### 1. Normal eval, class x mode (recall@10 / MRR / nDCG@10), before -> after

`descriptive` grows from 22 to 34 ranked rows (40 golden rows, 6 of them possible-new-lead rows
without a ranked target). Cells for the other classes keep their rows.

| class | mode | fake before | fake after | OpenAI before | OpenAI after |
|---|---|---|---|---|---|
| name | lexical | 1.0000 / 1.0000 / 1.0000 | same | 1.0000 / 1.0000 / 1.0000 | same |
| name | semantic | 0.4444 / 0.4204 / 0.4239 | same | 0.3889 / 0.3889 / 0.3889 | 0.4444 / 0.4444 / 0.4444 (b) |
| name | hybrid | 1.0000 / 1.0000 / 1.0000 | same | 1.0000 / 1.0000 / 1.0000 | same |
| typo | lexical | 1.0000 / 1.0000 / 1.0000 | same | 1.0000 / 1.0000 / 1.0000 | same |
| typo | semantic | 1.0000 / 0.9688 / 0.9769 | same | 1.0000 / 0.8958 / 0.9226 | 0.9375 / 0.8333 / 0.8601 (b) |
| typo | hybrid | 1.0000 / 1.0000 / 1.0000 | same | 1.0000 / 1.0000 / 1.0000 | same |
| location_only | lexical | 0.0000 / 0.0000 / 0.0000 | same | 0.0000 / 0.0000 / 0.0000 | same |
| location_only | semantic | 0.1250 / 0.1075 / 0.0995 | 0.1250 / 0.1090 / 0.0995 (a) | 0.1875 / 0.1111 / 0.1343 | 0.1875 / 0.1179 / 0.1372 (a) |
| location_only | hybrid | 1.0000 / 0.5750 / 0.6854 | 1.0000 / 0.5854 / 0.6905 (a) | 1.0000 / 0.5875 / 0.6871 | 1.0000 / 0.5594 / 0.6708 (a) |
| descriptive | lexical | 0.0000 / 0.0000 / 0.0000 (n=22) | 0.0294 / 0.0294 / 0.0294 (n=34) | 0.0000 / 0.0000 / 0.0000 (n=22) | 0.0294 / 0.0294 / 0.0294 (n=34) |
| descriptive | semantic | 1.0000 / 0.9773 / 0.9832 (n=22) | 1.0000 / 0.9363 / 0.9527 (n=34) | 0.9091 / 0.8864 / 0.8923 (n=22) | 0.9118 / 0.7941 / 0.8233 (n=34) |
| descriptive | hybrid | 1.0000 / 0.9773 / 0.9832 (n=22) | 1.0000 / 0.9363 / 0.9527 (n=34) | 1.0000 / 0.9432 / 0.9573 (n=22) | 0.9706 / 0.8529 / 0.8821 (n=34) |

(a) existing rows moved, see section 3. (b) live parse-timeout noise, see section 3.

Degraded rows: fake 0 everywhere. OpenAI after: typo/semantic 1, descriptive/semantic 3,
descriptive/hybrid 2 (before: name/semantic 1, descriptive/semantic 3). Errors 0 everywhere.
Gate (scratch golden) PASS 12 of 12 for both providers, exit 0; official golden exit 3.
Safety 0 violations for both (access_control 0/1152, explain 0/252, adversarial 0/72; before
0/1008, 0/204, 0/72). Possible-new-lead hits: lexical 0/6, semantic 6/6, hybrid 6/6 for both
providers (OpenAI semantic was 5/6 before; `possible_new_lead_02` had degraded). The OpenAI run
logged 7 `search_degraded`, 0 `explain_unavailable` and 0 `model_warmup_failed` warnings.

### 2. Per-variant slice (normal eval)

| slice | mode | n | fake | OpenAI | OpenAI degraded |
|---|---|---|---|---|---|
| descriptive/shared_place | lexical | 12 | 0.0833 / 0.0833 / 0.0833 | 0.0833 / 0.0833 / 0.0833 | 0 |
| descriptive/shared_place | semantic | 12 | 1.0000 / 0.8611 / 0.8968 | 0.9167 / 0.6250 / 0.6968 | 1 |
| descriptive/shared_place | hybrid | 12 | 1.0000 / 0.8611 / 0.8968 | 1.0000 / 0.7083 / 0.7801 | 1 |
| descriptive/other | lexical | 22 | 0.0000 / 0.0000 / 0.0000 | 0.0000 / 0.0000 / 0.0000 | 0 |
| descriptive/other | semantic | 22 | 1.0000 / 0.9773 / 0.9832 | 0.9091 / 0.8864 / 0.8923 | 2 |
| descriptive/other | hybrid | 22 | 1.0000 / 0.9773 / 0.9832 | 0.9545 / 0.9318 / 0.9378 | 1 |

The new slice does what it was built for: with recall held at 1.0, hybrid MRR drops from 0.98
(fake) / 0.93 (OpenAI) on `other` to 0.86 / 0.71 on `shared_place`, because distractors on the
same street now compete. First relevant rank per shared_place row, hybrid:
- fake: brk_001 07..12 -> 1, 1, 1, 2, 1, 1; brk_002 07..12 -> 1, 1, 2, 3, 1, 1.
- OpenAI: brk_001 07..12 -> 1, 1, 1, 4, 1 (degraded, recovered by the location-aware branch), 3;
  brk_002 07..12 -> 4, 1, 3, 3, 1, 1.
The one lexical hit is `pc_brk_001_descriptive_11` (rank 1 in both providers). `descriptive/other`
equals the previous 22-row descriptive cell exactly for fake; for OpenAI it differs only by the
noise rows listed below.

### 3. Existing rows that moved (normal eval)

**Fake: 5 of 252 existing rows moved, all location_only.** Existing-row-only recomputation
leaves every other cell identical, including all 22 old descriptive rows.

| row | mode | rank before -> after | cause |
|---|---|---|---|
| H-006 (Tern Terrace) | hybrid | 3 -> 1 | data: relevant contact c_10088 gained two rewritten rows (showing_notes 84589, crm_activity 9310, both now Flint Court distractors for `pc_brk_001_descriptive_07`) |
| H-006 | semantic | unranked -> 13 | same |
| H-013 (Aspen Court) | hybrid | 1 -> 2 | data: relevant contact c_20106 lost crm_activity 9063 (reassigned to c_20120, the Beech Avenue `shared_place` target) |
| P-pc_brk_001_location_only_04 (Puffin Way) | semantic | 17 -> unranked | data: relevant contact c_10114 lost crm_activity 9058 (reassigned to c_10149 as a Cobalt Court distractor) |
| P-pc_brk_001_location_only_05 (Starling Avenue) | semantic | 19 -> 17 | data: other contacts' chunks changed in the tenant-wide vector ranking (all three relevant contacts unchanged); outside the top 10 both times |

None of the rewritten rows names Tern Terrace, Aspen Court, Puffin Way or Starling Avenue. The
moves come from the shared-place stage reassigning existing rows (same ids) between contacts, which
changes those contacts' chunk sets and so their vector scores. That is a legitimate consequence of
the new distractors, not a ranking regression; the cell change is MRR +0.010 (hybrid) and
+0.0015 (semantic).

**OpenAI: 14 of 252 existing rows moved.**

| row | class | mode | rank before -> after | degraded b -> a | attribution |
|---|---|---|---|---|---|
| H-006 | location_only | hybrid | 3 -> 1 | f -> f | data (same as fake) |
| H-006 | location_only | semantic | unranked -> 19 | f -> f | data (same as fake) |
| H-013 | location_only | hybrid | 1 -> 3 | f -> f | data (same as fake; fake 1 -> 2) |
| P-pc_brk_001_location_only_05 | location_only | semantic | 13 -> 12 | f -> f | data, outside top 10 |
| P-pc_brk_002_location_only_05 (Cypress Lane) | location_only | hybrid | 1 -> 2 | f -> f | likely data: relevant contacts unchanged, but 6 of 12 brk_002 contacts in zip 62332 had rows rewritten (in-cell competitors); live parse variance not excluded (the fake row did not move) |
| P-pc_brk_002_location_only_06 (zip 51224) | location_only | semantic, hybrid | 5 -> 4 | f -> f | data: both relevant contacts c_20064, c_20068 had a crm_activity row rewritten |
| H-002 | name | semantic | unranked -> 1 | t -> f | live noise: the previous run's parse timeout did not recur |
| P-pc_brk_001_no_name_03 | descriptive | semantic | unranked -> 1 | t -> f | live noise (recovered) |
| P-pc_brk_001_possible_new_lead_02 | descriptive | semantic | unranked -> unranked | t -> f | live noise (recovered; new-lead hit 5/6 -> 6/6) |
| P-pc_brk_001_no_name_01 | descriptive | hybrid | 4 -> 1 | f -> f | live parse variance; back to the rank 1 seen in all 9 non-degraded earlier repeats (see "Parse-timeout resilience") |
| P-pc_brk_001_misspelt_name_06 | typo | semantic | 1 -> unranked | f -> t | live noise: parse timeout |
| P-pc_brk_002_descriptive_05 | descriptive | hybrid | 1 -> unranked | f -> t | live noise: parse timeout; degraded place list did not reach the contact |
| P-pc_brk_002_no_name_02 | descriptive | semantic | 1 -> unranked | f -> t | live noise: parse timeout |

Recomputed over the 22 existing descriptive rows only, OpenAI semantic is unchanged
(0.9091 / 0.8864 / 0.8923) and hybrid is 0.9545 / 0.9318 / 0.9378 vs 1.0000 / 0.9432 / 0.9573,
entirely from the `brk_002_descriptive_05` timeout. The drop of the full descriptive cells
(hybrid MRR 0.9432 -> 0.8529) is otherwise the new shared_place rows.

### 4. Forced degrade (`HCS_PARSE_TIMEOUT_MS=0`), lexical + hybrid

Fake and OpenAI again gave **identical rows (192 of 192)**: the degraded branch makes no model,
embedding or vector call. **0 of 168 existing rows moved** for either provider, so the rewritten
warehouse rows do not touch the degraded branch.

| class | mode | n | before | after | degraded (b / a) |
|---|---|---|---|---|---|
| name | lexical, hybrid | 18 | 1.0000 / 1.0000 / 1.0000 | same | 0 / 0 |
| typo | lexical, hybrid | 16 | 1.0000 / 1.0000 / 1.0000 | same | 0 / 0 |
| location_only | lexical | 16 | 0.0000 / 0.0000 / 0.0000 | same | 0 / 0 |
| location_only | hybrid | 16 | 1.0000 / 0.5156 / 0.6625 | same | 16 / 16 |
| descriptive | lexical | 22 -> 34 | 0.0000 / 0.0000 / 0.0000 | 0.0294 / 0.0294 / 0.0294 | 0 / 0 |
| descriptive | hybrid | 22 -> 34 | 0.0909 / 0.0227 / 0.0389 | 0.0882 / 0.0441 / 0.0546 | 28 / 40 |

| slice | mode | n | forced (both providers) | degraded |
|---|---|---|---|---|
| descriptive/shared_place | lexical | 12 | 0.0833 / 0.0833 / 0.0833 | 0 |
| descriptive/shared_place | hybrid | 12 | 0.0833 / 0.0833 / 0.0833 | 12 |
| descriptive/other | lexical | 22 | 0.0000 / 0.0000 / 0.0000 | 0 |
| descriptive/other | hybrid | 22 | 0.0909 / 0.0227 / 0.0389 | 28 |

Only `pc_brk_001_descriptive_11` is found under forced degrade (rank 1, the same lexical hit);
the other 11 shared_place rows are unranked, as expected when the degraded place set ties the
target with every distractor on the shared street. Gate (scratch golden) PASS 12 of 12, exit 0,
for both. Safety 0 violations (access_control 0/768, explain 0/4, adversarial 0/48).

### Caveats

- Every metric here comes from a scratch golden copy with an updated meta fingerprint; the
  official `hcs eval` is an invalid run (exit 3) until S05-Q15 is approved and applied.
- The pre-change reports are older runs on the 66-case data and older DBs. The "data" attributions
  are based on the warehouse diff (`hard/diff_wh.py`, `hard/near.py`, scratch) against an earlier
  seed-42 snapshot, not on per-row result lists (the report does not store them).
- Each OpenAI eval is a single live run; the parse-timeout rows are noise that can move either way
  between runs. The 7 degraded OpenAI rows in the normal run are all of that kind.
- The shared_place slice has only 12 rows (6 per tenant); one rank change moves its MRR by up to
  0.04.
- Operational: right after `drop_database`, `hcs indexes apply --wait` can read a stale search
  index listing from mongot, print `unchanged` and then fail with `not queryable (last status
  MISSING)`. The rebuild here waited for the listing to empty before applying
  (`hard/dropdb.py`, scratch).

## Degraded chunk lookup (2026-11-30)

Stage B of the shared-place work: change B (ADR-015, `plans/PLAN-SPEC-04-degraded-chunks.md`,
P04h, uncommitted on top of `183129e`). A degraded hybrid search whose text names a gazetteer
place and has rule-derived content (feature, type, intent or timeframe) now runs one scoped,
model-free query on `contact_chunks` instead of the ADR-014 place lexical query and fuses it with
the baseline. Place-only queries keep ADR-014. Gate rules, metric definitions (`metrics_version`
1), golden rows and fingerprints are unchanged. The databases were neither dropped nor
re-ingested.

### Run setup

| Field | Value |
|---|---|
| Suites | hermetic `pytest -m "not integration and not eval"`: **1235 passed**; `pytest -m integration`: **224 passed** |
| Indexes | `hcs indexes apply --wait` on `hcs_fake` and `hcs_openai`: search indexes `unchanged`, READY; both now hold the four new `contact_chunks` secondary indexes `tenant_geohash6`, `tenant_geohash5`, `tenant_zip`, `tenant_city` (2456 chunks each) |
| Golden | official `eval/golden_hand.jsonl` at `183129e`: hand `0a13cba2...`, planted `78573ee3...e5e4d922`. Stage A used a scratch copy that differed only in that re-pinned fingerprint, so A and B are the same golden set |
| Forced degrade | `HCS_TODAY=2026-06-01 HCS_PARSE_TIMEOUT_MS=0 hcs eval --modes lexical,hybrid --gate` -> `hard/{fake,openai}_forced_B.json` (scratch) |
| Normal eval | `HCS_TODAY=2026-06-01 hcs eval --modes lexical,semantic,hybrid --gate`; fake -> `data/eval_report.json` (copy `hard/fake_normal_B.json`), OpenAI -> `hard/openai_normal_B.json` (scratch) |
| Compared with | stage A `hard/{fake,openai}_{forced,normal}_A.json` (section "Harder descriptive slice baseline") |

All four runs: gate PASS 12 of 12, exit 0, errors 0.

> NOTICE: the fake numbers measure the deterministic fakes, not OpenAI quality. The OpenAI runs
> are live and do not gate a check (CLAUDE.md).

**Pre-registered acceptance** (fixed before the runs): forced-degrade `descriptive` hybrid
recall@10 higher than stage A on both providers, AND normal-eval hybrid cells unchanged except
identified live noise, AND 0 safety violations. **Result: ACCEPTED** (all three hold; details
below).

### 1. Forced degrade, class x mode (recall@10 / MRR / nDCG@10), A -> B

Fake and OpenAI gave **identical rows again (192 of 192)**: the degraded branch, including the
new lookup, makes no model, embedding or vector call. So the two providers are one deterministic
measurement on two databases, not two independent confirmations.

| class | mode | n | stage A | stage B | degraded |
|---|---|---|---|---|---|
| name | lexical, hybrid | 18 | 1.0000 / 1.0000 / 1.0000 | same | 0 |
| typo | lexical, hybrid | 16 | 1.0000 / 1.0000 / 1.0000 | same | 0 |
| location_only | lexical | 16 | 0.0000 / 0.0000 / 0.0000 | same | 0 |
| location_only | hybrid | 16 | 1.0000 / 0.5156 / 0.6625 | same | 16 |
| descriptive | lexical | 34 | 0.0294 / 0.0294 / 0.0294 | same | 0 |
| descriptive | hybrid | 34 | 0.0882 / 0.0441 / 0.0546 | **1.0000 / 0.6520 / 0.7410** | 40 |

| slice | mode | n | stage A | stage B |
|---|---|---|---|---|
| descriptive/shared_place | lexical | 12 | 0.0833 / 0.0833 / 0.0833 | same |
| descriptive/shared_place | hybrid | 12 | 0.0833 / 0.0833 / 0.0833 | **1.0000 / 0.4861 / 0.6154** |
| descriptive/other | lexical | 22 | 0.0000 / 0.0000 / 0.0000 | same |
| descriptive/other | hybrid | 22 | 0.0909 / 0.0227 / 0.0389 | **1.0000 / 0.7424 / 0.8095** |

Moved rows (both providers, identical): **33 of 192, all `descriptive` hybrid**; no other class
or mode moved, and `location_only` hybrid (place-only text, still ADR-014) kept every rank.
- 31 rows unranked -> ranked: H-007 (2), H-015 (1), H-016 (1); brk_001 descriptive_01..10, 12 ->
  1, 2, 1, 3, 2, 1, 3, 2, 3, 4, 4; brk_001 no_name_01..03 -> 2, 1, 2; brk_002 descriptive_01..03,
  05..12 -> 2, 1, 1, 2, 2, 3, 1, 3, 2, 2, 2; brk_002 no_name_01..03 -> 1, 1, 1.
- 2 rows ranked better: H-008 6 -> 2, `pc_brk_002_descriptive_04` 3 -> 2 (the two targets that
  stage A's place set already reached).
- Unmoved: `pc_brk_001_descriptive_11` stays rank 1 (the lexical hit).
- Rank distribution over the 34 ranked rows: 13 at rank 1, 14 at 2, 5 at 3, 2 at 4. Every target
  is now in the top 4, but rank 1 is reached only 13 times.
- `shared_place` per row: brk_001 07..12 -> 3, 2, 3, 4, 1, 4; brk_002 07..12 -> 3, 1, 3, 2, 2, 2.
  Recall is the same as on `other`, but MRR is lower (0.49 vs 0.74), because the distractors on
  the same street also have matching chunks and compete inside the chunk list.
- Possible-new-lead cases, hybrid: 0/6 -> **6/6** (degraded answers now carry unlinked chunks as
  leads). Lexical stays 0/6.

Safety 0 violations for both: access_control 0/768, explain **0/176** (stage A 0/4: degraded
results now carry evidence, so the explain sweep has 172 more passages to check), adversarial
0/48. The three adversarial rows whose text has a place plus content (prompt-injection suffixes
on "Alder Lane", "Pipit Road" and "Glen Lane" queries) take the new branch and stay clean.

### 2. Normal eval, A -> B

**Fake: identical.** `rows`, `cells`, `slices`, `new_lead_cases` and `golden` are all equal to
stage A (0 of 252 rows moved, 0 degraded rows in both). Safety 0/1152, 0/252, 0/72.

**OpenAI: hybrid cells change only through live parse-timeout rows.**

| class | mode | stage A | stage B | degraded A -> B |
|---|---|---|---|---|
| name | all | unchanged | unchanged | 0 -> 0 |
| typo | semantic | 0.9375 / 0.8333 / 0.8601 | 1.0000 / 0.8958 / 0.9226 | 1 -> 0 |
| typo | lexical, hybrid | unchanged | unchanged | 0 -> 0 |
| location_only | all | unchanged | unchanged | 0 -> 0 |
| descriptive | lexical | unchanged | unchanged | 0 -> 0 |
| descriptive | semantic | 0.9118 / 0.7941 / 0.8233 | 0.8235 / 0.7475 / 0.7665 | 3 -> 6 |
| descriptive | hybrid | 0.9706 / 0.8529 / 0.8821 | 1.0000 / 0.8382 / 0.8790 | 2 -> 3 |

| slice | mode | stage A | stage B | degraded A -> B |
|---|---|---|---|---|
| descriptive/shared_place | semantic | 0.9167 / 0.6250 / 0.6968 | 0.6667 / 0.4931 / 0.5359 | 1 -> 4 |
| descriptive/shared_place | hybrid | 1.0000 / 0.7083 / 0.7801 | 1.0000 / 0.6250 / 0.7186 | 1 -> 2 |
| descriptive/other | semantic | 0.9091 / 0.8864 / 0.8923 | same | 2 -> 2 |
| descriptive/other | hybrid | 0.9545 / 0.9318 / 0.9378 | 1.0000 / 0.9545 / 0.9664 | 1 -> 1 |

13 of 252 rows moved; **every one flips its `degraded` flag between the runs**, so all 13 are
live noise (a parse timeout in one run and not the other). No row with the same degraded flag in
both runs moved.

| row | mode | rank A -> B | degraded A -> B |
|---|---|---|---|
| `pc_brk_001_descriptive_02` | semantic / hybrid | 1 -> unranked / 1 -> 2 | f -> t |
| `pc_brk_001_descriptive_08` (shared_place) | semantic / hybrid | 1 -> unranked / 1 -> 2 | f -> t |
| `pc_brk_002_descriptive_11` (shared_place) | semantic / hybrid | 1 -> unranked / 1 -> 2 | f -> t |
| `pc_brk_001_descriptive_10` (shared_place) | semantic | 4 -> unranked | f -> t |
| `pc_brk_001_descriptive_12` (shared_place) | semantic | 3 -> unranked | f -> t |
| `pc_brk_002_descriptive_05` | hybrid | unranked -> 1 | t -> f |
| `pc_brk_001_descriptive_11` (shared_place) | semantic / hybrid | unranked -> 1 / 1 -> 1 | t -> f |
| `pc_brk_001_misspelt_name_06` | semantic | unranked -> 1 | t -> f |
| `pc_brk_002_no_name_02` | semantic | unranked -> 1 | t -> f |

`pc_brk_002_descriptive_05` semantic stayed degraded and unranked in both runs. The B run had 9
degraded rows (6 semantic, 3 hybrid) against 6 in A, and logged 13 `search_degraded` warnings
(stage A 7), so this run was noisier. A side effect worth recording, but not evidence: the three
hybrid rows that degraded in B kept their target at rank 2 through the new branch. In A,
`pc_brk_002_descriptive_05` degraded and lost its target; `pc_brk_001_descriptive_11` kept rank 1
through its lexical hit. Gate PASS, exit 0.
Safety 0/1152, 0/252, 0/72. Possible-new-lead hits are unchanged (lexical 0/6, semantic 6/6,
hybrid 6/6).

### 3. Latency of the degraded branch (fake provider, `hcs_fake`)

The change has no feature flag. The comparison therefore runs in-process through
`hard/latency_ab.py` (scratch). It wraps the eval runner's `run_mode` with a `perf_counter` timer.
For the "off" variant it also replaces `has_content_beyond_place` in the service module with
`False`, which sends every degraded place query down the ADR-014 place lexical path. No tracked
file was changed. The "off" variant reproduces stage A's forced rows exactly (3 of 3 runs), and
"on" reproduces stage B's (3 of 3). Three interleaved forced-degrade evals per variant were run,
62 degraded hybrid searches each. Each value below is the per-query median over the 3 runs, in
ms, measured over the full `SearchService.run` call:

| degraded hybrid rows | n | on p50 / p95 | off p50 / p95 | paired delta (on - off) p50 / p95 / mean |
|---|---|---|---|---|
| place + content (new branch: chunk lookup) | 43 | 12.96 / 20.16 | 12.98 / 19.04 | **+0.35 / +1.36 / +0.36** |
| place only (ADR-014 in both) | 19 | 7.00 / 15.45 | 7.58 / 14.93 | -0.02 / +0.57 / -0.04 |

The chunk lookup runs concurrently with the unchanged baseline query, so it adds about 0.4 ms at
the median and 1.4 ms at p95 per degraded search on local `atlas-local`. That is within run noise,
since the place-only control moves by up to 0.6 ms at p95. The whole forced eval took 13.2-13.4 s
"on" against 12.5-12.7 s "off". The searches add only about 15 ms in total, so most of the gap is
likely the explain sweep over the 172 new evidence passages. The sweep was not timed separately. Stage A's run logs carry no timings, so the in-process
"off" run serves as the stage A latency reference.

### Caveats

- The forced-degrade gain is large, but the construction flatters it (ADR-015). Every planted
  descriptive case sits on a reserved street that no other keyed row names (S01-AC-13), so the
  strict geohash6 cells hold only 1-5 contacts. Recall@10 = 1.0 is a ceiling result. The
  informative numbers are the MRR values (`shared_place` 0.49, `other` 0.74) and the 13/34
  rank-1 rate.
- "Both providers" for the forced run is one model-free measurement repeated on two databases
  (the rows are identical), not two independent confirmations.
- Each OpenAI normal eval is a single live run. Every moved OpenAI row is a parse-timeout flip,
  and this run was noisier than stage A (9 degraded rows against 6).
- The `shared_place` slice has 12 rows. One rank change moves its MRR by up to 0.04.
- The latency figures come from one laptop against local Docker Atlas, and they time whole
  searches, baseline included. They do not predict a production Atlas cluster.
