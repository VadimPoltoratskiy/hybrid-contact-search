## Plan review: PLAN-SPEC-05 (P05, wave 3)

**What I checked:**
- Inputs: CLAUDE.md, the constitution, the BLUEPRINT (layer table, phase DAG, Appendix A), SPEC-05, and the contracts P05 consumes from PLAN-00, PLAN-SPEC-01, PLAN-SPEC-03 and PLAN-SPEC-04 (ports, `bootstrap.common`, `bootstrap.api` X-2, `indexes.*`, `MongoIngestStore`, `ContactDirectory.find_by_contact_ids`, `SearchService.run`/`search`, `ExplainService`).
- Rules covered: ARCH-01, ARCH-06, ARCH-07b, ARCH-08, TEST-01, SEC-P2, SEC-P3, P1 to P7, owned paths, dependencies, AC coverage and test commands.

**What passed:**
- **Layer placement:**
  - `domain/metrics` is pure stdlib.
  - `eval/*` imports only `query`, `ports`, `domain`, the stdlib and pyarrow.
  - Only `bootstrap/eval.py` touches `config` and adapters, and it reuses `bootstrap.api.build_query_services` and `load_registry` rather than wiring its own.
  - `SecurityScope` is never built in eval; it calls the `domain.security` builder.
  - Tokens are dropped in bootstrap.
- **Owned paths:** P05 is the only phase in wave 3. Its paths match the BLUEPRINT P05 row (`domain/metrics`, `eval/**`, `bootstrap/eval`, `tests/{unit,}/eval`). No other plan claims them.
- **Dependencies:** none added. pyarrow is already pinned by P00, and the R6 requests are met in PLAN-00:1339.
- **AC coverage:** every one of S05-AC-1..28 maps to at least one task with a `test_s05_acN_*` test. The `-k` patterns use a trailing underscore. SPEC-05 owns no design ACs.
- **Test commands:** they point at owned paths. Hermetic tests are unmarked, and the Docker-backed run uses `-m eval`.
- **Consumed contract names:** they match the source plans (P03 `wait_for_search_service`, `read_vector_dims`, `wait_ready`, `wait_searchable`, `find_foreign_embedding_model`; P04a `run(auth, q, mode) -> ModeRun`; `ExplainService` `NotFound`; P00 `ChatModel.model_id`).
- **Constitution:**
  - P1: the lexical mode is the D9 baseline, with zero model calls.
  - P3: the adversarial trace is compared, and only citation ids are read.
  - P7: the golden file hash is pinned, `METRICS_VERSION` is frozen, there are no exclusion flags, and an S6 gate failure is fixed in the owning phase.

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| 1 | WARNING | TEST-01 (hermetic: no `.env`) | `plans/PLAN-SPEC-05.md:397-398` | T4 `test_golden_seed42.py` sets only `HCS_DATA_DIR=tmp_path`, then calls `cli.main(["synth","--seed","42"])` from the repo cwd. P01 `bootstrap/synth.main` uses `Settings(_env_file=".env")` relative to the cwd, and P01 isolates its tests only with `monkeypatch.chdir(tmp_path)` (PLAN-SPEC-01:647-648, 709-713). | Add `monkeypatch.chdir(tmp_path)` before the call, as T8 (:864) and T9 (:914) do. | HIGH |
| 2 | WARNING | P7 (the test must prove its claim) / S05-AC-26 | `plans/PLAN-SPEC-05.md:859-875` (plus :291-297, :638) | `open_runtime()` runs before `preflight()` and injects only `embedder=`. `build_query_services` then calls the default `build_geocoder`, which reads `<data_dir>/gazetteer.json` and raises `ConfigError` if it is missing (PLAN-00:434; PLAN-SPEC-04:949-955). The T3 fixture plus T8's `users.json` write no `gazetteer.json`, so all seven `main([])` cases would fail with `ConfigError` instead of returning 3 with the precondition. No exit path is defined for a `ConfigError` in `open_runtime`. | Write a minimal `gazetteer.json` in the fixture, or patch `bootstrap.common.build_geocoder`. Map a `ConfigError` from `open_runtime` to a named exit-3 problem and test it. | MEDIUM |
| 3 | SUGGESTION | Owned paths (python-architecture §8) | `plans/PLAN-SPEC-05.md:30` | `tests/eval/**` includes `tests/eval/__init__.py`, which P00 owns (PLAN-00:43). | Exclude it, as line 23 does for `src/.../eval/__init__.py`. | HIGH |
| 4 | SUGGESTION | P00 contract reuse | `plans/PLAN-SPEC-05.md:736` | T8 says `Settings()`, but P00 provides `load_settings(env_file=".env")`, which wraps validation errors in a `ConfigError` (PLAN-00:430). | Use `load_settings` so that config errors are named and map to exit 3. | MEDIUM |

**Note on Q9 (reviewer confirmation requested):**
- Keeping the ground-truth, golden and manifest reads in `eval/` with pyarrow is acceptable.
- ARCH-08 does not forbid pyarrow, ARCH-07b rules out importing synth code, and S05-AC-7 confines these reads to the evaluation harness.
- No change is needed.

## Verdict
ISSUES FOUND: 4 (0 CRITICAL, 2 WARNING, 2 SUGGESTION).
