"""Organizations and members."""

import logging
import re
import secrets
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import CAN_MANAGE_MEMBERS, forbidden, not_found, require_member
from app.auth import CurrentUser
from app.errors import ApiError
from app.pagination import encode_cursor, paginate
from app.schemas import MemberOut, OrgCreate, OrgOut, OrgSummary, OrgUpdate, Page
from app.services import usage
from core.db.models import Organization, OrgMember, Profile, Role
from core.settings import get_settings
from core.usage.metering import set_current_budget

logger = logging.getLogger(__name__)

# Roles an admin may hand out or change (docs/09: "admin can change member and viewer only").
ADMIN_ASSIGNABLE = {Role.member, Role.viewer}


def make_slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "org"
    return f"{base}-{secrets.token_hex(3)}"


async def org_out(session: AsyncSession, org: Organization, role: str) -> OrgOut:
    spent, reserved = await usage.month_totals(session, org.id)
    return OrgOut(
        id=org.id,
        name=org.name,
        slug=org.slug,
        monthly_budget_usd=org.monthly_budget_usd,
        spent_this_month_usd=spent,
        reserved_this_month_usd=reserved,
        budget_warning=usage.is_warning(org.monthly_budget_usd, spent, reserved),
        role=role,
        created_at=org.created_at,
    )


async def list_my_orgs(session: AsyncSession, user: CurrentUser) -> list[OrgSummary]:
    rows = await session.execute(
        select(Organization, OrgMember.role)
        .join(OrgMember, OrgMember.org_id == Organization.id)
        .where(OrgMember.user_id == user.id)
        .order_by(Organization.name)
    )
    return [OrgSummary(id=o.id, name=o.name, slug=o.slug, role=role) for o, role in rows]


async def create_org(session: AsyncSession, user: CurrentUser, body: OrgCreate) -> OrgOut:
    org = Organization(
        id=uuid.uuid4(),
        name=body.name.strip(),
        slug=make_slug(body.name),
        monthly_budget_usd=get_settings().default_org_monthly_budget_usd,
    )
    session.add(org)
    await session.flush()
    session.add(OrgMember(org_id=org.id, user_id=user.id, role=Role.owner))
    await session.commit()
    await session.refresh(org)
    return await org_out(session, org, Role.owner)


async def get_org(session: AsyncSession, user: CurrentUser, org_id: uuid.UUID) -> OrgOut:
    member = await require_member(session, org_id, user)
    org = await session.get(Organization, org_id)
    if org is None:
        raise not_found()
    return await org_out(session, org, member.role)


async def update_org(
    session: AsyncSession, user: CurrentUser, org_id: uuid.UUID, body: OrgUpdate
) -> OrgOut:
    member = await require_member(session, org_id, user, roles={Role.owner, Role.admin})
    org = await session.get(Organization, org_id)
    if org is None:
        raise not_found()
    if body.monthly_budget_usd is not None:
        if member.role != Role.owner:
            raise forbidden()
        logger.info(
            "budget change org=%s user=%s from=%s to=%s",
            org.id,
            user.id,
            org.monthly_budget_usd,
            body.monthly_budget_usd,
        )
        org.monthly_budget_usd = body.monthly_budget_usd
        await set_current_budget(session, org.id, body.monthly_budget_usd)
    if body.name is not None:
        org.name = body.name.strip()
    await session.commit()
    return await org_out(session, org, member.role)


async def list_members(
    session: AsyncSession, user: CurrentUser, org_id: uuid.UUID, limit: int, cursor: str | None
) -> Page[MemberOut]:
    await require_member(session, org_id, user)
    stmt = (
        select(OrgMember, Profile)
        .join(Profile, Profile.id == OrgMember.user_id)
        .where(OrgMember.org_id == org_id)
    )
    rows = list(
        await session.execute(paginate(stmt, OrgMember.created_at, OrgMember.id, limit, cursor))
    )
    items = [
        MemberOut(
            user_id=m.user_id,
            email=p.email,
            full_name=p.full_name,
            role=m.role,
            joined_at=m.created_at,
        )
        for m, p in rows[:limit]
    ]
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1][0]
        next_cursor = encode_cursor(last.created_at, last.id)
    return Page[MemberOut](items=items, next_cursor=next_cursor)


async def _owner_count_locked(session: AsyncSession, org_id: uuid.UUID) -> int:
    """Count owners while locking their rows, so two concurrent demotions cannot both pass."""
    owners = await session.scalars(
        select(OrgMember.id)
        .where(OrgMember.org_id == org_id, OrgMember.role == Role.owner)
        .with_for_update()
    )
    return len(list(owners))


async def _load_target(session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> OrgMember:
    target: OrgMember | None = await session.scalar(
        select(OrgMember)
        .where(OrgMember.org_id == org_id, OrgMember.user_id == user_id)
        .with_for_update()
    )
    if target is None:
        raise not_found()
    return target


def last_owner_error() -> ApiError:
    return ApiError(409, "last_owner", "An organization must keep at least one owner")


async def change_role(
    session: AsyncSession,
    user: CurrentUser,
    org_id: uuid.UUID,
    target_user_id: uuid.UUID,
    role: Role,
) -> MemberOut:
    actor = await require_member(session, org_id, user, roles=CAN_MANAGE_MEMBERS)
    target = await _load_target(session, org_id, target_user_id)
    if actor.role == Role.admin and (
        Role(target.role) not in ADMIN_ASSIGNABLE or role not in ADMIN_ASSIGNABLE
    ):
        raise forbidden()
    if target.role == Role.owner and role != Role.owner:
        if await _owner_count_locked(session, org_id) <= 1:
            raise last_owner_error()
    target.role = role
    await session.commit()
    profile = await session.get(Profile, target.user_id)
    return MemberOut(
        user_id=target.user_id,
        email=profile.email if profile else "",
        full_name=profile.full_name if profile else None,
        role=target.role,
        joined_at=target.created_at,
    )


async def remove_member(
    session: AsyncSession, user: CurrentUser, org_id: uuid.UUID, target_user_id: uuid.UUID
) -> None:
    actor = await require_member(session, org_id, user, roles=CAN_MANAGE_MEMBERS)
    target = await _load_target(session, org_id, target_user_id)
    if actor.role == Role.admin and Role(target.role) not in ADMIN_ASSIGNABLE:
        raise forbidden()
    if target.role == Role.owner and await _owner_count_locked(session, org_id) <= 1:
        raise last_owner_error()
    await session.delete(target)
    await session.commit()


async def count_members(session: AsyncSession, org_id: uuid.UUID) -> int:
    return int(await session.scalar(select(func.count()).where(OrgMember.org_id == org_id)) or 0)
