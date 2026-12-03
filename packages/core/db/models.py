"""Tables from docs/04. Every customer-data table carries org_id."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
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
    __table_args__ = (Index("ix_projects_org_id_created_at", "org_id", "created_at"),)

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
