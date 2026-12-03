from fastapi import APIRouter

from app.auth import CurrentUserDep, SessionDep
from app.schemas import MeOut, UserOut
from app.services import orgs
from core.db.models import Profile

router = APIRouter(tags=["me"])


@router.get("/me", response_model=MeOut)
async def me(user: CurrentUserDep, session: SessionDep) -> MeOut:
    profile = await session.get(Profile, user.id)
    return MeOut(
        user=UserOut(
            id=user.id, email=user.email, full_name=profile.full_name if profile else None
        ),
        organizations=await orgs.list_my_orgs(session, user),
    )
