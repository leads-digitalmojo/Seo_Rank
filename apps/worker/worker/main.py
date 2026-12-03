"""Arq worker entry point.

Run with:  arq worker.main.WorkerSettings

Job functions are added milestone by milestone (docs/07): run_site_audit,
submit_rank_checks, collect_rank_results, sweep_stale_jobs, daily_rank_schedule.

M2: sweep_usage_reservations runs every 10 minutes (docs/08 stale reservations).
M4: collect_rank_results every 10 minutes, daily_rank_schedule at 02:00 UTC (docs/07).
"""

import logging
from typing import Any, ClassVar

from arq import cron, func
from arq.connections import RedisSettings

from core.db.session import create_engine, make_sessionmaker
from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.provider import DataForSeoProvider
from core.rank import checks
from core.settings import get_settings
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
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(sweep_usage_reservations, minute=set(range(0, 60, 10)), run_at_startup=True),
        # Offset from the sweeper; unique=True (default) keeps one run at a time.
        cron(collect_rank_results, minute=set(range(5, 60, 10)), timeout=5 * 60),
        cron(daily_rank_schedule, hour={2}, minute={0}, timeout=60 * 60),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = redis_settings()
    max_jobs = 10
    job_timeout = 2 * 60 * 60  # 2 hours: the longest job (site audit), docs/07
