"""Request and response models (docs/05)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from core.db.models import Role

RoleName = Literal["owner", "admin", "member", "viewer"]


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str | None


class OrgSummary(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    role: RoleName


class MeOut(BaseModel):
    user: UserOut
    organizations: list[OrgSummary]


class OrgCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class OrgUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    monthly_budget_usd: Decimal | None = Field(default=None, ge=0, le=100_000, decimal_places=2)


class OrgOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    monthly_budget_usd: Decimal
    # This calendar month (UTC), from the usage ledger (docs/08).
    spent_this_month_usd: Decimal = Decimal("0")
    reserved_this_month_usd: Decimal = Decimal("0")
    budget_warning: bool = False  # 80% or more of the budget is used or held
    role: RoleName
    created_at: datetime


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str | None
    role: RoleName
    joined_at: datetime


class MemberUpdate(BaseModel):
    role: Role


class InvitationCreate(BaseModel):
    email: EmailStr
    role: Role = Role.member


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: RoleName
    expires_at: datetime
    email_sent: bool
    # Link to share manually when email is not configured or did not arrive.
    accept_url: str


class InvitationAccepted(BaseModel):
    org_id: uuid.UUID
    role: RoleName


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    domain: str = Field(min_length=1, max_length=300)
    country_code: str = Field(pattern=r"^[A-Za-z]{2}$")
    language_code: str = Field(pattern=r"^[A-Za-z]{2,3}(-[A-Za-z]{2})?$")


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    domain: str | None = Field(default=None, min_length=1, max_length=300)
    country_code: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")
    language_code: str | None = Field(default=None, pattern=r"^[A-Za-z]{2,3}(-[A-Za-z]{2})?$")
    # How deep daily rank checks look (10 = page 1 ... 100 = top 100), in steps of 10.
    rank_depth: int | None = Field(default=None, ge=10, le=100, multiple_of=10)


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    domain: str
    country_code: str
    language_code: str
    rank_depth: int
    created_at: datetime
    archived_at: datetime | None


# ---------------------------------------------------------------- usage (docs/08)


class UsageEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    settled_at: datetime | None
    user_id: uuid.UUID | None
    user_email: str | None = None
    project_id: uuid.UUID | None
    provider: str
    endpoint: str
    feature: str
    status: str
    estimated_usd: Decimal
    actual_usd: Decimal | None
    error: str | None


class UsageBucket(BaseModel):
    key: str  # feature name, provider, project id ("" = no project) or ISO date
    usd: Decimal
    calls: int


class UsageSummary(BaseModel):
    month: date  # first day of the month
    budget_usd: Decimal
    spent_usd: Decimal
    reserved_usd: Decimal
    budget_warning: bool
    by_feature: list[UsageBucket]
    by_provider: list[UsageBucket]
    by_project: list[UsageBucket]
    by_day: list[UsageBucket]


# ---------------------------------------------------------------- keyword research (M3)

CountryCode = Field(default=None, pattern=r"^[A-Za-z]{2}$")
LanguageCode = Field(default=None, pattern=r"^[A-Za-z]{2,3}(-[A-Za-z]{2})?$")


class LocationOut(BaseModel):
    country_code: str
    name: str
    languages: list[str]


class PaidEstimate(BaseModel):
    """Answer to ?dry_run=true: what the call would cost, and whether it fits."""

    estimate_usd: Decimal  # 0 when a cached result would be returned
    cached: bool
    cached_id: uuid.UUID | None = None
    remaining_usd: Decimal  # what the org can still spend this month
    allowed: bool  # estimate fits the remaining budget


class ResearchRequest(BaseModel):
    seed: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=100, ge=1, le=1000)
    country_code: str | None = CountryCode  # default: the project's
    language_code: str | None = LanguageCode
    # Also fetch Google Ads volume for the results (one more, flat-priced request).
    exact_volume: bool = False


class ResearchResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    keyword: str
    search_volume: int | None
    ads_search_volume: int | None
    cpc: float | None
    competition: float | None
    competition_level: str | None
    difficulty: int | None
    intent: str | None
    trend: list[dict[str, object]]


class ResearchRunSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    seed: str
    country_code: str
    language_code: str
    result_limit: int
    exact_volume: bool
    status: str
    total_count: int | None
    result_count: int
    cost_usd: Decimal
    created_at: datetime


class ResearchRunOut(ResearchRunSummary):
    cached: bool = False  # True when this run was reused instead of paying again
    note: str | None = None  # e.g. exact volume skipped because the budget ran out
    results: list[ResearchResultOut] = []


class DomainOverviewRequest(BaseModel):
    domain: str | None = Field(default=None, max_length=253)  # default: the project's
    country_code: str | None = CountryCode
    language_code: str | None = LanguageCode
    top_limit: int = Field(default=100, ge=0, le=1000)


class DomainOverviewSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    domain: str
    country_code: str
    language_code: str
    cost_usd: Decimal
    fetched_at: datetime


class DomainOverviewOut(DomainOverviewSummary):
    data: dict[str, object]
    cached: bool = False


class TrackKeywordsRequest(BaseModel):
    keywords: list[str] = Field(min_length=1, max_length=100)
    country_code: str | None = CountryCode
    language_code: str | None = LanguageCode
    device: Literal["desktop", "mobile"] = "desktop"


class TrackedKeywordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    keyword: str
    country_code: str
    language_code: str
    device: str
    created_at: datetime


class TrackedKeywordRow(TrackedKeywordOut):
    """A tracked keyword with its latest rank (docs/05 "list with latest position and change")."""

    position: int | None = None  # None: not in the top `depth`, or never checked
    previous_position: int | None = None
    checked_at: datetime | None = None  # None: never checked
    url: str | None = None
    depth: int | None = None
    pending: bool = False  # a check of this keyword is waiting for results


class RankHistoryPoint(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    checked_at: datetime
    position: int | None
    url: str | None
    depth: int


class RankCheckEstimate(BaseModel):
    keyword_count: int
    depth: int
    estimate_usd: Decimal
    remaining_usd: Decimal
    allowed: bool
    running: bool  # a check is already in progress


class RankCheckOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    status: str
    trigger: str
    depth: int
    keyword_count: int
    cost_usd: Decimal
    error: str | None
    submitted_at: datetime
    completed_at: datetime | None


class TrackKeywordsResult(BaseModel):
    added: int  # newly tracked (or re-activated)
    already_tracked: int
    items: list[TrackedKeywordOut]


# ---------- Site audit (M5) ----------


class AuditCreate(BaseModel):
    """Start URL defaults to https://<project domain>/; it must be on the project's site."""

    start_url: str | None = Field(default=None, max_length=2000)
    max_pages: int | None = Field(default=None, ge=1, le=5000)
    lighthouse_pages: int = Field(default=0, ge=0, le=10)


