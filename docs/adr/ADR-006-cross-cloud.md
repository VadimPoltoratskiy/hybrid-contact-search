# ADR-006: Cross-cloud (BigQuery on GCP, compute on Azure)

- Status: Superseded for the pet project by ADR-010 (kept as the production decision)
- Date: 2026-11-28
- Origin: DESIGN.md §4, ADR-6

## Context
The warehouse stays on GCP (BigQuery). The AI workload runs on Azure. Data must cross clouds.

## Decision (production)
Copy only contracted columns (A1, DESIGN §2.4) as compressed Parquet, incrementally, to an
Azure region close to the BigQuery and Atlas regions.

## Consequences (production)
- Egress is a one-off backfill plus small deltas.
- Latency-sensitive query traffic never crosses to BigQuery.
- Contracted columns only also limits what PII can reach an LLM.

## Pet project
There is no second cloud. Synthetic sources are written as local Parquet and read by the
`hcs ingest` runner (ADR-010). The contracted-columns rule is kept: extract reads only the
columns each source contract allows.
