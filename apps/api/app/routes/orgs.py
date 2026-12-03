import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response

from app.auth import CurrentUserDep, SessionDep
from app.pagination import DEFAULT_LIMIT, MAX_LIMIT
from app.schemas import (
    InvitationCreate,
    InvitationOut,
    MemberOut,
    MemberUpdate,
    OrgCreate,
    OrgOut,
    OrgUpdate,
    Page,
)
from app.services import invitations, orgs

router = APIRouter(prefix="/orgs", tags=["orgs"])

Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]


@router.post("", response_model=OrgOut, status_code=201)
async def create_org(body: OrgCreate, user: CurrentUserDep, session: SessionDep) -> OrgOut:
    return await orgs.create_org(session, user, body)


@router.get("/{org_id}", response_model=OrgOut)
async def get_org(org_id: uuid.UUID, user: CurrentUserDep, session: SessionDep) -> OrgOut:
    return await orgs.get_org(session, user, org_id)


@router.patch("/{org_id}", response_model=OrgOut)
async def update_org(
    org_id: uuid.UUID, body: OrgUpdate, user: CurrentUserDep, session: SessionDep
) -> OrgOut:
    return await orgs.update_org(session, user, org_id, body)


@router.get("/{org_id}/members", response_model=Page[MemberOut])
async def list_members(
    org_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[MemberOut]:
    return await orgs.list_members(session, user, org_id, limit, cursor)


@router.patch("/{org_id}/members/{user_id}", response_model=MemberOut)
async def change_role(
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    body: MemberUpdate,
    user: CurrentUserDep,
    session: SessionDep,
) -> MemberOut:
    return await orgs.change_role(session, user, org_id, user_id, body.role)


@router.delete("/{org_id}/members/{user_id}", status_code=204)
async def remove_member(
    org_id: uuid.UUID, user_id: uuid.UUID, user: CurrentUserDep, session: SessionDep
) -> Response:
    await orgs.remove_member(session, user, org_id, user_id)
    return Response(status_code=204)


@router.post("/{org_id}/invitations", response_model=InvitationOut, status_code=201)
async def invite(
    org_id: uuid.UUID, body: InvitationCreate, user: CurrentUserDep, session: SessionDep
) -> InvitationOut:
    return await invitations.create_invitation(session, user, org_id, body)
