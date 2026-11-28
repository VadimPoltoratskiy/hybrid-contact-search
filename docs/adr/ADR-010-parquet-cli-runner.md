# ADR-010: Local Parquet warehouse + "hcs ingest" CLI runner

- Status: Accepted. Supersedes ADR-005 and ADR-006 for the pet project.
- Date: 2026-11-28
- Related: P4; AC-10, AC-11, AC-12; DESIGN A1-A2, A10

## Context
Production copies BigQuery deltas to ADLS with ADF and processes them in a Container Apps Job.
The pet project has no cloud accounts but must keep the same incremental, idempotent semantics.

## Decision
- `hcs synth` writes each synthetic source table as local Parquet under `HCS_DATA_DIR`; this is
  the "warehouse".
- `hcs ingest` runs A2-A10 in one process. Extract (pyarrow) reads only contracted columns and
  rows with `watermark < updated_at <= run_upper_bound`.
- `run_upper_bound` is fixed at run start and stored with `run_id` in `ingest_state`.
  `--retry-window <run_id>` re-reads exactly that window (AC-10).
- The per-source watermark advances only in A10, after a successful upsert.
- Each run prints the reconciliation line `read = upserted + skipped + dlq` and a chunk-set
  digest.

## Consequences
- No scheduler: runs are manual (or cron); a hosted job could wrap the CLI unchanged.
- Cross-cloud egress and ADF costs do not apply; their rationale stays in ADR-005/006.
- Same idempotency tests as production: retry gives the same digest (AC-10), the second run
  upserts 0 (AC-11), corrupt rows land in the DLQ (AC-12).
