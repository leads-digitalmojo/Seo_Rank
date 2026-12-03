"""Arq worker entry point.

Run with:  arq worker.main.WorkerSettings

Job functions are added milestone by milestone (docs/07): run_site_audit,
submit_rank_checks, collect_rank_results, sweep_stale_jobs, daily_rank_schedule.
"""

import logging
from typing import Any, ClassVar

from arq.connections import RedisSettings

from core.settings import get_settings

logger = logging.getLogger(__name__)


async def ping(ctx: dict[str, Any]) -> str:
    """Trivial job used to check that the queue works end to end."""
    return "pong"


async def startup(ctx: dict[str, Any]) -> None:
    logger.info("worker started")


async def shutdown(ctx: dict[str, Any]) -> None:
    logger.info("worker stopped")


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


class WorkerSettings:
    functions: ClassVar[list[Any]] = [ping]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = redis_settings()
    max_jobs = 10
    job_timeout = 2 * 60 * 60  # 2 hours: the longest job (site audit), docs/07
