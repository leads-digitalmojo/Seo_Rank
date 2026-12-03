"""Keyword research and domain overview (docs/05, M3). Both are paid, instant calls.

Rules:
- Only owners, admins and members may run them (docs/09); every member may read results.
- The same request within 24 hours returns the stored result for free (`cached: true`)
  instead of paying DataForSEO again. Results are reused only inside the same project.
- `?dry_run=true` returns what a run would cost and whether it fits the budget,
  without reserving or calling anything.
"""

import logging
import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import CAN_RUN_PAID_TOOLS, not_found, require_project
from app.auth import CurrentUser
from app.errors import ApiError
from app.pagination import encode_cursor, paginate
from app.providers import DataForSeoFactory
from app.schemas import (
    DomainOverviewOut,
    DomainOverviewRequest,
    DomainOverviewSummary,
    Page,
    PaidEstimate,
    ResearchRequest,
    ResearchResultOut,
    ResearchRunOut,
    ResearchRunSummary,
)
from app.services.projects import normalize_domain
from core.db.base import utcnow
from core.db.models import (
    DomainOverviewRecord,
    KeywordResearchResult,
    KeywordResearchRun,
    OrgMember,
    Project,
)
from core.providers.dataforseo import pricing
from core.providers.dataforseo.locations import labs_language
from core.providers.errors import BudgetExceeded, ProviderError
from core.usage.metering import Meter, UsageContext

logger = logging.getLogger(__name__)

CACHE_HOURS = 24
RESEARCH_FEATURE = "keyword_research"
DOMAIN_FEATURE = "domain_overview"


def seed_key(seed: str) -> str:
    """'  SEO   Tools ' -> 'seo tools': the form two searches must share to be the same."""
    return " ".join(seed.split()).lower()


def market(project: Project, country: str | None, language: str | None) -> tuple[str, str]:
    """Country and language for a run (the project's unless overridden), checked
    against what DataForSEO Labs covers."""
    country = (country or project.country_code).upper()
    try:
        language = labs_language(country, language or project.language_code)
    except ValueError as exc:
        raise ApiError(
            422,
            "validation_error",
            str(exc),
            {"fields": [{"loc": ["body", "language_code"], "msg": str(exc)}]},
        ) from exc
    return country, language


def _context(project: Project, user: CurrentUser, feature: str) -> UsageContext:
    return UsageContext(
        org_id=project.org_id, feature=feature, user_id=user.id, project_id=project.id
    )


async def _estimate(
    meter: Meter, ctx: UsageContext, estimate: Decimal, cached_id: uuid.UUID | None
) -> PaidEstimate:
    remaining = await meter.remaining(ctx)
    cost = Decimal(0) if cached_id else estimate
    return PaidEstimate(
        estimate_usd=cost,
        cached=cached_id is not None,
        cached_id=cached_id,
        remaining_usd=remaining,
        allowed=cost <= remaining,
    )


# ---------------------------------------------------------------- keyword research


def research_estimate(limit: int, exact_volume: bool) -> Decimal:
    cost = pricing.estimate("keyword_ideas", limit=limit)
    if exact_volume:
        # One Google Ads request covers up to 1,000 keywords (the most a run returns).
        cost += pricing.estimate("keyword_metrics", keywords=[""] * limit)
    return cost


async def _cached_run(
    session: AsyncSession,
    project: Project,
    key: str,
    country: str,
    language: str,
    limit: int,
    exact_volume: bool,
) -> KeywordResearchRun | None:
    """A run from the last 24 hours that covers this request (as many rows or more,
    and exact volume if it is asked for)."""
    stmt = (
        select(KeywordResearchRun)
        .where(
            KeywordResearchRun.org_id == project.org_id,
            KeywordResearchRun.project_id == project.id,
            KeywordResearchRun.seed_key == key,
            KeywordResearchRun.country_code == country,
            KeywordResearchRun.language_code == language,
            KeywordResearchRun.status == "done",
            KeywordResearchRun.result_limit >= limit,
            KeywordResearchRun.created_at >= utcnow() - timedelta(hours=CACHE_HOURS),
        )
        .order_by(KeywordResearchRun.created_at.desc())
        .limit(1)
    )
    if exact_volume:
        stmt = stmt.where(KeywordResearchRun.exact_volume.is_(True))
    run: KeywordResearchRun | None = await session.scalar(stmt)
    return run


