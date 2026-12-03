import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response

from app.auth import CurrentUserDep, SessionDep
from app.pagination import DEFAULT_LIMIT, MAX_LIMIT
from app.schemas import Page, ProjectCreate, ProjectOut, ProjectUpdate
from app.services import projects

router = APIRouter(tags=["projects"])

Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]


@router.get("/orgs/{org_id}/projects", response_model=Page[ProjectOut])
async def list_projects(
    org_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[ProjectOut]:
    return await projects.list_projects(session, user, org_id, limit, cursor)


@router.post("/orgs/{org_id}/projects", response_model=ProjectOut, status_code=201)
async def create_project(
    org_id: uuid.UUID, body: ProjectCreate, user: CurrentUserDep, session: SessionDep
) -> ProjectOut:
    return await projects.create_project(session, user, org_id, body)


@router.get("/projects/{project_id}", response_model=ProjectOut)
async def get_project(
    project_id: uuid.UUID, user: CurrentUserDep, session: SessionDep
) -> ProjectOut:
    return await projects.get_project(session, user, project_id)


@router.patch("/projects/{project_id}", response_model=ProjectOut)
async def update_project(
    project_id: uuid.UUID, body: ProjectUpdate, user: CurrentUserDep, session: SessionDep
) -> ProjectOut:
    return await projects.update_project(session, user, project_id, body)


@router.delete("/projects/{project_id}", status_code=204)
async def archive_project(
    project_id: uuid.UUID, user: CurrentUserDep, session: SessionDep
) -> Response:
    await projects.archive_project(session, user, project_id)
    return Response(status_code=204)
