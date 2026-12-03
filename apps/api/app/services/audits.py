"""Site audits from the API: start (with a dry-run estimate), list, read, cancel.

The crawl itself runs in the worker (core.audit.job). Every query filters by the
org the caller belongs to; id-only routes join through org_members.
"""

import asyncio
import base64
import uuid
from typing import Annotated

from fastapi import Depends
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import CAN_RUN_PAID_TOOLS, not_found, require_project
from app.auth import CurrentUser
from app.errors import ApiError
from app.jobs import JobQueue
from app.pagination import encode_cursor, paginate
from app.schemas import (
    AuditCreate,
    AuditEstimate,
    AuditIssueOut,
    AuditIssueSummary,
    AuditLighthouseOut,
    AuditOut,
    AuditPageDetail,
    AuditPageRow,
    Page,
    SignedFileUrl,
)
from core.audit.issues import CATALOG
from core.audit.job import FEATURE
from core.audit.url_policy import BlockedUrl, UrlPolicy
from core.audit.urls import is_internal, normalize_url
from core.db.models import (
    Audit,
    AuditIssue,
    AuditLighthouse,
    AuditPage,
    AuditStatus,
    OrgMember,
    Project,
    Role,
)
from core.providers.dataforseo import pricing
from core.settings import get_settings
from core.storage import SIGNED_URL_SECONDS, Storage, get_storage
from core.usage.metering import Meter, UsageContext

ACTIVE = (AuditStatus.queued, AuditStatus.running)
DNS_TIMEOUT_SECONDS = 5


def get_url_policy() -> UrlPolicy:
    return UrlPolicy(extra_ports=get_settings().crawler_extra_ports)


def get_file_storage() -> Storage | None:
    return get_storage()


UrlPolicyDep = Annotated[UrlPolicy, Depends(get_url_policy)]
StorageDep = Annotated[Storage | None, Depends(get_file_storage)]


def _issue_title(code: str) -> str:
    return CATALOG[code][1] if code in CATALOG else code


async def _check_start_url(raw: str, domain: str, policy: UrlPolicy) -> str:
    url = normalize_url(raw if "://" in raw else f"https://{raw}")
    if url is None:
        raise ApiError(422, "invalid_start_url", "Enter a web address starting with https://.")
    if not is_internal(url, domain, include_subdomains=True):
        raise ApiError(
            422, "start_url_off_site", f"The start URL must be on {domain} (or a subdomain)."
        )
    try:
        await asyncio.wait_for(policy.check(url), DNS_TIMEOUT_SECONDS)
    except BlockedUrl as exc:
        message = f"This URL cannot be crawled: {exc.reason}."
        raise ApiError(422, "start_url_blocked", message) from exc
    except TimeoutError as exc:
        raise ApiError(422, "start_url_blocked", "Could not look up the site's address.") from exc
    return url


async def _active_audit(session: AsyncSession, project: Project) -> uuid.UUID | None:
    result: uuid.UUID | None = await session.scalar(
        select(Audit.id).where(
            Audit.org_id == project.org_id,
            Audit.project_id == project.id,
            Audit.status.in_(ACTIVE),
        )
    )
    return result


