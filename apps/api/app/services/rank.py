"""Rank checks from the API: "check now" (with a dry-run estimate) and check history.

The checks themselves live in core.rank.checks, shared with the worker's daily run.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import CAN_RUN_PAID_TOOLS, require_project
from app.auth import CurrentUser
from app.db import get_sessionmaker
from app.errors import ApiError
from app.pagination import encode_cursor, paginate
from app.providers import DataForSeoFactory
from app.schemas import Page, RankCheckEstimate, RankCheckOut
from core.db.models import RankCheckBatch, RankCheckStatus
from core.rank import checks
from core.usage.metering import Meter, UsageContext


async def check_now(
    session: AsyncSession,
    user: CurrentUser,
    project_id: uuid.UUID,
    factory: DataForSeoFactory,
    meter: Meter,
    dry_run: bool,
) -> RankCheckOut | RankCheckEstimate:
    project, _ = await require_project(session, project_id, user, roles=CAN_RUN_PAID_TOOLS)
    if dry_run:
        keywords = await checks.active_keywords(session, project)
        estimate = checks.check_estimate([k.keyword for k in keywords], project.rank_depth)
        ctx = UsageContext(org_id=project.org_id, feature=checks.FEATURE, project_id=project.id)
        remaining = await meter.remaining(ctx)
        running = await session.scalar(
            select(RankCheckBatch.id).where(
                RankCheckBatch.org_id == project.org_id,
                RankCheckBatch.project_id == project.id,
                RankCheckBatch.status == RankCheckStatus.running,
            )
        )
        return RankCheckEstimate(
            keyword_count=len(keywords),
            depth=project.rank_depth,
            estimate_usd=estimate,
            remaining_usd=remaining,
            allowed=bool(keywords) and estimate <= remaining and running is None,
            running=running is not None,
        )

    sessionmaker = get_sessionmaker()
    assert sessionmaker is not None  # the request session above already needed it
    try:
        batch_id = await checks.start_check(
            sessionmaker, meter, factory, project.id, "manual", user.id
        )
    except checks.RankCheckError as exc:
        status = 409 if exc.code == "rank_check_running" else 422
        raise ApiError(status, exc.code, exc.message) from exc
    batch = await session.scalar(
        select(RankCheckBatch).where(
            RankCheckBatch.org_id == project.org_id, RankCheckBatch.id == batch_id
        )
    )
    assert batch is not None
    return RankCheckOut.model_validate(batch)


async def list_checks(
    session: AsyncSession, user: CurrentUser, project_id: uuid.UUID, limit: int, cursor: str | None
) -> Page[RankCheckOut]:
    project, _ = await require_project(session, project_id, user)
    stmt = select(RankCheckBatch).where(
        RankCheckBatch.org_id == project.org_id, RankCheckBatch.project_id == project.id
    )
    rows = list(
        (
            await session.scalars(
                paginate(stmt, RankCheckBatch.submitted_at, RankCheckBatch.id, limit, cursor)
            )
        ).all()
    )
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = encode_cursor(last.submitted_at, last.id)
    return Page[RankCheckOut](
        items=[RankCheckOut.model_validate(r) for r in rows[:limit]], next_cursor=next_cursor
    )
