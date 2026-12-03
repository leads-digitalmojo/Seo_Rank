# Dhrona SEO Platform

SEO platform for Dhrona AI: keyword research, domain overview, rank tracking, site audits and
usage/budget control. Monorepo:

| Path | What |
|---|---|
| `apps/web` | Next.js frontend (App Router, Tailwind, shadcn/ui, TanStack Query, Supabase Auth) |
| `apps/api` | FastAPI backend (SQLAlchemy 2, Alembic, Pydantic v2) |
| `apps/worker` | Arq background workers and site crawler |
| `packages/core` | Shared Python: settings, models, providers, cost tracking, email |
| `infra` | Local dev services |

## Run it locally
Needs: [uv](https://docs.astral.sh/uv/), Node 24 with pnpm, Postgres 16 (for tests), and Docker *or* `redis-server`.

```
cp .env.example .env        # fill in Supabase etc.
make install                # uv sync + pnpm install
make migrate                # apply database migrations (DATABASE_URL_DIRECT)
make dev                    # redis, api :8000, worker, web :3000
make test && make lint
```
API docs: http://localhost:8000/api/docs. Health: http://localhost:8000/health.

Inspired by [OpenSEO](https://github.com/every-app/open-seo) (MIT).
