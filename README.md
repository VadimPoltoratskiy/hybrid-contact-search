# contact-search (`hcs`)

Hybrid lexical + semantic contact search, a pet project for the design in
`docs/design/DESIGN.md`. The binding implementation plan is `docs/design/BLUEPRINT.md`
(layout, rule IDs, adjustments D3-D14, phase DAG and Appendix A defaults).

Models default to deterministic offline fakes (`HCS_MODEL_PROVIDER=fake`). Atlas runs locally
in Docker (`mongodb/mongodb-atlas-local`). Copy `.env.example` to `.env` only if you need to
override a setting; never commit `.env`.

## Quickstart

```bash
uv sync
docker compose up -d --wait                         # atlas-local; required only for -m integration
uv run pytest -m "not integration and not eval"     # hermetic suite (the commit gate runs this)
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

See `CLAUDE.md` for the development flow and `docs/adr/` for decisions.