class AuditEstimate(BaseModel):
    start_url: str
    max_pages: int
    lighthouse_pages: int
    estimate_usd: Decimal  # Lighthouse only; crawling itself costs nothing per call
    remaining_usd: Decimal
    allowed: bool
    running: bool  # another audit of this project is queued or running


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    start_url: str
    max_pages: int
    lighthouse_pages: int
    status: str
    progress: int
    pages_crawled: int
    hit_page_limit: bool
    score: Decimal | None
    errors: int
    warnings: int
    notices: int
    cost_usd: Decimal
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class AuditIssueSummary(BaseModel):
    code: str
    severity: str
    title: str
    fix: str
    count: int


class AuditIssueOut(BaseModel):
    id: uuid.UUID
    code: str
    severity: str
    title: str
    page_id: uuid.UUID | None
    page_url: str | None
    detail: dict[str, object]


class AuditPageRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    url: str
    status_code: int | None
    title: str | None
    word_count: int
    response_ms: int
    depth: int
    is_html: bool
    blocked_by_robots: bool
    issue_count: int = 0


class AuditLighthouseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page_id: uuid.UUID
    url: str
    performance: int | None
    seo: int | None
    accessibility: int | None
    best_practices: int | None
    cost_usd: Decimal
    error: str | None
    has_report: bool = False


class AuditPageDetail(AuditPageRow):
    final_url: str | None
    fetch_error: str | None
    redirects: list[str]
    content_type: str | None
    meta_description: str | None
    h1_count: int
    canonical: str | None
    noindex: bool
    size_bytes: int
    images_missing_alt: int
    mixed_content: int
    javascript_shell: bool
    in_sitemap: bool
    links_out: int
    inbound_links: int
    has_html: bool = False
    issues: list[AuditIssueOut] = []
    lighthouse: AuditLighthouseOut | None = None


class SignedFileUrl(BaseModel):
    url: str
    expires_in: int
