"""Tables from docs/04. Every customer-data table carries org_id."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base, created_at_col, uuid_pk


class Role(StrEnum):
    owner = "owner"
    admin = "admin"
    member = "member"
    viewer = "viewer"


ROLE_VALUES = ", ".join(f"'{r.value}'" for r in Role)


class Profile(Base):
    """One row per Supabase auth user. id == auth.users.id (FK added in the migration)."""

    __tablename__ = "profiles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    full_name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    monthly_budget_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default="100"
    )
    created_at: Mapped[datetime] = created_at_col()


class OrgMember(Base):
    __tablename__ = "org_members"
    __table_args__ = (
        UniqueConstraint("org_id", "user_id"),
        CheckConstraint(f"role IN ({ROLE_VALUES})", name="role_valid"),
        Index("ix_org_members_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = created_at_col()


class OrgInvitation(Base):
    __tablename__ = "org_invitations"
    __table_args__ = (
        CheckConstraint(f"role IN ({ROLE_VALUES})", name="role_valid"),
        Index("ix_org_invitations_org_id_email", "org_id", "email"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(Text, nullable=False)  # stored lower-case
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("profiles.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        Index("ix_projects_org_id_created_at", "org_id", "created_at"),
        CheckConstraint(
            "rank_depth BETWEEN 10 AND 100 AND rank_depth % 10 = 0", name="rank_depth_valid"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    domain: Mapped[str] = mapped_column(String(253), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    language_code: Mapped[str] = mapped_column(String(8), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("profiles.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = created_at_col()
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # How deep daily rank checks look: 10 = page 1 only, 30 = top 30 (default), up to 100.
    rank_depth: Mapped[int] = mapped_column(Integer, nullable=False, server_default="30")


# ---------------------------------------------------------------------------
# Usage and cost (docs/08). Money that comes from per-call provider prices uses
# Numeric(18, 8): a $0.00012 Labs row would round to zero at two decimals.
# ---------------------------------------------------------------------------

USD = Numeric(18, 8)


class UsageStatus(StrEnum):
    reserved = "reserved"  # estimate held, call in progress
    settled = "settled"  # call finished, actual_usd is the real cost
    failed = "failed"  # call failed and the provider did not charge
    failed_billable = "failed_billable"  # call failed and may have been charged
    refunded = "refunded"  # provider refunded a settled charge


class Provider(StrEnum):
    dataforseo = "dataforseo"
    anthropic = "anthropic"
    google = "google"


def _values(enum: type[StrEnum]) -> str:
    return ", ".join(f"'{e.value}'" for e in enum)


class UsageEvent(Base):
    """One row per paid provider call (or batch), written before the call is made."""

    __tablename__ = "usage_events"
    __table_args__ = (
        CheckConstraint(f"status IN ({_values(UsageStatus)})", name="status_valid"),
        CheckConstraint(f"provider IN ({_values(Provider)})", name="provider_valid"),
        Index("ix_usage_events_org_id_created_at", "org_id", "created_at"),
        Index("ix_usage_events_status_created_at", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("profiles.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    feature: Mapped[str] = mapped_column(String(40), nullable=False)
    # Small, trimmed facts about the call (attempts, task ids, row counts, tokens).
    # Never the raw vendor payload.
    units: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, server_default="{}")
    estimated_usd: Mapped[Decimal] = mapped_column(USD, nullable=False)
    actual_usd: Mapped[Decimal | None] = mapped_column(USD)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    request_id: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OrgBudgetMonth(Base):
    """Running totals for one org and one calendar month (UTC)."""

    __tablename__ = "org_budget_months"

    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    month: Mapped[date] = mapped_column(Date, primary_key=True)  # first day of the month
    budget_usd: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    spent_usd: Mapped[Decimal] = mapped_column(USD, nullable=False, server_default="0")
    reserved_usd: Mapped[Decimal] = mapped_column(USD, nullable=False, server_default="0")
    # Alerts are sent once: the 80% warning once a month, the daily alert once a day.
    warned_80_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    daily_alert_on: Mapped[date | None] = mapped_column(Date)


class ProviderBalanceSnapshot(Base):
    """Our account balance at a provider, recorded by the reconciliation script.

    Not customer data (no org_id): it describes our own DataForSEO account.
    Lifetime spend = total_deposited_usd - balance_usd, so top-ups between two
    snapshots do not distort the comparison.
    """

    __tablename__ = "provider_balance_snapshots"
    __table_args__ = (CheckConstraint(f"provider IN ({_values(Provider)})", name="provider_valid"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    balance_usd: Mapped[Decimal] = mapped_column(USD, nullable=False)
    total_deposited_usd: Mapped[Decimal] = mapped_column(USD, nullable=False)
    taken_at: Mapped[datetime] = created_at_col()


# ---------------------------------------------------------------------------
# Keyword research, domain overview and tracked keywords (docs/04, M3).
# Every row made by a paid call keeps its cost_usd so spend can be traced.
# ---------------------------------------------------------------------------


class KeywordResearchRun(Base):
    """One keyword research for a seed. Reused for 24 hours (see services/research)."""

    __tablename__ = "keyword_research_runs"
    __table_args__ = (
        Index("ix_keyword_research_runs_org_project_created", "org_id", "project_id", "created_at"),
        Index(
            "ix_keyword_research_runs_cache",
            "org_id",
            "project_id",
            "seed_key",
            "country_code",
            "language_code",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    seed: Mapped[str] = mapped_column(String(200), nullable=False)  # as the user typed it
    seed_key: Mapped[str] = mapped_column(String(200), nullable=False)  # trimmed, lowercased
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    language_code: Mapped[str] = mapped_column(String(8), nullable=False)
    result_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    exact_volume: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    total_count: Mapped[int | None] = mapped_column(Integer)  # ideas DataForSEO has in total
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(USD, nullable=False, server_default="0")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("profiles.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = created_at_col()


class KeywordResearchResult(Base):
    __tablename__ = "keyword_research_results"
    __table_args__ = (
        Index("ix_keyword_research_results_org_run_rank", "org_id", "run_id", "rank"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("keyword_research_runs.id", ondelete="CASCADE"), nullable=False
    )
    rank: Mapped[int] = mapped_column(Integer, nullable=False)  # order DataForSEO returned
    keyword: Mapped[str] = mapped_column(Text, nullable=False)
    search_volume: Mapped[int | None] = mapped_column(Integer)
    cpc: Mapped[float | None] = mapped_column(Float)
    competition: Mapped[float | None] = mapped_column(Float)  # 0 to 1
    competition_level: Mapped[str | None] = mapped_column(String(16))
    difficulty: Mapped[int | None] = mapped_column(Integer)  # 0 to 100
    intent: Mapped[str | None] = mapped_column(String(24))
    # Monthly volumes, newest first: [{"year": 2026, "month": 10, "search_volume": 880}, ...]
    trend: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    # Google Ads volume, only when the run asked for exact volume.
    ads_search_volume: Mapped[int | None] = mapped_column(Integer)


class DomainOverviewRecord(Base):
    """A domain's estimated traffic and top keywords. `data` is our normalized
    DomainOverview model (core.providers.base), never vendor JSON."""

    __tablename__ = "domain_overviews"
    __table_args__ = (
        Index("ix_domain_overviews_org_project_fetched", "org_id", "project_id", "fetched_at"),
        Index(
            "ix_domain_overviews_cache",
            "org_id",
            "project_id",
            "domain",
            "country_code",
            "language_code",
            "fetched_at",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    domain: Mapped[str] = mapped_column(String(253), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    language_code: Mapped[str] = mapped_column(String(8), nullable=False)
    data: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    cost_usd: Mapped[Decimal] = mapped_column(USD, nullable=False, server_default="0")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("profiles.id", ondelete="SET NULL")
    )
    fetched_at: Mapped[datetime] = created_at_col()


class Device(StrEnum):
    desktop = "desktop"
    mobile = "mobile"


class TrackedKeyword(Base):
    """A keyword whose ranking a project follows. Rank checks arrive in M4."""

    __tablename__ = "tracked_keywords"
    __table_args__ = (
        UniqueConstraint("project_id", "keyword", "country_code", "device"),
        CheckConstraint(f"device IN ({_values(Device)})", name="device_valid"),
        Index("ix_tracked_keywords_org_project", "org_id", "project_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    keyword: Mapped[str] = mapped_column(Text, nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    language_code: Mapped[str] = mapped_column(String(8), nullable=False)
    device: Mapped[str] = mapped_column(String(8), nullable=False, server_default="desktop")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("profiles.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = created_at_col()


# ---------------------------------------------------------------------------
# Rank tracking (docs/07 "Rank checks", M4). A batch is one check of a project's
# tracked keywords. Each keyword gets one or more queued SERP tasks (a second read
# when the first failed or looks wrong); the best read becomes its rank result.
# ---------------------------------------------------------------------------


class RankCheckStatus(StrEnum):
    running = "running"  # tasks queued at DataForSEO, results not all collected
    done = "done"
    failed = "failed"  # nothing could be checked (budget, provider error)


class RankTaskStatus(StrEnum):
    queued = "queued"
    done = "done"
    failed = "failed"


class RankCheckBatch(Base):
    __tablename__ = "rank_check_batches"
    __table_args__ = (
        CheckConstraint(f"status IN ({_values(RankCheckStatus)})", name="status_valid"),
        CheckConstraint("trigger IN ('scheduled', 'manual')", name="trigger_valid"),
        Index(
            "ix_rank_check_batches_org_project_submitted", "org_id", "project_id", "submitted_at"
        ),
        # At most one running check per project: a second "check now" cannot pay twice.
        Index(
            "uq_rank_check_batches_one_running",
            "project_id",
            unique=True,
            postgresql_where="status = 'running'",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    depth: Mapped[int] = mapped_column(Integer, nullable=False)
    keyword_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(USD, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("profiles.id", ondelete="SET NULL")
    )
    submitted_at: Mapped[datetime] = created_at_col()
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RankCheckTask(Base):
    """One queued Google search (one read) for one tracked keyword in a batch."""

    __tablename__ = "rank_check_tasks"
    __table_args__ = (
        CheckConstraint(f"status IN ({_values(RankTaskStatus)})", name="status_valid"),
        Index("ix_rank_check_tasks_org_batch", "org_id", "batch_id"),
        Index("ix_rank_check_tasks_status_posted", "status", "posted_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rank_check_batches.id", ondelete="CASCADE"), nullable=False
    )
    tracked_keyword_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tracked_keywords.id", ondelete="CASCADE"), nullable=False
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)  # 1, 2 or 3
    provider_task_id: Mapped[str | None] = mapped_column(Text)  # DataForSEO task id
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    position: Mapped[int | None] = mapped_column(Integer)
    url: Mapped[str | None] = mapped_column(Text)
    serp_features: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default="[]")
    error: Mapped[str | None] = mapped_column(Text)
    posted_at: Mapped[datetime] = created_at_col()
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RankResult(Base):
    """A keyword's position from one check. position None = not in the top `depth`."""

    __tablename__ = "rank_results"
    __table_args__ = (
        UniqueConstraint("batch_id", "tracked_keyword_id"),
        Index("ix_rank_results_org_keyword_checked", "org_id", "tracked_keyword_id", "checked_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    tracked_keyword_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tracked_keywords.id", ondelete="CASCADE"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rank_check_batches.id", ondelete="CASCADE"), nullable=False
    )
    checked_at: Mapped[datetime] = created_at_col()
    position: Mapped[int | None] = mapped_column(Integer)
    url: Mapped[str | None] = mapped_column(Text)
    serp_features: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default="[]")
    depth: Mapped[int] = mapped_column(Integer, nullable=False)


