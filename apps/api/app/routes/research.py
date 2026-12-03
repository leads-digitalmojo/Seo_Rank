"""Keyword research, domain overview, tracked keywords and the market list (docs/05)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.auth import CurrentUserDep, SessionDep
from app.pagination import DEFAULT_LIMIT, MAX_LIMIT
from app.providers import DataForSeoFactoryDep, get_meter
from app.ratelimit import RateLimiterDep, enforce_paid_limit
from app.schemas import (
    DomainOverviewOut,
    DomainOverviewRequest,
    DomainOverviewSummary,
    LocationOut,
    Page,
    PaidEstimate,
    RankCheckEstimate,
    RankCheckOut,
    RankHistoryPoint,
    ResearchRequest,
    ResearchRunOut,
    ResearchRunSummary,
    TrackedKeywordRow,
    TrackKeywordsRequest,
    TrackKeywordsResult,
)
from app.services import rank, research, tracked_keywords
from core.providers.dataforseo.locations import LABS_LOCATIONS
from core.usage.metering import Meter

router = APIRouter(tags=["keywords"])

Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
DryRun = Annotated[bool, Query(description="Only return the cost estimate")]
MeterDep = Annotated[Meter, Depends(get_meter)]


@router.get("/locations", response_model=list[LocationOut])
async def list_locations(_: CurrentUserDep) -> list[LocationOut]:
    """Countries and languages keyword research and domain overview support."""
    return [
        LocationOut(country_code=code, name=loc.name, languages=list(loc.languages))
        for code, loc in sorted(LABS_LOCATIONS.items(), key=lambda item: item[1].name)
    ]


@router.post(
    "/projects/{project_id}/keywords/research",
    response_model=ResearchRunOut | PaidEstimate,
)
async def run_research(
    project_id: uuid.UUID,
    body: ResearchRequest,
    user: CurrentUserDep,
    session: SessionDep,
    factory: DataForSeoFactoryDep,
    meter: MeterDep,
    limiter: RateLimiterDep,
    dry_run: DryRun = False,
) -> ResearchRunOut | PaidEstimate:
    if not dry_run:
        await enforce_paid_limit(limiter, user)
    return await research.research(session, user, project_id, body, factory, meter, dry_run)


@router.get("/projects/{project_id}/keywords/research", response_model=Page[ResearchRunSummary])
async def list_research(
    project_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[ResearchRunSummary]:
    return await research.list_runs(session, user, project_id, limit, cursor)


@router.get("/keyword-research/{run_id}", response_model=ResearchRunOut)
async def get_research(
    run_id: uuid.UUID, user: CurrentUserDep, session: SessionDep
) -> ResearchRunOut:
    return await research.get_run(session, user, run_id)


@router.post(
    "/projects/{project_id}/domain-overview",
    response_model=DomainOverviewOut | PaidEstimate,
)
async def run_domain_overview(
    project_id: uuid.UUID,
    body: DomainOverviewRequest,
    user: CurrentUserDep,
    session: SessionDep,
    factory: DataForSeoFactoryDep,
    meter: MeterDep,
    limiter: RateLimiterDep,
    dry_run: DryRun = False,
) -> DomainOverviewOut | PaidEstimate:
    if not dry_run:
        await enforce_paid_limit(limiter, user)
    return await research.domain_overview(session, user, project_id, body, factory, meter, dry_run)


@router.get("/projects/{project_id}/domain-overviews", response_model=Page[DomainOverviewSummary])
async def list_domain_overviews(
    project_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[DomainOverviewSummary]:
    return await research.list_overviews(session, user, project_id, limit, cursor)


@router.get("/domain-overviews/{overview_id}", response_model=DomainOverviewOut)
async def get_domain_overview(
    overview_id: uuid.UUID, user: CurrentUserDep, session: SessionDep
) -> DomainOverviewOut:
    return await research.get_overview(session, user, overview_id)


@router.get("/projects/{project_id}/tracked-keywords", response_model=Page[TrackedKeywordRow])
async def list_tracked_keywords(
    project_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[TrackedKeywordRow]:
    return await tracked_keywords.list_tracked(session, user, project_id, limit, cursor)


@router.post(
    "/projects/{project_id}/tracked-keywords",
    response_model=TrackKeywordsResult,
    status_code=201,
)
async def track_keywords(
    project_id: uuid.UUID, body: TrackKeywordsRequest, user: CurrentUserDep, session: SessionDep
) -> TrackKeywordsResult:
    return await tracked_keywords.track(session, user, project_id, body)


@router.delete("/tracked-keywords/{tracked_id}", status_code=204)
async def stop_tracking(
    tracked_id: uuid.UUID, user: CurrentUserDep, session: SessionDep
) -> Response:
    await tracked_keywords.stop_tracking(session, user, tracked_id)
    return Response(status_code=204)


@router.get("/tracked-keywords/{tracked_id}/history", response_model=list[RankHistoryPoint])
async def keyword_history(
    tracked_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    days: Annotated[int, Query(ge=1, le=730)] = 90,
) -> list[RankHistoryPoint]:
    return await tracked_keywords.history(session, user, tracked_id, days)


@router.post(
    "/projects/{project_id}/rank-checks",
    response_model=RankCheckOut | RankCheckEstimate,
    status_code=202,
)
async def check_ranks_now(
    project_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    factory: DataForSeoFactoryDep,
    meter: MeterDep,
    limiter: RateLimiterDep,
    dry_run: DryRun = False,
) -> RankCheckOut | RankCheckEstimate:
    """Queue a check of every tracked keyword now. Results arrive within about 2 hours."""
    if not dry_run:
        await enforce_paid_limit(limiter, user)
    return await rank.check_now(session, user, project_id, factory, meter, dry_run)


@router.get("/projects/{project_id}/rank-checks", response_model=Page[RankCheckOut])
async def list_rank_checks(
    project_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[RankCheckOut]:
    return await rank.list_checks(session, user, project_id, limit, cursor)
