"""Rank checks (docs/07 "Rank checks"): submit queued Google searches, collect them later.

The flow, shared by the API ("check now") and the worker (daily schedule, collector):

1. start_check: one batch per project check. Active tracked keywords are grouped by
   (country, language, device) and posted to DataForSEO's standard queue, up to 100
   searches per POST. Each POST is metered (estimate, reserve, call, settle). The total
   is checked against the budget first, so an over-budget check is refused up front.
2. collect (every 10 minutes): read each queued task (free). A finished search gives
   the keyword's position: the organic rank of the first result on the project's
   domain (www and subdomains count, other sites with the name inside do not).
3. A second read is posted (at most 2 retries per keyword, CLAUDE.md rule 4) when a
   task failed, or when a keyword that ranked before is missing: Google sometimes
   serves scrapers a page that leaves real results out. The best read wins.
4. When none of a keyword's reads is still queued, its rank result is written; when
   none of a batch's reads is queued, the batch is done.
"""

import asyncio
import logging
import uuid
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.db.models import (
    Project,
    RankCheckBatch,
    RankCheckStatus,
    RankCheckTask,
    RankResult,
    RankTaskStatus,
    TrackedKeyword,
)
from core.providers.base import SeoDataProvider, SerpItem, SerpResult, SerpTask
from core.providers.dataforseo import pricing
from core.providers.errors import BudgetExceeded, ProviderError
from core.usage.metering import Meter, UsageContext

logger = logging.getLogger(__name__)

FEATURE = "rank_tracking"
MAX_ATTEMPTS = 3  # the first read plus at most 2 more
TASK_TIMEOUT = timedelta(hours=3)  # standard queue: usually minutes, at most about 2 hours
COLLECT_LIMIT = 500  # queued tasks read per collector run
COLLECT_CONCURRENCY = 8
SCHEDULE_GAP = timedelta(hours=12)  # skip the daily check if one ran this recently

ProviderFactory = Callable[[UsageContext], SeoDataProvider]


class RankCheckError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class KeywordRead:
    """A keyword to search, and which read of it this is."""

    keyword_id: uuid.UUID
    keyword: str
    country: str
    language: str
    device: str
    attempt: int


# ---------------------------------------------------------------- matching


def bare_host(host: str) -> str:
    host = host.strip().lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def match_position(items: Sequence[SerpItem], domain: str) -> tuple[int | None, str | None]:
    """(position, url) of the first organic result on `domain` or its subdomains.

    Position is `rank_group`, the rank among organic results, which is what people
    mean by "my ranking"; `rank_absolute` also counts ads, maps and other boxes.
    """
    target = bare_host(domain)
    for item in items:
        if item.type != "organic" or not item.domain:
            continue
        host = bare_host(item.domain)
        if host == target or host.endswith("." + target):
            return item.rank_group or item.rank_absolute, item.url
    return None, None


def serp_features(items: Sequence[SerpItem]) -> list[str]:
    """Kinds of results on the page besides plain organic ones (ads, maps, videos...)."""
    return sorted({i.type for i in items if i.type != "organic"})


# ---------------------------------------------------------------- start a check


async def active_keywords(session: AsyncSession, project: Project) -> list[TrackedKeyword]:
    rows = await session.scalars(
        select(TrackedKeyword).where(
            TrackedKeyword.org_id == project.org_id,
            TrackedKeyword.project_id == project.id,
            TrackedKeyword.active.is_(True),
        )
    )
    return list(rows.all())


def check_estimate(keywords: Sequence[str], depth: int) -> Decimal:
    """Upper bound for one read of every keyword (second reads are reserved separately)."""
    return pricing.estimate(
        "serp_submit", keywords=list(keywords), depth=depth, resolve_poisoned=True
    )


