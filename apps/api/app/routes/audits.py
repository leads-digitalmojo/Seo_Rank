"""Site audit endpoints (docs/05)."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.auth import CurrentUserDep, SessionDep
from app.jobs import JobQueueDep
from app.pagination import DEFAULT_LIMIT, MAX_LIMIT
from app.providers import get_meter
from app.ratelimit import RateLimiterDep, enforce_paid_limit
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
from app.services import audits
from app.services.audits import StorageDep, UrlPolicyDep
from core.usage.metering import Meter

router = APIRouter(tags=["site audit"])

Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
DryRun = Annotated[bool, Query(description="Only check the start URL and return the cost")]
MeterDep = Annotated[Meter, Depends(get_meter)]
SeverityQuery = Annotated[Literal["error", "warning", "notice"] | None, Query()]
CodeQuery = Annotated[str | None, Query(max_length=48)]


@router.post(
    "/projects/{project_id}/audits",
    response_model=AuditOut | AuditEstimate,
    status_code=202,
)
async def start_audit(
    project_id: uuid.UUID,
    body: AuditCreate,
    user: CurrentUserDep,
    session: SessionDep,
    meter: MeterDep,
    queue: JobQueueDep,
    policy: UrlPolicyDep,
    limiter: RateLimiterDep,
    dry_run: DryRun = False,
) -> AuditOut | AuditEstimate:
    """Queue an audit. The worker crawls the site; poll GET /audits/{id} for progress."""
    if not dry_run:
        await enforce_paid_limit(limiter, user)
    return await audits.start_audit(session, user, project_id, body, meter, queue, policy, dry_run)


@router.get("/projects/{project_id}/audits", response_model=Page[AuditOut])
async def list_audits(
    project_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[AuditOut]:
    return await audits.list_audits(session, user, project_id, limit, cursor)


@router.get("/audits/{audit_id}", response_model=AuditOut)
async def get_audit(audit_id: uuid.UUID, user: CurrentUserDep, session: SessionDep) -> AuditOut:
    return await audits.get_audit(session, user, audit_id)


@router.post("/audits/{audit_id}/cancel", response_model=AuditOut)
async def cancel_audit(audit_id: uuid.UUID, user: CurrentUserDep, session: SessionDep) -> AuditOut:
    return await audits.cancel_audit(session, user, audit_id)


@router.get("/audits/{audit_id}/issue-summary", response_model=list[AuditIssueSummary])
async def issue_summary(
    audit_id: uuid.UUID, user: CurrentUserDep, session: SessionDep
) -> list[AuditIssueSummary]:
    """Issue counts by type, errors first."""
    return await audits.issue_summary(session, user, audit_id)


@router.get("/audits/{audit_id}/issues", response_model=Page[AuditIssueOut])
async def list_issues(
    audit_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    severity: SeverityQuery = None,
    code: CodeQuery = None,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[AuditIssueOut]:
    return await audits.list_issues(session, user, audit_id, severity, code, limit, cursor)


@router.get("/audits/{audit_id}/pages", response_model=Page[AuditPageRow])
async def list_pages(
    audit_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    issue_code: CodeQuery = None,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[AuditPageRow]:
    return await audits.list_pages(session, user, audit_id, issue_code, limit, cursor)


@router.get("/audits/{audit_id}/pages/{page_id}", response_model=AuditPageDetail)
async def get_page(
    audit_id: uuid.UUID,
    page_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    storage: StorageDep,
) -> AuditPageDetail:
    """One page with its issues and Lighthouse scores."""
    return await audits.get_page(session, user, audit_id, page_id, storage)


@router.get("/audits/{audit_id}/pages/{page_id}/files/{kind}", response_model=SignedFileUrl)
async def page_file(
    audit_id: uuid.UUID,
    page_id: uuid.UUID,
    kind: Literal["html", "lighthouse"],
    user: CurrentUserDep,
    session: SessionDep,
    storage: StorageDep,
) -> SignedFileUrl:
    """A 5-minute download link for the stored page HTML or Lighthouse report."""
    return await audits.page_file_url(session, user, audit_id, page_id, kind, storage)


@router.get("/audits/{audit_id}/lighthouse", response_model=list[AuditLighthouseOut])
async def list_lighthouse(
    audit_id: uuid.UUID, user: CurrentUserDep, session: SessionDep
) -> list[AuditLighthouseOut]:
    return await audits.list_lighthouse(session, user, audit_id)