async def start_audit(
    session: AsyncSession,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: AuditCreate,
    meter: Meter,
    queue: JobQueue,
    policy: UrlPolicy,
    dry_run: bool,
) -> AuditOut | AuditEstimate:
    project, _ = await require_project(session, project_id, user, roles=CAN_RUN_PAID_TOOLS)
    settings = get_settings()
    start_url = await _check_start_url(body.start_url or project.domain, project.domain, policy)
    max_pages = body.max_pages or settings.crawler_max_pages_default
    if max_pages > settings.crawler_max_pages_hard:
        raise ApiError(
            422, "too_many_pages", f"At most {settings.crawler_max_pages_hard} pages per audit."
        )
    estimate = pricing.estimate("lighthouse") * body.lighthouse_pages
    ctx = UsageContext(
        org_id=project.org_id, feature=FEATURE, user_id=user.id, project_id=project.id
    )
    running = await _active_audit(session, project)

    if dry_run:
        remaining = await meter.remaining(ctx)
        return AuditEstimate(
            start_url=start_url,
            max_pages=max_pages,
            lighthouse_pages=body.lighthouse_pages,
            estimate_usd=estimate,
            remaining_usd=remaining,
            allowed=running is None and estimate <= remaining,
            running=running is not None,
        )

    if running is not None:
        raise ApiError(409, "audit_running", "An audit of this project is already running.")
    if estimate > 0:
        await meter.check(ctx, estimate)  # each Lighthouse call still reserves for itself
    audit = Audit(
        org_id=project.org_id,
        project_id=project.id,
        start_url=start_url,
        max_pages=max_pages,
        lighthouse_pages=body.lighthouse_pages,
        status=AuditStatus.queued,
        created_by=user.id,
    )
    session.add(audit)
    try:
        await session.commit()
    except IntegrityError as exc:  # two starts at the same moment
        await session.rollback()
        raise ApiError(
            409, "audit_running", "An audit of this project is already running."
        ) from exc
    await session.refresh(audit)
    try:
        await queue.enqueue_audit(audit.id)
    except Exception as exc:
        audit.status = AuditStatus.failed
        audit.error = "Could not queue the audit. Try again in a minute."
        await session.commit()
        raise ApiError(503, "queue_unavailable", "The job queue is not available.") from exc
    return AuditOut.model_validate(audit)


async def list_audits(
    session: AsyncSession, user: CurrentUser, project_id: uuid.UUID, limit: int, cursor: str | None
) -> Page[AuditOut]:
    project, _ = await require_project(session, project_id, user)
    stmt = select(Audit).where(Audit.org_id == project.org_id, Audit.project_id == project.id)
    rows = list(
        (await session.scalars(paginate(stmt, Audit.created_at, Audit.id, limit, cursor))).all()
    )
    next_cursor = None
    if len(rows) > limit:
        next_cursor = encode_cursor(rows[limit - 1].created_at, rows[limit - 1].id)
    return Page[AuditOut](
        items=[AuditOut.model_validate(r) for r in rows[:limit]], next_cursor=next_cursor
    )


async def _audit_for(
    session: AsyncSession, user: CurrentUser, audit_id: uuid.UUID, paid_role: bool = False
) -> Audit:
    """The audit, only if the caller is a member of its org (else 404)."""
    row = (
        await session.execute(
            select(Audit, OrgMember.role)
            .join(OrgMember, OrgMember.org_id == Audit.org_id)
            .join(Project, Project.id == Audit.project_id)
            .where(
                Audit.id == audit_id,
                OrgMember.user_id == user.id,
                Project.archived_at.is_(None),
            )
        )
    ).first()
    if row is None:
        raise not_found()
    audit, role = row
    if paid_role and Role(role) not in CAN_RUN_PAID_TOOLS:
        raise ApiError(403, "forbidden", "You do not have permission to do this.")
    result: Audit = audit
    return result


async def get_audit(session: AsyncSession, user: CurrentUser, audit_id: uuid.UUID) -> AuditOut:
    return AuditOut.model_validate(await _audit_for(session, user, audit_id))


async def cancel_audit(session: AsyncSession, user: CurrentUser, audit_id: uuid.UUID) -> AuditOut:
    audit = await _audit_for(session, user, audit_id, paid_role=True)
    result = await session.execute(
        update(Audit)
        .where(Audit.org_id == audit.org_id, Audit.id == audit.id, Audit.status.in_(ACTIVE))
        .values(status=AuditStatus.cancelled, finished_at=func.now())
    )
    if not result.rowcount:  # type: ignore[attr-defined]
        raise ApiError(409, "audit_finished", "This audit has already finished.")
    await session.commit()
    await session.refresh(audit)
    return AuditOut.model_validate(audit)