async def start_check(
    sessionmaker: async_sessionmaker[AsyncSession],
    meter: Meter,
    factory: ProviderFactory,
    project_id: uuid.UUID,
    trigger: str,
    user_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Queue one read of every active keyword. Returns the batch id.

    Raises RankCheckError (no_keywords, rank_check_running) or BudgetExceeded.
    """
    async with sessionmaker() as session:
        project = await session.get(Project, project_id)
        if project is None or project.archived_at is not None:
            raise RankCheckError("not_found", "Project not found")
        keywords = await active_keywords(session, project)
        if not keywords:
            raise RankCheckError("no_keywords", "Add keywords to track first.")
        batch = RankCheckBatch(
            id=uuid.uuid4(),
            org_id=project.org_id,
            project_id=project.id,
            status=RankCheckStatus.running,
            trigger=trigger,
            depth=project.rank_depth,
            keyword_count=len(keywords),
            created_by=user_id,
        )
        session.add(batch)
        try:
            await session.commit()
        except IntegrityError as exc:  # uq_rank_check_batches_one_running
            raise RankCheckError(
                "rank_check_running", "A rank check for this project is already running."
            ) from exc
        reads = [
            KeywordRead(k.id, k.keyword, k.country_code, k.language_code, k.device, 1)
            for k in keywords
        ]
        ctx = UsageContext(
            org_id=project.org_id, feature=FEATURE, user_id=user_id, project_id=project.id
        )
        batch_id, depth = batch.id, batch.depth

    try:
        await meter.check(ctx, check_estimate([r.keyword for r in reads], depth))
    except BudgetExceeded:
        await _close_batch(
            sessionmaker, batch_id, RankCheckStatus.failed, "The monthly budget is used up."
        )
        raise
    await submit_reads(sessionmaker, factory(ctx), batch_id, ctx.org_id, depth, reads)
    await finalize(sessionmaker, [batch_id])
    return batch_id


async def submit_reads(
    sessionmaker: async_sessionmaker[AsyncSession],
    provider: SeoDataProvider,
    batch_id: uuid.UUID,
    org_id: uuid.UUID,
    depth: int,
    reads: Sequence[KeywordRead],
) -> None:
    """Post reads in groups of one market and device, 100 per POST, and record each task.

    If the budget runs out or DataForSEO fails, the reads not posted are recorded as
    failed (so their keywords still finish) and the batch keeps the reason.
    """
    groups: dict[tuple[str, str, str], list[KeywordRead]] = defaultdict(list)
    for read in reads:
        groups[(read.country, read.language, read.device)].append(read)

    stop_reason: str | None = None
    for (country, language, _device), group in groups.items():
        for start in range(0, len(group), pricing.SERP_MAX_TASKS_PER_POST):
            chunk = group[start : start + pricing.SERP_MAX_TASKS_PER_POST]
            by_tag = {str(r.keyword_id): r for r in chunk}
            rows: list[RankCheckTask] = []
            cost = Decimal(0)
            if stop_reason is None:
                try:
                    result = await provider.serp_submit(
                        [
                            SerpTask(tag=t, keyword=r.keyword, device=r.device)
                            for t, r in by_tag.items()
                        ],
                        country,
                        language,
                        depth,
                    )
                except BudgetExceeded:
                    stop_reason = "Stopped early: the monthly budget ran out."
                except ProviderError as exc:
                    logger.warning("rank check %s: submit failed: %s", batch_id, exc)
                    stop_reason = f"Stopped early: {exc}"
                else:
                    cost = result.cost_usd
                    for submitted in result.tasks:
                        read = by_tag[submitted.tag]
                        rows.append(
                            _task_row(org_id, batch_id, read, submitted.task_id, submitted.error)
                        )
            if stop_reason is not None and not rows:
                rows = [_task_row(org_id, batch_id, r, None, stop_reason) for r in chunk]
            async with sessionmaker() as session, session.begin():
                session.add_all(rows)
                batch = await session.get(RankCheckBatch, batch_id, with_for_update=True)
                assert batch is not None
                batch.cost_usd += cost
                if stop_reason and not batch.error:
                    batch.error = stop_reason


def _task_row(
    org_id: uuid.UUID,
    batch_id: uuid.UUID,
    read: KeywordRead,
    provider_task_id: str | None,
    error: str | None,
) -> RankCheckTask:
    return RankCheckTask(
        id=uuid.uuid4(),
        org_id=org_id,
        batch_id=batch_id,
        tracked_keyword_id=read.keyword_id,
        attempt=read.attempt,
        provider_task_id=provider_task_id,
        status=RankTaskStatus.queued if provider_task_id else RankTaskStatus.failed,
        error=None if provider_task_id else (error or "DataForSEO did not accept the search"),
        collected_at=None if provider_task_id else datetime.now(UTC),
    )


# ---------------------------------------------------------------- collect


@dataclass
class _Queued:
    task: RankCheckTask
    keyword: TrackedKeyword
    batch: RankCheckBatch
    project: Project


async def collect(
    sessionmaker: async_sessionmaker[AsyncSession],
    factory: ProviderFactory,
    now: datetime | None = None,
) -> dict[str, int]:
    """Read queued searches, store positions, post second reads, finish keywords and batches."""
    now = now or datetime.now(UTC)
    async with sessionmaker() as session:
        rows = (
            await session.execute(
                select(RankCheckTask, TrackedKeyword, RankCheckBatch, Project)
                .join(TrackedKeyword, TrackedKeyword.id == RankCheckTask.tracked_keyword_id)
                .join(RankCheckBatch, RankCheckBatch.id == RankCheckTask.batch_id)
                .join(Project, Project.id == RankCheckBatch.project_id)
                .where(RankCheckTask.status == RankTaskStatus.queued)
                .order_by(RankCheckTask.posted_at)
                .limit(COLLECT_LIMIT)
            )
        ).all()
        queued = [_Queued(*row) for row in rows]
        ranked_before = await _ranked_before(session, queued)

    # One provider per org: reading is free, but the client is built per caller.
    providers: dict[uuid.UUID, SeoDataProvider] = {}
    for q in queued:
        if q.batch.org_id not in providers:
            providers[q.batch.org_id] = factory(
                UsageContext(org_id=q.batch.org_id, feature=FEATURE, project_id=q.project.id)
            )
    limit = asyncio.Semaphore(COLLECT_CONCURRENCY)

    async def read(q: _Queued) -> SerpResult | None:
        async with limit:
            try:
                assert q.task.provider_task_id is not None
                return await providers[q.batch.org_id].serp_collect(q.task.provider_task_id)
            except ProviderError as exc:  # try again next run (free)
                logger.warning("rank task %s: collect failed: %s", q.task.id, exc)
                return None

    outcomes = await asyncio.gather(*(read(q) for q in queued))

    stats = {"collected": 0, "pending": 0, "failed": 0, "retried": 0}
    retries: dict[uuid.UUID, list[KeywordRead]] = defaultdict(list)
    async with sessionmaker() as session, session.begin():
        for q, outcome in zip(queued, outcomes, strict=True):
            task = await session.get(RankCheckTask, q.task.id, with_for_update=True)
            if task is None or task.status != RankTaskStatus.queued:
                continue
            if outcome is None or outcome.status == "pending":
                if now - task.posted_at > TASK_TIMEOUT:
                    task.status = RankTaskStatus.failed
                    task.error = "No result from DataForSEO within 3 hours."
                    task.collected_at = now
                    stats["failed"] += 1
                else:
                    stats["pending"] += 1
                continue
            task.collected_at = now
            retry = False
            if outcome.status == "failed":
                task.status = RankTaskStatus.failed
                task.error = outcome.message
                stats["failed"] += 1
                retry = task.attempt < MAX_ATTEMPTS
            else:
                task.status = RankTaskStatus.done
                task.position, task.url = match_position(outcome.items, q.project.domain)
                task.serp_features = serp_features(outcome.items)
                stats["collected"] += 1
                # A miss on a keyword that ranked before is suspect: read it once more.
                retry = (
                    task.position is None and task.attempt == 1 and q.keyword.id in ranked_before
                )
            if retry and q.keyword.active:
                retries[q.batch.id].append(
                    KeywordRead(
                        q.keyword.id,
                        q.keyword.keyword,
                        q.keyword.country_code,
                        q.keyword.language_code,
                        q.keyword.device,
                        task.attempt + 1,
                    )
                )

    batches = {q.batch.id: q for q in queued}
    for batch_id, reads in retries.items():
        q = batches[batch_id]
        ctx = UsageContext(org_id=q.batch.org_id, feature=FEATURE, project_id=q.project.id)
        await submit_reads(sessionmaker, factory(ctx), batch_id, ctx.org_id, q.batch.depth, reads)
        stats["retried"] += len(reads)

    await finalize(sessionmaker)
    return stats


async def _ranked_before(session: AsyncSession, queued: Sequence[_Queued]) -> set[uuid.UUID]:
    """Keywords among `queued` whose latest earlier result had a position."""
    ids = {q.keyword.id for q in queued}
    if not ids:
        return set()
    latest = (
        select(
            RankResult.tracked_keyword_id,
            RankResult.position,
            func.row_number()
            .over(partition_by=RankResult.tracked_keyword_id, order_by=RankResult.checked_at.desc())
            .label("n"),
        )
        .where(RankResult.tracked_keyword_id.in_(ids))
        .subquery()
    )
    rows = await session.execute(
        select(latest.c.tracked_keyword_id).where(latest.c.n == 1, latest.c.position.is_not(None))
    )
    return set(rows.scalars().all())


# ---------------------------------------------------------------- finish


async def finalize(
    sessionmaker: async_sessionmaker[AsyncSession],
    batch_ids: Sequence[uuid.UUID] | None = None,
) -> None:
    """Write rank results for keywords with no read left in the queue, and close
    batches with nothing left in the queue. Safe to run any number of times."""
    now = datetime.now(UTC)
    async with sessionmaker() as session, session.begin():
        stmt = select(RankCheckBatch).where(RankCheckBatch.status == RankCheckStatus.running)
        if batch_ids is not None:
            stmt = stmt.where(RankCheckBatch.id.in_(batch_ids))
        for batch in (await session.scalars(stmt.with_for_update(skip_locked=True))).all():
            tasks = (
                await session.scalars(
                    select(RankCheckTask).where(
                        RankCheckTask.org_id == batch.org_id, RankCheckTask.batch_id == batch.id
                    )
                )
            ).all()
            done_ids = set(
                (
                    await session.scalars(
                        select(RankResult.tracked_keyword_id).where(
                            RankResult.org_id == batch.org_id, RankResult.batch_id == batch.id
                        )
                    )
                ).all()
            )
            by_keyword: dict[uuid.UUID, list[RankCheckTask]] = defaultdict(list)
            for task in tasks:
                by_keyword[task.tracked_keyword_id].append(task)
            for keyword_id, reads in by_keyword.items():
                if keyword_id in done_ids or any(t.status == RankTaskStatus.queued for t in reads):
                    continue
                answered = [t for t in reads if t.status == RankTaskStatus.done]
                if not answered:
                    continue  # every read failed: no result, the keyword shows its last one
                best = min(answered, key=lambda t: (t.position is None, t.position or 0))
                session.add(
                    RankResult(
                        id=uuid.uuid4(),
                        org_id=batch.org_id,
                        tracked_keyword_id=keyword_id,
                        batch_id=batch.id,
                        checked_at=now,
                        position=best.position,
                        url=best.url,
                        serp_features=best.serp_features,
                        depth=batch.depth,
                    )
                )
                done_ids.add(keyword_id)
            if not any(t.status == RankTaskStatus.queued for t in tasks):
                batch.status = RankCheckStatus.done if done_ids else RankCheckStatus.failed
                if not done_ids and not batch.error:
                    batch.error = "No keyword could be checked."
                batch.completed_at = now


async def _close_batch(
    sessionmaker: async_sessionmaker[AsyncSession],
    batch_id: uuid.UUID,
    status: RankCheckStatus,
    error: str | None,
) -> None:
    async with sessionmaker() as session, session.begin():
        batch = await session.get(RankCheckBatch, batch_id, with_for_update=True)
        if batch is not None:
            batch.status = status
            batch.error = error
            batch.completed_at = datetime.now(UTC)


# ---------------------------------------------------------------- daily schedule


async def run_daily_checks(
    sessionmaker: async_sessionmaker[AsyncSession],
    meter: Meter,
    factory: ProviderFactory,
    now: datetime | None = None,
) -> dict[str, int]:
    """Start the daily check for every project with active keywords (docs/07: 02:00 UTC).

    Skips a project checked in the last 12 hours (for example by "check now") so a
    day's check is not paid twice. One project's failure never stops the others.
    """
    now = now or datetime.now(UTC)
    async with sessionmaker() as session:
        recent = (
            select(RankCheckBatch.project_id)
            .where(RankCheckBatch.submitted_at > now - SCHEDULE_GAP)
            .scalar_subquery()
        )
        project_ids = (
            await session.scalars(
                select(Project.id)
                .where(
                    Project.archived_at.is_(None),
                    Project.id.not_in(recent),
                    select(TrackedKeyword.id)
                    .where(TrackedKeyword.project_id == Project.id, TrackedKeyword.active.is_(True))
                    .exists(),
                )
                .order_by(Project.created_at)
            )
        ).all()
    stats = {"started": 0, "skipped": 0, "failed": 0}
    for project_id in project_ids:
        try:
            await start_check(sessionmaker, meter, factory, project_id, "scheduled")
            stats["started"] += 1
        except (RankCheckError, BudgetExceeded) as exc:
            logger.info("daily rank check skipped for project %s: %s", project_id, exc)
            stats["skipped"] += 1
        except Exception:
            logger.exception("daily rank check failed for project %s", project_id)
            stats["failed"] += 1
    return stats
