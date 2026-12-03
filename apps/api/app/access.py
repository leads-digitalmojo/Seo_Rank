"""Org access checks (docs/09). Every route that takes an org or project id uses these.

Not a member -> 404 (so ids do not leak). Member without the needed role -> 403.
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser
from app.errors import ApiError
from core.db.models import OrgMember, Project, Role

# Who may do what (docs/09 role table).
CAN_MANAGE_PROJECTS = {Role.owner, Role.admin}
CAN_MANAGE_MEMBERS = {Role.owner, Role.admin}
CAN_RUN_PAID_TOOLS = {Role.owner, Role.admin, Role.member}


def not_found(what: str = "Not found") -> ApiError:
    return ApiError(404, "not_found", what)


def forbidden() -> ApiError:
    return ApiError(403, "forbidden", "Your role does not allow this")


async def get_membership(
    session: AsyncSession, org_id: uuid.UUID, user: CurrentUser
) -> OrgMember | None:
    result: OrgMember | None = await session.scalar(
        select(OrgMember).where(OrgMember.org_id == org_id, OrgMember.user_id == user.id)
    )
    return result


async def require_member(
    session: AsyncSession,
    org_id: uuid.UUID,
    user: CurrentUser,
    roles: Iterable[Role] | None = None,
) -> OrgMember:
    member = await get_membership(session, org_id, user)
    if member is None:
        raise not_found()
    if roles is not None and Role(member.role) not in set(roles):
        raise forbidden()
    return member


async def require_project(
    session: AsyncSession,
    project_id: uuid.UUID,
    user: CurrentUser,
    roles: Iterable[Role] | None = None,
    include_archived: bool = False,
) -> tuple[Project, OrgMember]:
    """Load a project only if the caller is a member of its org."""
    row = (
        await session.execute(
            select(Project, OrgMember)
            .join(OrgMember, OrgMember.org_id == Project.org_id)
            .where(Project.id == project_id, OrgMember.user_id == user.id)
        )
    ).first()
    if row is None:
        raise not_found()
    project, member = row
    if project.archived_at is not None and not include_archived:
        raise not_found()
    if roles is not None and Role(member.role) not in set(roles):
        raise forbidden()
    return project, member
