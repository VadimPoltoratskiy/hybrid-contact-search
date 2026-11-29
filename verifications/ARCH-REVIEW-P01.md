# ARCH-REVIEW-SPEC-01 (code-review, phase P01)

**Scope.** Files changed since `BASE_SHA=1ca2c78e4c6cd0587a0be317351404ba254ddab4`, tracked and untracked (all are untracked in this tree), filtered to the P01 owned paths in `plans/PLAN-SPEC-01.md`:
- `src/contact_search/synth/**`: 18 modules. `__init__.py` is 0 bytes, as the plan requires.
- `src/contact_search/bootstrap/synth.py`
- `tests/unit/synth/**`: `__init__.py`, `conftest.py`, `oracle.py`, `support.py` and 8 test modules. `pytest --collect-only` collects 83 tests.

Files owned by P02a, P03 and P04a were not reviewed. `generate.py`, `invariants.py` and `model.py` changed after the earlier `verifications/ARCH-REVIEW-P01.md` was written, so I checked them again here.

## Step 1: import-linter contracts

I ran `uv run lint-imports --no-cache`. It reported "Contracts: 10 kept, 0 broken", including:
- `ARCH-06 only bootstrap imports adapters and config KEPT`
- `ARCH-07a synth imports no other contact_search package KEPT`
- `ARCH-07b only bootstrap imports synth KEPT`

## Step 2: checks

**ARCH-07a: what synth imports**
- Across all `synth/*.py`, the only imports are the stdlib, `pyarrow`, `pyarrow.parquet`, `rapidfuzz.distance` and `contact_search.synth.*`.
- Synth imports no `domain.*`, no `config`, no pymongo and no LangChain package.

**ARCH-06 / ARCH-07b: the bootstrap entry point**
- `bootstrap/synth.py` imports only the stdlib, `pydantic.ValidationError`, `contact_search.config.Settings` and `contact_search.synth.{generate,model,writer}`. It does not import `bootstrap.common`.
- `Settings(_env_file=".env")` is created inside `main`, not when the module is imported.
- The file contains neither the literal `manifest.json` nor `golden_hand.jsonl`.

**Purity and determinism (A.10, P7)**
- I searched synth for `date.today`, `datetime.now`, `os.environ`, `getenv`, `open(`, `Path(`, `shutil`, `hash(`, `print(` and `logging`. Every hit is in `synth/writer.py`, the one module allowed to do I/O.
- There are no module-level `random.*` calls. The only RNG construction is `random.Random(...)` in `model.sub_rng`, and it is seeded with `hashlib.blake2b`.
- `generate.run` runs the invariant check, then renders everything in memory, then calls `writer.write_atomically`. Writes are staged under `<data_dir>/.synth-tmp` and the staging folder is removed on both success and failure.

**SEC-SECRET / SEC-LEAK: tokens and error messages**
- Tokens come from `crm.token`, built from the seeded `rng.randbytes(32)`. The `security` skill (lines 155-156) allows seed-derived pet tokens, and `data/` is gitignored, which I confirmed with `git check-ignore`.
- `User.token` is declared with `field(repr=False)`.
- `SynthInvariantError` reports only the violation codes and a count. `Violation` details hold ids only, never a token or row text.
- `SynthWriteError` reports only the path.
- The `ValidationError` branch prints field names (`HCS_<FIELD>`), never their values.
- No synth or bootstrap module calls `print` or `logging`. The summary is written from `RunSummary`, which carries no token.
- No matches for the patterns `sk-...`, `api_key=...` or a literal `hcs_<43-character>` token.

**TEST-01: hermetic tests**
- `tests/unit/synth` imports none of `openai`, `langchain_openai` or `pymongo`. `socket` is imported in `test_artifacts.py` only to assert that sockets are blocked.
- `test_cli.py` uses an autouse `monkeypatch.chdir`. Its subprocess tests pass a fresh `cwd` and an explicit `env`: `HCS_*` is stripped and set again, `HCS_MODEL_PROVIDER=fake`, and `OPENAI_API_KEY` is removed.
- No test writes a `.env` file or reads the repo's `data/`.
- No `integration` or `eval` markers appear, which is correct for hermetic tests.

**Not applicable to this phase:** SEC-P2, SEC-P3, SEC-UI, P1-LEX and SEC-INJ. P01 has no store, LLM, UI, query route or API surface.

## Findings

None.

## Verdict
PASS: no violations. Checked: code-review mode; P01 files `src/contact_search/synth/**`, `src/contact_search/bootstrap/synth.py` and `tests/unit/synth/**`; rule IDs ARCH-01..08 (lint-imports), ARCH-07a/b, ARCH-06, TEST-01, SEC-SECRET, SEC-LEAK and P7 (determinism and isolation).

