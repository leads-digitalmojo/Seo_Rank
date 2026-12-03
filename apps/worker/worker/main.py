"""Arq worker entry point.

Run with:  arq worker.main.WorkerSettings

Job functions are added milestone by milestone (docs/07): run_site_audit,
submit_rank_checks, collect_rank_results, sweep_stale_jobs, daily_rank_schedule.

M2: sweep_usage_reservations runs every 10 minutes (docs/08 stale reservations).
M4: collect_rank_results every 10 minutes, daily_rank_schedule at 02:00 UTC (docs/07).
M5: run_site_audit (enqueued by the API), sweep_stale_audits every 5 minutes.
M6: a job that fails on its last try emails the team (OPS_ALERT_EMAIL), at most once
an hour per job, and so does the sweeper when it finds audits whose worker died.
"""

import functools
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar

from arq import cron, func
from arq.connections import RedisSettings
from arq.typing import WorkerCoroutine

from core.audit import job as audit_job
from core.db.session import create_engine, make_sessionmaker
from core.ops_alerts import send_ops_alert
from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.provider import DataForSeoProvider
from core.rank import checks
from core.settings import get_settings
from core.storage import get_storage
from core.usage.alerts import owner_email_alerts
from core.usage.metering import Meter, UsageContext, sweep_stale_reservations

logger = logging.getLogger(__name__)

JobFunc = Callable[..., Awaitable[Any]]
ALERT_EVERY_SECONDS = 60 * 60  # one email per job name per hour, however often it fails
AUDIT_TRIES = 3


def alert_on_failure(job: JobFunc, max_tries: int = 1) -> WorkerCoroutine:
    """Email the team when `job` fails on its last try (docs/10: "a job fails three
    times"). The error is raised again, so Arq records the failure as usual."""

    @functools.wraps(job)
    async def run(ctx: dict[Any, Any], *args: Any, **kwargs: Any) -> Any:
        try:
            return await job(ctx, *args, **kwargs)
        except Exception as exc:
            if ctx.get("job_try", 1) >= max_tries:
                await report_job_failure(ctx, job.__name__, exc)
            raise

    return run


async def report_job_failure(ctx: dict[str, Any], name: str, exc: Exception) -> None:
    try:
        redis = ctx.get("redis")
        key = f"ops-alert:{name}"
        if redis is not None and not await redis.set(key, "1", nx=True, ex=ALERT_EVERY_SECONDS):
            return  # the team already heard about this job in the last hour
        tries = ctx.get("job_try", 1)
        text = (
            f"The background job {name} failed on try {tries}, its last.\n\n"
            f"Error: {type(exc).__name__}: {str(exc)[:300]}\n\n"
            f"Job id: {ctx.get('job_id')}. Worker logs: docker compose logs worker"
        )
        await send_ops_alert(get_settings(), f"Job {name} failed", text)
    except Exception:
        logger.warning("could not send the job failure alert for %s", name, exc_info=True)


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
    failed = await audit_job.sweep_stale_audits(ctx["sessionmaker"])
    if failed:
        text = (
            f"{failed} site audit(s) were marked failed: they made no progress for 30 minutes "
            "or never started, so the worker probably stopped or restarted.\n\n"
            "Check the worker: docker compose ps, docker compose logs worker"
        )
        await send_ops_alert(get_settings(), "Site audits stopped", text)
    return failed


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
        func(alert_on_failure(sweep_usage_reservations)),
        func(alert_on_failure(collect_rank_results), timeout=5 * 60),  # docs/07: 5 minutes
        func(alert_on_failure(daily_rank_schedule)),
        # A 500-page audit takes minutes; 5,000 pages with a Crawl-delay can take an
        # hour or more. Retried after a worker crash: the job resumes, never re-pays.
        func(
            alert_on_failure(run_site_audit, AUDIT_TRIES),
            timeout=2 * 60 * 60,
            max_tries=AUDIT_TRIES,
        ),
        func(alert_on_failure(sweep_stale_audits)),
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(
            alert_on_failure(sweep_usage_reservations),
            minute=set(range(0, 60, 10)),
            run_at_startup=True,
        ),
        # Offset from the sweeper; unique=True (default) keeps one run at a time.
        cron(
            alert_on_failure(collect_rank_results),
            minute=set(range(5, 60, 10)),
            timeout=5 * 60,
        ),
        cron(alert_on_failure(daily_rank_schedule), hour={2}, minute={0}, timeout=60 * 60),
        cron(alert_on_failure(sweep_stale_audits), minute=set(range(2, 60, 5))),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = redis_settings()
    max_jobs = 10
    job_timeout = 2 * 60 * 60  # 2 hours: the longest job (site audit), docs/07
