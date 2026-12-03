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

## Production
[DEPLOY.md](DEPLOY.md) covers the server, settings, `make deploy`, backups to Google Drive
and the restore drill. [TEAM-GUIDE.md](TEAM-GUIDE.md) is for people using the platform.
CI builds and starts the production images on every push.

## Paid providers and cost control
Every DataForSEO and Anthropic call goes through `packages/core/providers/` and is metered:
estimate, reserve against the org's monthly budget, call, then settle on the real cost in
`usage_events`. Prices live only in `providers/dataforseo/pricing.py` and
`providers/anthropic/pricing.py`.

```
make smoke ORG=<org id>                       # one real Labs call (about $0.01), metered
make smoke ORG=<org id> ARGS="--prices"       # also check pricing.py against the account
make smoke ORG=<org id> ARGS="--domain example.com --ads"   # domain overview + Google Ads volume (about $0.13)
make reconcile                                # weekly: metered spend vs DataForSEO's charges
make locations                                # free: supported countries and languages are current
```

Keyword research and domain overview show their cost before you run them (`?dry_run=true`),
reuse a result from the last 24 hours for free, and are limited to 10 paid requests a minute
per user. Google Ads volume is an opt-in extra request.

Rank tracking checks every tracked keyword once a day at 02:00 UTC (the worker must be
running) and on "Check now". Each project sets how deep to look (top 30 by default). Results
arrive through the worker's collector, which runs every 10 minutes.

```
make smoke ORG=<org id> ARGS="--serp example.com"   # one live rank check for --seed (about $0.013)
```

Site audit crawls up to 500 pages of a project's site (5,000 at most) in the worker, about two
pages a second, obeying robots.txt and its Crawl-delay. It checks broken links, titles,
descriptions, headings, canonicals, noindex, redirects, speed, thin and duplicate pages, and
can add opt-in Lighthouse scores for up to 10 pages ($0.005 each, shown before you start).
The crawler refuses private, internal and cloud-metadata addresses, and checks again after
every redirect. Page HTML and Lighthouse reports go to S3 when `S3_BUCKET` is set; without it,
nothing is stored and the downloads are hidden. When an audit finishes, the person who
started it gets an email.

```
make smoke ORG=<org id> ARGS="--lighthouse https://example.com/"   # one Lighthouse report ($0.005)
```

Inspired by [OpenSEO](https://github.com/every-app/open-seo) (MIT).
