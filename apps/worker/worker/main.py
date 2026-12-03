"""Arq worker entry point.

Run with:  arq worker.main.WorkerSettings

Job functions are added milestone by milestone (docs/07): run_site_audit,
submit_rank_checks, collect_rank_results, sweep_stale_jobs, daily_rank_schedule.

M2: sweep_usage_reservations runs every 10 minutes (docs/08 stale reservations).
"""

import logging
from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings

from core.db.session import create_engine, make_sessionmaker
from core.settings import get_settings
from core.usage.metering import sweep_stale_reservations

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


async def startup(ctx: dict[str, Any]) -> None:
    engine = create_engine(get_settings())
    ctx["engine"] = engine
    ctx["sessionmaker"] = make_sessionmaker(engine) if engine is not None else None
    if engine is None:
        logger.warning("DATABASE_URL is not set; database jobs will do nothing")
    logger.info("worker started")


async def shutdown(ctx: dict[str, Any]) -> None:
    engine = ctx.get("engine")
    if engine is not None:
        await engine.dispose()
    logger.info("worker stopped")


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


class WorkerSettings:
    functions: ClassVar[list[Any]] = [ping, sweep_usage_reservations]
    cron_jobs: ClassVar[list[Any]] = [
        cron(sweep_usage_reservations, minute=set(range(0, 60, 10)), run_at_startup=True)
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = redis_settings()
    max_jobs = 10
    job_timeout = 2 * 60 * 60  # 2 hours: the longest job (site audit), docs/07
