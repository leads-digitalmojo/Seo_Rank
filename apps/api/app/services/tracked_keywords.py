"""Tracked keywords: the keywords a project follows in rank tracking.

Adding one is free now, but every active keyword is checked daily from M4 on, and
each check is paid. So the same roles that run paid tools manage this list, and a
project may track at most MAX_ACTIVE_PER_PROJECT keywords.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import CAN_RUN_PAID_TOOLS, forbidden, not_found, require_project
from app.auth import CurrentUser
from app.errors import ApiError
from app.pagination import encode_cursor, paginate
from app.schemas import Page, TrackedKeywordOut, TrackKeywordsRequest, TrackKeywordsResult
from app.services.research import market, seed_key
from core.db.models import OrgMember, Project, Role, TrackedKeyword

MAX_ACTIVE_PER_PROJECT = 1000
MAX_KEYWORD_CHARS = 200


async def track(
    session: AsyncSession, user: CurrentUser, project_id: uuid.UUID, body: TrackKeywordsRequest
) -> TrackKeywordsResult:
    project, _ = await require_project(session, project_id, user, roles=CAN_RUN_PAID_TOOLS)
    country, language = market(project, body.country_code, body.language_code)

    keywords: list[str] = []
    for raw in body.keywords:
        keyword = seed_key(raw)
        if not keyword or len(keyword) > MAX_KEYWORD_CHARS:
            raise ApiError(
                422, "validation_error", f"Keywords must be 1 to {MAX_KEYWORD_CHARS} characters"
            )
        if keyword not in keywords:
            keywords.append(keyword)

    existing = {
        k.keyword: k
        for k in (
            await session.scalars(
                select(TrackedKeyword).where(
                    TrackedKeyword.org_id == project.org_id,
                    TrackedKeyword.project_id == project.id,
                    TrackedKeyword.keyword.in_(keywords),
                    TrackedKeyword.country_code == country,
                    TrackedKeyword.device == body.device,
                )
            )
        ).all()
    }
    already = [k for k in keywords if k in existing and existing[k].active]
    to_add = [k for k in keywords if k not in already]

    active_count = await session.scalar(
        select(func.count())
        .select_from(TrackedKeyword)
        .where(
            TrackedKeyword.org_id == project.org_id,
            TrackedKeyword.project_id == project.id,
            TrackedKeyword.active.is_(True),
        )
    )
    if (active_count or 0) + len(to_add) > MAX_ACTIVE_PER_PROJECT:
        raise ApiError(
            409,
            "tracking_limit",
            f"A project can track at most {MAX_ACTIVE_PER_PROJECT} keywords.",
            {"active": active_count, "adding": len(to_add)},
        )

    if to_add:
        stmt = insert(TrackedKeyword).values(
            [
                {
                    "id": uuid.uuid4(),
                    "org_id": project.org_id,
                    "project_id": project.id,
                    "keyword": k,
                    "country_code": country,
                    "language_code": language,
                    "device": body.device,
                    "active": True,
                    "created_by": user.id,
                }
                for k in to_add
            ]
        )
        # Re-adding a keyword that was stopped turns it back on.
        stmt = stmt.on_conflict_do_update(
            constraint="uq_tracked_keywords_project_id",
            set_={"active": True, "language_code": stmt.excluded.language_code},
        )
        await session.execute(stmt)
    await session.commit()

    rows = (
        await session.scalars(
            select(TrackedKeyword).where(
                TrackedKeyword.org_id == project.org_id,
                TrackedKeyword.project_id == project.id,
                TrackedKeyword.keyword.in_(keywords),
                TrackedKeyword.country_code == country,
                TrackedKeyword.device == body.device,
            )
        )
    ).all()
    return TrackKeywordsResult(
        added=len(to_add),
        already_tracked=len(already),
        items=[TrackedKeywordOut.model_validate(r) for r in rows],
    )


async def list_tracked(
    session: AsyncSession, user: CurrentUser, project_id: uuid.UUID, limit: int, cursor: str | None
) -> Page[TrackedKeywordOut]:
    project, _ = await require_project(session, project_id, user)
    stmt = select(TrackedKeyword).where(
        TrackedKeyword.org_id == project.org_id,
        TrackedKeyword.project_id == project.id,
        TrackedKeyword.active.is_(True),
    )
    rows = list(
        (
            await session.scalars(
                paginate(stmt, TrackedKeyword.created_at, TrackedKeyword.id, limit, cursor)
            )
        ).all()
    )
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = encode_cursor(last.created_at, last.id)
    return Page[TrackedKeywordOut](
        items=[TrackedKeywordOut.model_validate(r) for r in rows[:limit]],
        next_cursor=next_cursor,
    )


async def stop_tracking(session: AsyncSession, user: CurrentUser, tracked_id: uuid.UUID) -> None:
    """Stop tracking (the row stays, so M4's rank history is kept)."""
    # The id alone says nothing about the org: join through the caller's memberships.
    found = (
        await session.execute(
            select(TrackedKeyword, OrgMember)
            .join(OrgMember, OrgMember.org_id == TrackedKeyword.org_id)
            .join(Project, Project.id == TrackedKeyword.project_id)
            .where(
                TrackedKeyword.id == tracked_id,
                TrackedKeyword.active.is_(True),
                OrgMember.user_id == user.id,
                Project.archived_at.is_(None),
            )
        )
    ).first()
    if found is None:
        raise not_found()
    row, member = found
    if Role(member.role) not in CAN_RUN_PAID_TOOLS:
        raise forbidden()
    row.active = False
    await session.commit()
