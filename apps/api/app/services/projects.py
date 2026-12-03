"""Projects: one website per project, owned by an organization."""

import re
import uuid
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import CAN_MANAGE_PROJECTS, require_member, require_project
from app.auth import CurrentUser
from app.errors import ApiError
from app.pagination import encode_cursor, paginate
from app.schemas import Page, ProjectCreate, ProjectOut, ProjectUpdate
from core.db.base import utcnow
from core.db.models import Project

_HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def normalize_domain(value: str) -> str:
    """'https://WWW.Example.com/path' -> 'www.example.com'. Rejects IPs and bad hosts."""
    raw = value.strip().lower()
    if "://" not in raw:
        raw = "http://" + raw
    try:
        host = urlsplit(raw).hostname or ""
    except ValueError:
        host = ""
    host = host.rstrip(".")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        host = ""
    if not _HOST_RE.match(host):
        raise ApiError(
            422,
            "validation_error",
            "Enter a domain like example.com",
            {"fields": [{"loc": ["body", "domain"], "msg": "invalid domain"}]},
        )
    return host


async def list_projects(
    session: AsyncSession, user: CurrentUser, org_id: uuid.UUID, limit: int, cursor: str | None
) -> Page[ProjectOut]:
    await require_member(session, org_id, user)
    stmt = select(Project).where(Project.org_id == org_id, Project.archived_at.is_(None))
    rows = list(
        (await session.scalars(paginate(stmt, Project.created_at, Project.id, limit, cursor))).all()
    )
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = encode_cursor(last.created_at, last.id)
    return Page[ProjectOut](
        items=[ProjectOut.model_validate(p) for p in rows[:limit]], next_cursor=next_cursor
    )


async def create_project(
    session: AsyncSession, user: CurrentUser, org_id: uuid.UUID, body: ProjectCreate
) -> ProjectOut:
    await require_member(session, org_id, user, roles=CAN_MANAGE_PROJECTS)
    project = Project(
        id=uuid.uuid4(),
        org_id=org_id,
        name=body.name.strip(),
        domain=normalize_domain(body.domain),
        country_code=body.country_code.upper(),
        language_code=body.language_code.lower(),
        created_by=user.id,
    )
    session.add(project)
    await session.commit()
    await session.refresh(project)
    return ProjectOut.model_validate(project)


async def get_project(
    session: AsyncSession, user: CurrentUser, project_id: uuid.UUID
) -> ProjectOut:
    project, _ = await require_project(session, project_id, user)
    return ProjectOut.model_validate(project)


async def update_project(
    session: AsyncSession, user: CurrentUser, project_id: uuid.UUID, body: ProjectUpdate
) -> ProjectOut:
    project, _ = await require_project(session, project_id, user, roles=CAN_MANAGE_PROJECTS)
    if body.name is not None:
        project.name = body.name.strip()
    if body.domain is not None:
        project.domain = normalize_domain(body.domain)
    if body.country_code is not None:
        project.country_code = body.country_code.upper()
    if body.language_code is not None:
        project.language_code = body.language_code.lower()
    if body.rank_depth is not None:
        project.rank_depth = body.rank_depth
    await session.commit()
    return ProjectOut.model_validate(project)


async def archive_project(session: AsyncSession, user: CurrentUser, project_id: uuid.UUID) -> None:
    project, _ = await require_project(session, project_id, user, roles=CAN_MANAGE_PROJECTS)
    project.archived_at = utcnow()
    await session.commit()
