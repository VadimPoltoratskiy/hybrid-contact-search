## Plan review: PLAN-SPEC-01 (P01 synth, wave 1)

Context read: CLAUDE.md, docs/constitution.md, BLUEPRINT (phase DAG, layer rules, Appendix A), the python-architecture skill (sections 1-9, import-linter contracts ARCH-07a/b and ARCH-06), SPEC-01 (ACs, Contracts, Edge cases, Untrusted-input handling, Decisions, Traceability, Verification), and PLAN-00 (owned paths, shared contracts, replies to SPEC-01 R1-R12). For overlap and cross-plan contracts I grepped PLAN-SPEC-02, 03, 04 and 05.

### Checks that passed
- **Layer placement (ARCH-06, ARCH-07a/b).**
  - The plan puts the generator code under `synth/` and states that it imports only the stdlib, pyarrow and rapidfuzz. That matches the ARCH-07a contract: it forbids every other contact_search package plus pymongo, openai and the langchain packages, and allows rapidfuzz and pyarrow.
  - Only `bootstrap/synth.py` imports synth and config. It deliberately avoids `bootstrap.common`, so pymongo and langchain are never loaded (S01-AC-31).
  - Tests may import `domain.*` and `adapters.gazetteer` as independent oracles. Tests are not covered by any source contract.
- **Owned paths.**
  - `synth/**`, `bootstrap/synth.py` and `tests/unit/synth/**` match the BLUEPRINT row "P01 synth".
  - No wave-1 plan (P02a, P04a, P03) claims any of these paths; PLAN-SPEC-02, 03 and 04 list them only as P01's.
  - `synth/__init__.py` is created by P00 in wave 0 and kept empty, so there is no overlap.
  - Shared files touched by several tasks (`generate.py`, `conftest.py`) are serialised by the linear T1→T8 Depends-on chain.
- **No P00-only file is edited.** pyproject, uv.lock, cli.py, tests/conftest.py and config.py are all handled as change requests R1-R12, and PLAN-00 lines 1294-1307 accept them.
- **No new dependencies.** pyarrow and rapidfuzz are in A.8. There is no Faker, tiktoken or secrets, and a Definition-of-done grep enforces that.
- **AC coverage.**
  - SPEC-01 owns no design AC (spec line 96).
  - All 34 spec-local ACs, S01-AC-1 to S01-AC-34, map to at least one task with a named `test_s01_acK_*` test. I compared the spec and plan grep outputs and they are equal.
- **Test commands.**
  - Every command is `uv run pytest` on `tests/unit/synth/...`, which is inside the owned paths.
  - Every `-k` term ends in an underscore (`s01_ac2_` cannot match `s01_ac20_`).
  - Every test is hermetic and correctly unmarked. pytest config (importlib mode, `pythonpath=["."]`, disable-socket) comes from P00.
- **Determinism (A.10).** Seeded `sub_rng` streams use blake2b, never `hash()`, sets are sorted before output, Parquet writer options are fixed, and the same artifacts are checked across processes with `PYTHONHASHSEED` 1 and 2.
- **Security.**
  - Tokens come from the seeded RNG, which Decision S01-Q11 accepts for this pet project.
  - Tokens never appear in repr, logs or errors, and a test checks this with capsys and capfd.
  - Injection payloads are written verbatim as data.
  - SEC-P2, SEC-P3, SEC-UI and P1-LEX do not apply to synth.
  - `.env` isolation in tests comes from `chdir` and an explicit subprocess `env`.
- **Constitution.** Ground truth is kept out of every input (S01-AC-23, canary column). Planted cases are stable across batches (S01-AC-29), which serves P7. The expected-evidence rows are single-agent (S01-AC-34), which serves P2 and P6. There is no speculative scope.
- **Wave ordering.** P01 depends only on P00. The SPEC-02 column contract is copied as a literal (OQ4) instead of being imported from P02a, which runs in the same wave.

### Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| 1 | WARNING | P4 / S01-AC-28 (task-owned paths) | `plans/PLAN-SPEC-01.md:269-270`, `:521-522` | T6: "1 `shrunk` `showing_notes` row (the batch-1 note is longer than 3200 characters, reserved by T3 …)". T3 only says "At least one document longer than 1600 characters in `showing_notes.note` …" and reserves no such row. T6 does not own `warehouse.py`. | In T3, reserve one unreferenced background note longer than 3200 characters per tenant through the quota API, and assert it in `test_s01_ac28_*`. | HIGH |
| 2 | WARNING | AC coverage (S01-AC-30) | `plans/PLAN-SPEC-01.md:663-664`, `:690-696` | "`SynthInvariantError` and `SynthWriteError` print one stderr line naming the code or path and return 1". The T8 tests cover only invalid `HCS_TODAY`, an unwritable dir and usage errors. T7 checks only that `run` raises. | Add `test_s01_ac30_cli_invariant_violation_exits_1` (return 1, stderr names the S01-AC code, no token, artifacts unchanged). | HIGH |
| 3 | WARNING | Cross-plan (S05-AC-7 / P7) | `plans/PLAN-SPEC-01.md:718-723`; `plans/PLAN-SPEC-05.md:180-183,334-336,1008` | P05: "a test walks `src/contact_search/**/*.py`, excluding `eval/` and `synth/`, and asserts that no file contains … `manifest.json`". Q6 asks PLAN-SPEC-01 to keep the name inside synth/. PLAN-SPEC-01 sets no such constraint on `bootstrap/synth.py`. | Add a T8 gotcha, plus an optional Definition-of-done grep: `bootstrap/synth.py` contains no `manifest.json` or `golden_hand.jsonl` literal, comments and docstrings included. | MEDIUM |

### Suggestions
- Get explicit user approval for OQ3 (transient `.synth-tmp/` inside `HCS_DATA_DIR`) against the literal wording of S01-AC-31.
- In T1, also compare the timeframe windows against P00's `domain.vocab.resolve_relative_date`, so synth/system drift is caught in wave 1.

## Verdict
ISSUES FOUND: 3 (0 CRITICAL, 3 WARNING, 0 SUGGESTION in the table; 2 suggestions listed separately). Checked: plan-review of plans/PLAN-SPEC-01.md (P01) against ARCH-01..08 (focus ARCH-06, ARCH-07a/b), TEST-01, owned-path disjointness with P02a/P04a/P03, BLUEPRINT DAG and wave order, S01-AC-1..34 coverage, test-command plausibility, P1-P7, token and secret handling, and dependency policy.