# ---------- Site audit (M5) ----------


class AuditStatus(StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"
    cancelled = "cancelled"


class Severity(StrEnum):
    error = "error"
    warning = "warning"
    notice = "notice"


class Audit(Base):
    __tablename__ = "audits"
    __table_args__ = (
        CheckConstraint(f"status IN ({_values(AuditStatus)})", name="status_valid"),
        CheckConstraint("progress BETWEEN 0 AND 100", name="progress_valid"),
        CheckConstraint("max_pages BETWEEN 1 AND 5000", name="max_pages_valid"),
        CheckConstraint("lighthouse_pages BETWEEN 0 AND 10", name="lighthouse_pages_valid"),
        Index("ix_audits_org_project_created", "org_id", "project_id", "created_at"),
        Index("ix_audits_status_progress", "status", "last_progress_at"),
        # One audit at a time per project.
        Index(
            "uq_audits_one_active",
            "project_id",
            unique=True,
            postgresql_where="status IN ('queued', 'running')",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    start_url: Mapped[str] = mapped_column(Text, nullable=False)
    max_pages: Mapped[int] = mapped_column(Integer, nullable=False)
    render_js: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    lighthouse_pages: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    pages_crawled: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # The crawl stopped at max_pages with URLs left over (orphan checks are skipped then).
    hit_page_limit: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    score: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    errors: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    warnings: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    notices: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(USD, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("profiles.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = created_at_col()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Heartbeat: the sweeper fails a running audit with no progress for 30 minutes.
    last_progress_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditPage(Base):
    """One URL the crawler fetched (or was not allowed to fetch)."""

    __tablename__ = "audit_pages"
    __table_args__ = (
        UniqueConstraint("audit_id", "url"),
        Index("ix_audit_pages_org_audit", "org_id", "audit_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    audit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("audits.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    final_url: Mapped[str | None] = mapped_column(Text)
    status_code: Mapped[int | None] = mapped_column(Integer)  # None: not fetched; 0: no answer
    fetch_error: Mapped[str | None] = mapped_column(Text)
    redirects: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default="[]")
    content_type: Mapped[str | None] = mapped_column(Text)
    is_html: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    title: Mapped[str | None] = mapped_column(Text)
    meta_description: Mapped[str | None] = mapped_column(Text)
    h1_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    canonical: Mapped[str | None] = mapped_column(Text)
    noindex: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    response_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    depth: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    images_missing_alt: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    mixed_content: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    javascript_shell: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    blocked_by_robots: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    in_sitemap: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    links_out: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    inbound_links: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    content_hash: Mapped[str | None] = mapped_column(String(40))
    html_s3_key: Mapped[str | None] = mapped_column(Text)
    crawled_at: Mapped[datetime] = created_at_col()


class AuditLink(Base):
    __tablename__ = "audit_links"
    __table_args__ = (
        UniqueConstraint("from_page_id", "to_url"),
        Index("ix_audit_links_org_audit", "org_id", "audit_id"),
        Index("ix_audit_links_audit_to_url", "audit_id", "to_url"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    audit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("audits.id", ondelete="CASCADE"), nullable=False
    )
    from_page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("audit_pages.id", ondelete="CASCADE"), nullable=False
    )
    to_url: Mapped[str] = mapped_column(Text, nullable=False)
    is_internal: Mapped[bool] = mapped_column(Boolean, nullable=False)
    nofollow: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # Filled for external links when they are checked (internal: see audit_pages).
    status_code: Mapped[int | None] = mapped_column(Integer)
    check_error: Mapped[str | None] = mapped_column(Text)


class AuditIssue(Base):
    __tablename__ = "audit_issues"
    __table_args__ = (
        CheckConstraint(f"severity IN ({_values(Severity)})", name="severity_valid"),
        Index("ix_audit_issues_org_audit_severity", "org_id", "audit_id", "severity"),
        Index("ix_audit_issues_audit_code", "audit_id", "code"),
        Index("ix_audit_issues_page", "page_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    audit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("audits.id", ondelete="CASCADE"), nullable=False
    )
    page_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("audit_pages.id", ondelete="CASCADE")
    )
    code: Mapped[str] = mapped_column(String(48), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    detail: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, server_default="{}")


class AuditLighthouse(Base):
    """Lighthouse scores (0 to 100) for one page of an audit. Paid, opt-in."""

    __tablename__ = "audit_lighthouse"
    __table_args__ = (
        UniqueConstraint("audit_id", "page_id"),
        Index("ix_audit_lighthouse_org_audit", "org_id", "audit_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    audit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("audits.id", ondelete="CASCADE"), nullable=False
    )
    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("audit_pages.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    performance: Mapped[int | None] = mapped_column(Integer)
    seo: Mapped[int | None] = mapped_column(Integer)
    accessibility: Mapped[int | None] = mapped_column(Integer)
    best_practices: Mapped[int | None] = mapped_column(Integer)
    data_s3_key: Mapped[str | None] = mapped_column(Text)
    cost_usd: Mapped[Decimal] = mapped_column(USD, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()
