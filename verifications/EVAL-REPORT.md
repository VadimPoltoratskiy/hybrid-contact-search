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
