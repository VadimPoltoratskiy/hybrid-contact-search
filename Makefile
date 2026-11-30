# GNU Make 3.81 compatible: no one-shell or shell-flags directives. Each physical recipe line
# runs in its own shell, so the e2e recipe is one logical line joined with backslashes.
SHELL := /bin/bash

.PHONY: hooks sync lint format typecheck test check atlas-up atlas-down atlas-reset test-integration e2e

hooks:
	chmod +x .githooks/pre-commit
	git config core.hooksPath .githooks

sync: hooks
	uv sync --locked

lint:
	uv run ruff check src tests
	uv run ruff format --check src tests
	uv run lint-imports

format:
	uv run ruff format src tests
	uv run ruff check --fix src tests

typecheck:
	uv run mypy src

test:
	uv run pytest -q -m "not integration and not eval"

check:
	uv run ruff check src tests
	uv run ruff format --check src tests
	uv run lint-imports
	uv run mypy src
	uv run pytest -q -m "not integration and not eval"

atlas-up:
	docker compose up -d --wait

atlas-down:
	docker compose down

atlas-reset:
	docker compose down -v

test-integration:
	docker compose up -d --wait
	uv run pytest -q -m integration

e2e:
	set -euo pipefail; \
	docker compose up -d --wait; \
	uv sync --locked; \
	uv run ruff check src tests; \
	uv run ruff format --check src tests; \
	uv run lint-imports; \
	uv run mypy src; \
	uv run pytest -q -m "not integration and not eval"; \
	export HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01; \
	uv run python -c 'import pymongo; from contact_search.adapters.mongo.client import DEFAULT_URI; c = pymongo.MongoClient(DEFAULT_URI, serverSelectionTimeoutMS=5000); c.drop_database("hcs_fake"); c.close()'; \
	uv run hcs synth --seed 42; \
	uv run hcs indexes apply --wait; \
	uv run hcs seed contacts; \
	OUT1="$$(uv run hcs ingest --all)"; \
	printf '%s\n' "$$OUT1"; \
	RUN1="$$(printf '%s\n' "$$OUT1" | sed -n 's/^ingest run=\([^ ]*\).*/\1/p')"; \
	D1="$$(printf '%s\n' "$$OUT1" | sed -n 's/^digest=//p')"; \
	OUT2="$$(uv run hcs ingest --all)"; \
	printf '%s\n' "$$OUT2"; \
	printf '%s\n' "$$OUT2" | grep -E '^(source=|total )' > /dev/null; \
	if printf '%s\n' "$$OUT2" | grep -E '^(source=|total )' | grep -v ' upserted=0 ' > /dev/null; then echo "e2e: run 2 upserted documents" >&2; exit 1; fi; \
	test -n "$$RUN1"; \
	test -n "$$D1"; \
	OUT3="$$(uv run hcs ingest --all --retry-window "$$RUN1")"; \
	printf '%s\n' "$$OUT3"; \
	D3="$$(printf '%s\n' "$$OUT3" | sed -n 's/^digest=//p')"; \
	test -n "$$D3"; \
	test "$$D3" = "$$D1"; \
	uv run hcs indexes wait; \
	uv run pytest -q -m integration; \
	uv run hcs serve & SERVE_PID=$$!; \
	trap 'kill "$$SERVE_PID" 2>/dev/null || true' EXIT; \
	for i in $$(seq 1 60); do if curl -fsS http://127.0.0.1:8000/healthz > /dev/null 2>&1; then break; fi; sleep 1; done; \
	curl -fsS http://127.0.0.1:8000/healthz > /dev/null; \
	TOKEN="$$(uv run python -c 'import json; d = json.load(open("data/users.json")); print(next(t for t, u in d.items() if u["role"] == "team_lead"))')"; \
	R1="$$(curl -fsS -X POST http://127.0.0.1:8000/search -H "Authorization: Bearer $$TOKEN" -H 'Content-Type: application/json' -d '{"query":"Dana Pedersen"}')"; \
	printf '%s' "$$R1" | grep -q '"relaxations":\[\]'; \
	if printf '%s' "$$R1" | grep -q '"evidence":\[{'; then echo "e2e: name query returned evidence" >&2; exit 1; fi; \
	test "$$(curl -sS -o /dev/null -w '%{http_code}' -X POST http://127.0.0.1:8000/search -H "Authorization: Bearer $$TOKEN" -H 'Content-Type: application/json' -d '{"query":"house with a pool near Lakeview Drive"}')" = 200; \
	uv run hcs eval --modes lexical,semantic,hybrid --gate