async def issue_summary(
    session: AsyncSession, user: CurrentUser, audit_id: uuid.UUID
) -> list[AuditIssueSummary]:
    """Issue counts by code, errors first, then the most frequent."""
    audit = await _audit_for(session, user, audit_id)
    rows = (
        await session.execute(
            select(AuditIssue.code, AuditIssue.severity, func.count())
            .where(AuditIssue.org_id == audit.org_id, AuditIssue.audit_id == audit.id)
            .group_by(AuditIssue.code, AuditIssue.severity)
        )
    ).all()
    order = {"error": 0, "warning": 1, "notice": 2}
    items = [
        AuditIssueSummary(
            code=code,
            severity=severity,
            title=_issue_title(code),
            fix=CATALOG[code][2] if code in CATALOG else "",
            count=count,
        )
        for code, severity, count in rows
    ]
    return sorted(items, key=lambda i: (order.get(i.severity, 3), -i.count, i.code))


def _id_cursor(cursor: str | None) -> uuid.UUID | None:
    if not cursor:
        return None
    try:
        return uuid.UUID(cursor)
    except ValueError as exc:
        raise ApiError(422, "validation_error", "Invalid cursor") from exc


async def list_issues(
    session: AsyncSession,
    user: CurrentUser,
    audit_id: uuid.UUID,
    severity: str | None,
    code: str | None,
    limit: int,
    cursor: str | None,
) -> Page[AuditIssueOut]:
    audit = await _audit_for(session, user, audit_id)
    stmt = (
        select(AuditIssue, AuditPage.url)
        .outerjoin(
            AuditPage,
            (AuditPage.id == AuditIssue.page_id) & (AuditPage.org_id == AuditIssue.org_id),
        )
        .where(AuditIssue.org_id == audit.org_id, AuditIssue.audit_id == audit.id)
    )
    if severity:
        stmt = stmt.where(AuditIssue.severity == severity)
    if code:
        stmt = stmt.where(AuditIssue.code == code)
    after = _id_cursor(cursor)
    if after is not None:
        stmt = stmt.where(AuditIssue.id > after)
    rows = (await session.execute(stmt.order_by(AuditIssue.id).limit(limit + 1))).all()
    items = [_issue_out(issue, url) for issue, url in rows[:limit]]
    next_cursor = str(rows[limit - 1][0].id) if len(rows) > limit else None
    return Page[AuditIssueOut](items=items, next_cursor=next_cursor)


def _issue_out(issue: AuditIssue, url: str | None) -> AuditIssueOut:
    return AuditIssueOut(
        id=issue.id,
        code=issue.code,
        severity=issue.severity,
        title=_issue_title(issue.code),
        page_id=issue.page_id,
        page_url=url,
        detail=issue.detail,
    )


def _url_cursor(cursor: str | None) -> str | None:
    if not cursor:
        return None
    try:
        return base64.urlsafe_b64decode(cursor.encode()).decode()
    except (ValueError, UnicodeDecodeError) as exc:
        raise ApiError(422, "validation_error", "Invalid cursor") from exc


async def list_pages(
    session: AsyncSession,
    user: CurrentUser,
    audit_id: uuid.UUID,
    issue_code: str | None,
    limit: int,
    cursor: str | None,
) -> Page[AuditPageRow]:
    """Crawled pages in URL order, each with its number of issues."""
    audit = await _audit_for(session, user, audit_id)
    counts = (
        select(AuditIssue.page_id, func.count().label("n"))
        .where(AuditIssue.org_id == audit.org_id, AuditIssue.audit_id == audit.id)
        .group_by(AuditIssue.page_id)
        .subquery()
    )
    stmt = (
        select(AuditPage, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.page_id == AuditPage.id)
        .where(AuditPage.org_id == audit.org_id, AuditPage.audit_id == audit.id)
    )
    if issue_code:
        stmt = stmt.where(
            AuditPage.id.in_(
                select(AuditIssue.page_id).where(
                    AuditIssue.org_id == audit.org_id,
                    AuditIssue.audit_id == audit.id,
                    AuditIssue.code == issue_code,
                )
            )
        )
    after = _url_cursor(cursor)
    if after is not None:
        stmt = stmt.where(AuditPage.url > after)
    rows = (await session.execute(stmt.order_by(AuditPage.url).limit(limit + 1))).all()
    items = []
    for page, count in rows[:limit]:
        item = AuditPageRow.model_validate(page)
        item.issue_count = count
        items.append(item)
    next_cursor = None
    if len(rows) > limit:
        next_cursor = base64.urlsafe_b64encode(rows[limit - 1][0].url.encode()).decode()
    return Page[AuditPageRow](items=items, next_cursor=next_cursor)


