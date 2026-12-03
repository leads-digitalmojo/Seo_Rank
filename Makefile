# Dhrona SEO Platform. Run `make help` for the list.
.PHONY: help install dev test test-py test-web migrate smoke reconcile locations lint lint-py lint-web format

help:
	@echo "make install   Install Python (uv) and web (pnpm) dependencies"
	@echo "make dev       Run redis, api (:8000), worker and web (:3000)"
	@echo "make test      Run all tests"
	@echo "make migrate   Apply database migrations (DATABASE_URL_DIRECT)"
	@echo "make smoke ORG=<org id>  One real, metered DataForSEO call (a few cents)"
	@echo "make reconcile Compare metered DataForSEO spend with the account (weekly)"
	@echo "make locations Check the supported countries and languages (free)"
	@echo "make lint      ruff + mypy + eslint + tsc"
	@echo "make format    Auto-format Python code"

install:
	uv sync
	cd apps/web && pnpm install --frozen-lockfile

dev:
	./scripts/dev.sh

test: test-py test-web

test-py:
	uv run pytest

# The web app has no unit tests yet; type checking stands in until it has logic to test.
test-web:
	cd apps/web && pnpm typecheck

# Uses DATABASE_URL_DIRECT from the root .env (or the environment).
migrate:
	@eval "$$(uv run python scripts/env_export.py .env)"; uv run alembic -c apps/api/alembic.ini upgrade head

# Spends real money (a few cents). ORG is the organization that pays.
# Extra flags: ARGS="--prices --anthropic --prove-block --domain example.com --ads"
smoke:
	@test -n "$(ORG)" || (echo "usage: make smoke ORG=<org id> [ARGS=...]"; exit 2)
	@eval "$$(uv run python scripts/env_export.py .env)"; uv run python scripts/smoke_dataforseo.py --org-id $(ORG) $(ARGS)

reconcile:
	@eval "$$(uv run python scripts/env_export.py .env)"; uv run python scripts/reconcile_dataforseo.py

# Free: compare locations.py with DataForSEO Labs' country and language list.
locations:
	@eval "$$(uv run python scripts/env_export.py .env)"; uv run python scripts/check_locations.py

lint: lint-py lint-web

lint-py:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy packages/core apps/api/app apps/worker/worker scripts

lint-web:
	cd apps/web && pnpm lint && pnpm typecheck

format:
	uv run ruff format .
	uv run ruff check --fix .
