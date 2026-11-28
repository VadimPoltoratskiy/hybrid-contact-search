# ADR-005: Azure Data Factory + Container Apps Jobs instead of Airflow

- Status: Superseded for the pet project by ADR-010 (kept as the production decision)
- Date: 2026-11-28
- Origin: DESIGN.md §4, ADR-5

## Context
New compute is hosted on Azure. Ingestion is a linear, scheduled batch: extract, normalise,
hash, chunk, extract metadata, geo-normalise, resolve entities, embed, upsert (A2-A10).

## Decision (production)
Use ADF for incremental copy and scheduling, and a Container Apps Job (Python + LangChain) for
processing.

## Consequences (production)
- Serverless and pay-per-run; no always-on ingestion cluster and no Airflow to operate.
- Branching DAGs would justify revisiting this choice.

## Pet project
No cloud services. `hcs ingest` runs the same A2-A10 pipeline locally from Parquet (ADR-010).
The pipeline keeps the same stage boundaries, so a scheduled job could wrap it unchanged.