async def _run_out(
    session: AsyncSession, run: KeywordResearchRun, cached: bool = False, note: str | None = None
) -> ResearchRunOut:
    rows = (
        await session.scalars(
            select(KeywordResearchResult)
            .where(
                KeywordResearchResult.org_id == run.org_id,
                KeywordResearchResult.run_id == run.id,
            )
            .order_by(KeywordResearchResult.rank)
        )
    ).all()
    out = ResearchRunOut.model_validate(run)
    out.cached = cached
    out.note = note
    out.results = [ResearchResultOut.model_validate(r) for r in rows]
    return out


async def research(
    session: AsyncSession,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: ResearchRequest,
    factory: DataForSeoFactory,
    meter: Meter,
    dry_run: bool,
) -> ResearchRunOut | PaidEstimate:
    project, _ = await require_project(session, project_id, user, roles=CAN_RUN_PAID_TOOLS)
    country, language = market(project, body.country_code, body.language_code)
    key = seed_key(body.seed)
    if not key:
        raise ApiError(422, "validation_error", "Enter a seed keyword")
    ctx = _context(project, user, RESEARCH_FEATURE)
    cached = await _cached_run(
        session, project, key, country, language, body.limit, body.exact_volume
    )
    if dry_run:
        estimate = research_estimate(body.limit, body.exact_volume)
        return await _estimate(meter, ctx, estimate, cached.id if cached else None)
    if cached:
        return await _run_out(session, cached, cached=True)

    provider = factory(ctx)
    if body.exact_volume:
        # Two paid calls: refuse up front if both together do not fit.
        await meter.check(ctx, research_estimate(body.limit, True))
    ideas = await provider.keyword_ideas(key, country, language, body.limit)
    cost = ideas.cost_usd

    ads_volume: dict[str, int | None] = {}
    exact = False
    note = None
    if body.exact_volume and ideas.items:
        try:
            metrics = await provider.keyword_metrics(
                [i.keyword for i in ideas.items], country, language
            )
        except BudgetExceeded:
            note = "Exact volume was skipped: the monthly budget ran out."
        except ProviderError as exc:
            logger.warning("exact volume failed for run in project %s: %s", project.id, exc)
            note = "Exact volume could not be fetched. Keyword ideas are shown without it."
        else:
            ads_volume = {m.keyword: m.search_volume for m in metrics.items}
            cost += metrics.cost_usd
            exact = True

    run = KeywordResearchRun(
        id=uuid.uuid4(),
        org_id=project.org_id,
        project_id=project.id,
        seed=" ".join(body.seed.split()),
        seed_key=key,
        country_code=country,
        language_code=language,
        result_limit=body.limit,
        exact_volume=exact,
        status="done",
        total_count=ideas.total_count,
        result_count=len(ideas.items),
        cost_usd=cost,
        created_by=user.id,
    )
    session.add(run)
    await session.flush()  # the run row must exist before its results reference it
    for rank, idea in enumerate(ideas.items, start=1):
        session.add(
            KeywordResearchResult(
                id=uuid.uuid4(),
                org_id=project.org_id,
                run_id=run.id,
                rank=rank,
                keyword=idea.keyword,
                search_volume=idea.search_volume,
                cpc=idea.cpc,
                competition=idea.competition,
                competition_level=idea.competition_level,
                difficulty=idea.difficulty,
                intent=idea.intent,
                trend=[m.model_dump() for m in idea.monthly_searches],
                ads_search_volume=ads_volume.get(idea.keyword.lower()),
            )
        )
    await session.commit()
    await session.refresh(run)
    return await _run_out(session, run, note=note)


async def list_runs(
    session: AsyncSession, user: CurrentUser, project_id: uuid.UUID, limit: int, cursor: str | None
) -> Page[ResearchRunSummary]:
    project, _ = await require_project(session, project_id, user)
    stmt = select(KeywordResearchRun).where(
        KeywordResearchRun.org_id == project.org_id,
        KeywordResearchRun.project_id == project.id,
    )
    rows = list(
        (
            await session.scalars(
                paginate(stmt, KeywordResearchRun.created_at, KeywordResearchRun.id, limit, cursor)
            )
        ).all()
    )
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = encode_cursor(last.created_at, last.id)
    return Page[ResearchRunSummary](
        items=[ResearchRunSummary.model_validate(r) for r in rows[:limit]],
        next_cursor=next_cursor,
    )


