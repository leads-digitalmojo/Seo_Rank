#!/usr/bin/env bash
# Start everything for local development: Redis, API, worker and web.
# Ctrl+C stops all of them.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Load root .env if present. Parsed as dotenv (not shell), so values with spaces,
# $, &, ! or quotes, such as database passwords, arrive unchanged.
if [[ -f .env ]]; then
  eval "$(uv run python scripts/env_export.py .env)"
fi
export REDIS_URL="${REDIS_URL:-redis://localhost:6379/0}"
# The web app reads the public Supabase values under NEXT_PUBLIC_* names.
export NEXT_PUBLIC_SUPABASE_URL="${NEXT_PUBLIC_SUPABASE_URL:-${SUPABASE_URL:-}}"
export NEXT_PUBLIC_SUPABASE_ANON_KEY="${NEXT_PUBLIC_SUPABASE_ANON_KEY:-${SUPABASE_ANON_KEY:-}}"
export NEXT_PUBLIC_API_BASE_URL="${NEXT_PUBLIC_API_BASE_URL:-${API_BASE_URL:-http://localhost:8000/api}}"

mkdir -p .dev
trap 'trap - EXIT INT TERM; echo; echo "Stopping..."; kill 0' EXIT INT TERM

# 1. Redis: reuse a running one, else Docker, else a local redis-server.
if redis-cli -u "$REDIS_URL" ping >/dev/null 2>&1; then
  echo "redis: already running"
elif command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  echo "redis: starting with Docker"
  docker compose -f infra/docker-compose.dev.yml up -d redis
elif command -v redis-server >/dev/null 2>&1; then
  # Use the port from REDIS_URL (default 6379) so api and worker find it.
  REDIS_PORT=6379
  if [[ "$REDIS_URL" =~ :([0-9]+)(/|$) ]]; then REDIS_PORT="${BASH_REMATCH[1]}"; fi
  echo "redis: starting local redis-server on port $REDIS_PORT (no Docker found)"
  redis-server --port "$REDIS_PORT" --bind 127.0.0.1 --save "" --appendonly no --dir .dev >.dev/redis.log 2>&1 &
  sleep 1
else
  echo "redis: not found. Install Docker or redis-server." >&2
  exit 1
fi

# 2. API, worker and web.
uv run uvicorn app.main:app --reload --port 8000 --app-dir apps/api &
uv run arq worker.main.WorkerSettings --watch apps/worker &
(cd apps/web && pnpm dev --port 3000) &

wait
