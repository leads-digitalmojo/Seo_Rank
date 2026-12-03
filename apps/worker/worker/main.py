"""Arq worker entry point.

Run with:  arq worker.main.WorkerSettings

Job functions are added milestone by milestone (docs/07): run_site_audit,
submit_rank_checks, collect_rank_results, sweep_stale_jobs, daily_rank_schedule.

M2: sweep_usage_reservations runs every 10 minutes (docs/08 stale reservations).
M4: collect_rank_results every 10 minutes, daily_rank_schedule at 02:00 UTC (docs/07).
M5: run_site_audit (enqueued by the API), sweep_stale_audits every 5 minutes.
"""

import logging
import uuid
from typing import Any, ClassVar

from arq import cron, func
from arq.connections import RedisSettings

from core.audit import job as audit_job
from core.db.session import create_engine, make_sessionmaker
from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.provider import DataForSeoProvider
from core.rank import checks
from core.settings import get_settings
from core.storage import get_storage
from core.usage.alerts import owner_email_alerts
from core.usage.metering import Meter, UsageContext, sweep_stale_reservations

logger = logging.getLogger(__name__)


async def ping(ctx: dict[str, Any]) -> str:
    """Trivial job used to check that the queue works end to end."""
    return "pong"


async def sweep_usage_reservations(ctx: dict[str, Any]) -> int:
    """Settle paid-call reservations left open for over an hour (process died mid-call)."""
    sessionmaker = ctx.get("sessionmaker")
    if sessionmaker is None:
        return 0
    return await sweep_stale_reservations(sessionmaker)


def dataforseo_factory(ctx: dict[str, Any]) -> checks.ProviderFactory:
    """A metered DataForSEO provider per caller (a new client each: its cap is per instance)."""

    def build(usage: UsageContext) -> DataForSeoProvider:
        return DataForSeoProvider(DataForSeoClient(get_settings()), ctx["meter"], usage)

    return build


async def collect_rank_results(ctx: dict[str, Any]) -> dict[str, int]:
    """Read finished rank-check searches (free) and post second reads where needed."""
    if ctx.get("sessionmaker") is None:
        return {}
    return await checks.collect(ctx["sessionmaker"], dataforseo_factory(ctx))


async def daily_rank_schedule(ctx: dict[str, Any]) -> dict[str, int]:
    """Start the daily rank check of every project with tracked keywords (paid)."""
    if ctx.get("sessionmaker") is None:
        return {}
    return await checks.run_daily_checks(ctx["sessionmaker"], ctx["meter"], dataforseo_factory(ctx))


async def run_site_audit(ctx: dict[str, Any], audit_id: str) -> None:
    """Crawl a site and record its issues. Safe to retry: it resumes from saved pages."""
    deps = ctx.get("audit_deps")
    if deps is None:
        logger.warning("site audit %s skipped: no database", audit_id)
        return
    await audit_job.run_audit(deps, uuid.UUID(audit_id))


async def sweep_stale_audits(ctx: dict[str, Any]) -> int:
    """Fail audits with no progress for 30 minutes (the worker died) or never started."""
    if ctx.get("sessionmaker") is None:
        return 0
    return await audit_job.sweep_stale_audits(ctx["sessionmaker"])


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    engine = create_engine(settings)
    ctx["engine"] = engine
    ctx["sessionmaker"] = make_sessionmaker(engine) if engine is not None else None
    if engine is None:
        logger.warning("DATABASE_URL is not set; database jobs will do nothing")
    else:
        sessionmaker = ctx["sessionmaker"]
        ctx["meter"] = Meter(
            sessionmaker, settings, on_alert=owner_email_alerts(sessionmaker, settings)
        )
        ctx["audit_deps"] = audit_job.AuditDeps(
            sessionmaker=sessionmaker,
            settings=settings,
            fetcher_factory=audit_job.default_fetcher_factory(settings),
            provider_factory=dataforseo_factory(ctx),
            storage=get_storage(),
        )
    logger.info("worker started")


async def shutdown(ctx: dict[str, Any]) -> None:
    engine = ctx.get("engine")
    if engine is not None:
        await engine.dispose()
    logger.info("worker stopped")


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        ping,
        sweep_usage_reservations,
        func(collect_rank_results, timeout=5 * 60),  # docs/07: rank collect 5 minutes
        daily_rank_schedule,
        # A 500-page audit takes minutes; 5,000 pages with a Crawl-delay can take an
        # hour or more. Retried after a worker crash: the job resumes, never re-pays.
        func(run_site_audit, timeout=2 * 60 * 60, max_tries=3),
        sweep_stale_audits,
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(sweep_usage_reservations, minute=set(range(0, 60, 10)), run_at_startup=True),
        # Offset from the sweeper; unique=True (default) keeps one run at a time.
        cron(collect_rank_results, minute=set(range(5, 60, 10)), timeout=5 * 60),
        cron(daily_rank_schedule, hour={2}, minute={0}, timeout=60 * 60),
        cron(sweep_stale_audits, minute=set(range(2, 60, 5))),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = redis_settings()
    max_jobs = 10
    job_timeout = 2 * 60 * 60  # 2 hours: the longest job (site audit), docs/07