async def _page_for(
    session: AsyncSession, user: CurrentUser, audit_id: uuid.UUID, page_id: uuid.UUID
) -> tuple[Audit, AuditPage]:
    audit = await _audit_for(session, user, audit_id)
    page = await session.scalar(
        select(AuditPage).where(
            AuditPage.org_id == audit.org_id,
            AuditPage.audit_id == audit.id,
            AuditPage.id == page_id,
        )
    )
    if page is None:
        raise not_found()
    return audit, page


async def get_page(
    session: AsyncSession,
    user: CurrentUser,
    audit_id: uuid.UUID,
    page_id: uuid.UUID,
    storage: Storage | None,
) -> AuditPageDetail:
    audit, page = await _page_for(session, user, audit_id, page_id)
    issues = (
        await session.scalars(
            select(AuditIssue)
            .where(
                AuditIssue.org_id == audit.org_id,
                AuditIssue.audit_id == audit.id,
                AuditIssue.page_id == page.id,
            )
            .order_by(AuditIssue.severity, AuditIssue.code)
        )
    ).all()
    lighthouse = await session.scalar(
        select(AuditLighthouse).where(
            AuditLighthouse.org_id == audit.org_id,
            AuditLighthouse.audit_id == audit.id,
            AuditLighthouse.page_id == page.id,
        )
    )
    detail = AuditPageDetail.model_validate(page)
    detail.issue_count = len(issues)
    detail.issues = [_issue_out(i, page.url) for i in issues]
    detail.has_html = storage is not None and page.html_s3_key is not None
    if lighthouse is not None:
        detail.lighthouse = AuditLighthouseOut.model_validate(lighthouse)
        detail.lighthouse.has_report = storage is not None and lighthouse.data_s3_key is not None
    return detail


async def list_lighthouse(
    session: AsyncSession, user: CurrentUser, audit_id: uuid.UUID
) -> list[AuditLighthouseOut]:
    audit = await _audit_for(session, user, audit_id)
    rows = (
        await session.scalars(
            select(AuditLighthouse)
            .where(AuditLighthouse.org_id == audit.org_id, AuditLighthouse.audit_id == audit.id)
            .order_by(AuditLighthouse.created_at)
        )
    ).all()
    return [AuditLighthouseOut.model_validate(r) for r in rows]


async def page_file_url(
    session: AsyncSession,
    user: CurrentUser,
    audit_id: uuid.UUID,
    page_id: uuid.UUID,
    kind: str,
    storage: Storage | None,
) -> SignedFileUrl:
    """A 5-minute download link for the stored HTML or Lighthouse report (docs/09)."""
    audit, page = await _page_for(session, user, audit_id, page_id)
    key: str | None = None
    if kind == "html":
        key, name, content_type = page.html_s3_key, f"page-{page.id}.html", "text/plain"
    else:
        key = await session.scalar(
            select(AuditLighthouse.data_s3_key).where(
                AuditLighthouse.org_id == audit.org_id,
                AuditLighthouse.audit_id == audit.id,
                AuditLighthouse.page_id == page.id,
            )
        )
        name, content_type = f"lighthouse-{page.id}.json", "application/json"
    if storage is None or not key:
        raise ApiError(404, "not_stored", "No stored copy of this file.")
    url = await storage.signed_url(key, name, content_type)
    return SignedFileUrl(url=url, expires_in=SIGNED_URL_SECONDS)
