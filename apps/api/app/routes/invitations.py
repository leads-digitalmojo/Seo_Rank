from fastapi import APIRouter

from app.auth import CurrentUserDep, SessionDep
from app.schemas import InvitationAccepted
from app.services import invitations

router = APIRouter(prefix="/invitations", tags=["invitations"])


@router.post("/{token}/accept", response_model=InvitationAccepted)
async def accept(token: str, user: CurrentUserDep, session: SessionDep) -> InvitationAccepted:
    return await invitations.accept_invitation(session, user, token)
