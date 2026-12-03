# Dhrona SEO Platform. Run `make help` for the list.
.PHONY: help install dev test test-py test-web migrate lint lint-py lint-web format

help:
	@echo "make install   Install Python (uv) and web (pnpm) dependencies"
	@echo "make dev       Run redis, api (:8000), worker and web (:3000)"
	@echo "make test      Run all tests"
	@echo "make migrate   Apply database migrations (DATABASE_URL_DIRECT)"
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

lint: lint-py lint-web

lint-py:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy packages/core apps/api/app apps/worker/worker

lint-web:
	cd apps/web && pnpm lint && pnpm typecheck

format:
	uv run ruff format .
	uv run ruff check --fix .
