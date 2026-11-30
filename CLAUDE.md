# CLAUDE.md: Hybrid Lexical + Semantic Contact Search

Pet project for the design in `docs/design/DESIGN.md`. Package `contact_search`, CLI `hcs`.
It adds a semantic retrieval path (chunked, metadata-enriched warehouse records in a
`$vectorSearch` index) next to an unchanged lexical Atlas Search path. The two are fused with
contact-level RRF, and every semantic match carries its evidence. BigQuery is replaced by
seeded synthetic Parquet, Azure Maps by an offline gazetteer, and Atlas by
`mongodb/mongodb-atlas-local` in Docker. Models are OpenAI through LangChain, with deterministic
fakes as the default. The binding implementation plan is `docs/design/BLUEPRINT.md`: layout,
rule IDs, adjustments D3-D14, phase DAG and Appendix A defaults. Principles are in
`docs/constitution.md`.

## SDD flow and artifacts

```
spec -> plan -> plan review -> implementer waves -> plan-verifier || architecture-reviewer -> bounded fix loop
```

| Step | Agent (`.claude/agents/`) | Output |
|---|---|---|
| Spec | `spec-creator` | `specs/SPEC-NN-<slug>.md`, with `[NEEDS CLARIFICATION]` items batched to the user (at most 2 rounds) |
| Plan | `implementation-planner` | `plans/PLAN-00-foundation.md`, `plans/PLAN-SPEC-NN.md`, with owned paths taken from the BLUEPRINT DAG |
| Plan review | `architecture-reviewer` (plan-review mode) | `verifications/ARCH-REVIEW-<id>-plan.md`, then user approval (at most 2 revisions) |
| Implement | `implementer`, run in parallel within a wave | Code and tests inside its owned paths only |
| Verify | `plan-verifier` in parallel with `architecture-reviewer` | `verifications/VERIFICATION-<id>.md`, `verifications/ARCH-REVIEW-<id>.md` |
| Fix loop | `/implement <plan>` | One combined backlog (Missing/Partial plus CRITICAL/WARNING) goes back to the owning implementer. At most 3 iterations; it stops early when an iteration makes no progress |

- `<id>` is the plan id: `PLAN-00-foundation.md` -> `00`, `PLAN-SPEC-03.md` -> `SPEC-03`.
- Decisions go in `docs/adr/ADR-0NN-<slug>.md` (001-006 come from the design; 007-012 are BLUEPRINT adjustments).
- Learnings go in `docs/INSIGHTS.md`, one section per area, appended through `/engineering-insights`.
- Wave order: P00, then P01/P02a/P04a/P03, then P02b/P04b/P06, then P05. If the P00 Atlas capability test fails, stop and revisit ADR-008.

## Commands

```bash
uv sync
make hooks                                          # once per clone: enables the git pre-commit gate (core.hooksPath=.githooks)
docker compose up -d --wait                         # atlas-local; required only for -m integration
uv run pytest -m "not integration and not eval"     # hermetic suite (the git pre-commit hook runs this)
uv run pytest -m integration                        # needs Docker Atlas
uv run pytest --collect-only -q -k ac03             # check that an AC has tests
uv run ruff check src tests && uv run ruff format src tests
uv run lint-imports                                 # layer rules ARCH-01..08
uv run mypy src
uv run hcs synth --seed 42
uv run hcs seed contacts
uv run hcs indexes apply --wait                     # also: hcs indexes wait
uv run hcs ingest --all                             # prints the reconciliation line and a digest
uv run hcs serve                                    # http://localhost:8000/
uv run hcs eval --modes lexical,semantic,hybrid --gate
make e2e                                            # full BLUEPRINT verification sequence
```

The commit gate is the git pre-commit hook `.githooks/pre-commit`, enabled by `make hooks` (also
run by `make sync`). When staged changes touch `src/`, `tests/`, `pyproject.toml` or `uv.lock`, it
runs ruff check, ruff format --check, lint-imports, mypy and the hermetic pytest suite with
`HCS_MODEL_PROVIDER=fake`, for every committer including Workflow subagents.

## Layer rules (detail: `python-architecture` skill)

| ID | Rule |
|---|---|
| ARCH-01 | `domain` is pure: stdlib, pydantic and rapidfuzz only |
| ARCH-02 | `ports` imports `domain` only |
| ARCH-03 | `ingestion` and `query` import `domain` and `ports` only (exceptions: the text splitter, pyarrow) |
| ARCH-04 | `adapters` never imports application code or `api` |
| ARCH-05 | `api` imports `query`, `domain` and `ports` only |
| ARCH-06 | Only `bootstrap` imports `adapters` and `config` |
| ARCH-07 | `synth` is isolated |
| ARCH-08 | `eval` reaches adapters only through `bootstrap` |
| TEST-01 | Unit tests are hermetic: no sockets, no `openai` import |
| SEC-P2 | `SecurityScope` is built only from `AuthContext` and is a required argument on every `SearchStore` method |
| SEC-P3 | LLM output enters only through `validate_*` functions |
| SEC-UI | The UI writes text with `textContent` only |
| P1-LEX | The name, email, phone and flag-off paths never call `ChatModel` or `Embedder` |

Also see the `mongodb-atlas-search`, `langchain-openai-adapters` and `security` skills.

## Tests

- Tests for design ACs are named `test_acNN_<what>`, with two digits (`test_ac03_...`). Tests for spec-local criteria are named `test_s0N_acK_<what>`.
- Markers: `integration` (Docker Atlas) and `eval`. Unmarked tests are hermetic.
- **Tests never use the network.** pytest-socket disables sockets for hermetic tests, and `tests/conftest.py` forces `HCS_MODEL_PROVIDER=fake` and removes `OPENAI_API_KEY`. `fake` is also the default provider in `.claude/settings.json` and in config.
- Store fakes and call-recording spies live in `tests/fakes/`. Use `HashingEmbedder` (blake2b, never `hash()`) and `HeuristicChatModel`. Never add a synonym map tuned to the golden set.
- Determinism: `HCS_TODAY` overrides the clock, and synth is seeded. The same seed must produce byte-identical output.
- Live OpenAI runs (`HCS_MODEL_PROVIDER=openai HCS_DB=hcs_openai`) are optional and never gate a check.

## Owned-paths discipline

- An implementer edits only the paths its plan owns (BLUEPRINT phase DAG). Paths are disjoint within a wave, so the wave shares one working tree.
- Only P00 may edit `pyproject.toml`, `uv.lock`, `src/contact_search/cli.py` and `tests/conftest.py`. `cli.py` dispatches lazily to `bootstrap.<x>:main`, and each phase owns its own entry point.
- No new dependencies after P00. If work needs a path outside the plan, report it back instead of editing.

## Do not touch

- `docs/design/DESIGN.md`: the read-only source of truth. Deviations are recorded as ADRs.
- `data/`: generated and gitignored. Regenerate it with `hcs synth`; never hand-edit it.
- `.env`: never read or write it. `.env.example` is the template.
- `uv.lock` outside P00.
- `eval/golden_hand.jsonl` once it is committed. Changing it, the planted cases or the metric definitions needs user approval (P7).

## Git policy

- Push only when the user asks (remote: `origin`, GitHub). Agents and workflows never push on their own.
- Commit only at approved checkpoints, after a wave passes its gate. `/implement` and the agents never commit.
- The commit gate is the git pre-commit hook; run `make hooks` once per clone. Never bypass it: no `--no-verify` / `-n`, no `-c core.hooksPath=...` override.
