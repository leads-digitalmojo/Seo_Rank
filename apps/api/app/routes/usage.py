import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Response

from app.auth import CurrentUserDep, SessionDep
from app.pagination import DEFAULT_LIMIT, MAX_LIMIT
from app.schemas import Page, UsageEventOut, UsageSummary
from app.services import usage

router = APIRouter(prefix="/orgs/{org_id}/usage", tags=["usage"])

Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
From = Annotated[date | None, Query(alias="from")]
To = Annotated[date | None, Query(alias="to")]
ProviderName = Annotated[str | None, Query(max_length=16)]
Feature = Annotated[str | None, Query(max_length=40)]


@router.get("", response_model=Page[UsageEventOut])
async def list_usage(
    org_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
    date_from: From = None,
    date_to: To = None,
    provider: ProviderName = None,
    feature: Feature = None,
) -> Page[UsageEventOut]:
    return await usage.list_events(
        session, user, org_id, limit, cursor, date_from, date_to, provider, feature
    )


@router.get("/summary", response_model=UsageSummary)
async def usage_summary(
    org_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None,
) -> UsageSummary:
    return await usage.summary(session, user, org_id, usage.parse_month(month))


@router.get("/export.csv")
async def export_usage(
    org_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    date_from: From = None,
    date_to: To = None,
    provider: ProviderName = None,
    feature: Feature = None,
) -> Response:
    body = await usage.export_csv(session, user, org_id, date_from, date_to, provider, feature)
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="usage.csv"'},
    )