async def get_run(session: AsyncSession, user: CurrentUser, run_id: uuid.UUID) -> ResearchRunOut:
    # The id alone says nothing about the org: join through the caller's memberships.
    run: KeywordResearchRun | None = await session.scalar(
        select(KeywordResearchRun)
        .join(OrgMember, OrgMember.org_id == KeywordResearchRun.org_id)
        .join(Project, Project.id == KeywordResearchRun.project_id)
        .where(
            KeywordResearchRun.id == run_id,
            OrgMember.user_id == user.id,
            Project.archived_at.is_(None),
        )
    )
    if run is None:
        raise not_found()
    return await _run_out(session, run)


# ---------------------------------------------------------------- domain overview


async def _cached_overview(
    session: AsyncSession,
    project: Project,
    domain: str,
    country: str,
    language: str,
    top_limit: int,
) -> DomainOverviewRecord | None:
    rows = (
        await session.scalars(
            select(DomainOverviewRecord)
            .where(
                DomainOverviewRecord.org_id == project.org_id,
                DomainOverviewRecord.project_id == project.id,
                DomainOverviewRecord.domain == domain,
                DomainOverviewRecord.country_code == country,
                DomainOverviewRecord.language_code == language,
                DomainOverviewRecord.fetched_at >= utcnow() - timedelta(hours=CACHE_HOURS),
            )
            .order_by(DomainOverviewRecord.fetched_at.desc())
            .limit(5)
        )
    ).all()
    for row in rows:
        data = row.data
        # Not a partial result (note set), and asked for at least as many keywords.
        stored_limit = data.get("top_limit")
        if data.get("note") is None and isinstance(stored_limit, int) and stored_limit >= top_limit:
            return row
    return None


def _overview_out(row: DomainOverviewRecord, cached: bool = False) -> DomainOverviewOut:
    out = DomainOverviewOut.model_validate(row)
    out.cached = cached
    return out


async def domain_overview(
    session: AsyncSession,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: DomainOverviewRequest,
    factory: DataForSeoFactory,
    meter: Meter,
    dry_run: bool,
) -> DomainOverviewOut | PaidEstimate:
    project, _ = await require_project(session, project_id, user, roles=CAN_RUN_PAID_TOOLS)
    country, language = market(project, body.country_code, body.language_code)
    domain = normalize_domain(body.domain or project.domain)
    if domain.startswith("www."):
        domain = domain[4:]  # Labs counts the whole domain, www or not
    ctx = _context(project, user, DOMAIN_FEATURE)
    cached = await _cached_overview(session, project, domain, country, language, body.top_limit)
    if dry_run:
        estimate = pricing.estimate("domain_overview", limit=body.top_limit)
        return await _estimate(meter, ctx, estimate, cached.id if cached else None)
    if cached:
        return _overview_out(cached, cached=True)

    overview = await factory(ctx).domain_overview(domain, country, language, body.top_limit)
    data = overview.model_dump(mode="json", exclude={"cost_usd"})
    data["top_limit"] = body.top_limit
    row = DomainOverviewRecord(
        id=uuid.uuid4(),
        org_id=project.org_id,
        project_id=project.id,
        domain=domain,
        country_code=country,
        language_code=language,
        data=data,
        cost_usd=overview.cost_usd,
        created_by=user.id,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _overview_out(row)


async def list_overviews(
    session: AsyncSession, user: CurrentUser, project_id: uuid.UUID, limit: int, cursor: str | None
) -> Page[DomainOverviewSummary]:
    project, _ = await require_project(session, project_id, user)
    stmt = select(DomainOverviewRecord).where(
        DomainOverviewRecord.org_id == project.org_id,
        DomainOverviewRecord.project_id == project.id,
    )
    rows = list(
        (
            await session.scalars(
                paginate(
                    stmt, DomainOverviewRecord.fetched_at, DomainOverviewRecord.id, limit, cursor
                )
            )
        ).all()
    )
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = encode_cursor(last.fetched_at, last.id)
    return Page[DomainOverviewSummary](
        items=[DomainOverviewSummary.model_validate(r) for r in rows[:limit]],
        next_cursor=next_cursor,
    )


async def get_overview(
    session: AsyncSession, user: CurrentUser, overview_id: uuid.UUID
) -> DomainOverviewOut:
    row: DomainOverviewRecord | None = await session.scalar(
        select(DomainOverviewRecord)
        .join(OrgMember, OrgMember.org_id == DomainOverviewRecord.org_id)
        .join(Project, Project.id == DomainOverviewRecord.project_id)
        .where(
            DomainOverviewRecord.id == overview_id,
            OrgMember.user_id == user.id,
            Project.archived_at.is_(None),
        )
    )
    if row is None:
        raise not_found()
    return _overview_out(row)
