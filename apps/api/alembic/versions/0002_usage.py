"""Usage and cost: usage_events, org_budget_months, provider_balance_snapshots + RLS.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USD = sa.Numeric(18, 8)
STATUS_CHECK = "status IN ('reserved', 'settled', 'failed', 'failed_billable', 'refunded')"
PROVIDER_CHECK = "provider IN ('dataforseo', 'anthropic', 'google')"


def upgrade() -> None:
    op.create_table(
        "usage_events",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "org_id",
            UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id", UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="SET NULL")
        ),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("profiles.id", ondelete="SET NULL")),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("feature", sa.String(40), nullable=False),
        sa.Column("units", JSONB(), nullable=False, server_default="{}"),
        sa.Column("estimated_usd", USD, nullable=False),
        sa.Column("actual_usd", USD),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("request_id", sa.Text()),
        sa.Column("error", sa.Text()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("settled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(STATUS_CHECK, name="ck_usage_events_status_valid"),
        sa.CheckConstraint(PROVIDER_CHECK, name="ck_usage_events_provider_valid"),
    )
    op.create_index("ix_usage_events_org_id_created_at", "usage_events", ["org_id", "created_at"])
    op.create_index("ix_usage_events_status_created_at", "usage_events", ["status", "created_at"])

    op.create_table(
        "org_budget_months",
        sa.Column(
            "org_id",
            UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("month", sa.Date(), primary_key=True),
        sa.Column("budget_usd", sa.Numeric(12, 2), nullable=False),
        sa.Column("spent_usd", USD, nullable=False, server_default="0"),
        sa.Column("reserved_usd", USD, nullable=False, server_default="0"),
        sa.Column("warned_80_at", sa.DateTime(timezone=True)),
        sa.Column("daily_alert_on", sa.Date()),
    )

    op.create_table(
        "provider_balance_snapshots",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("balance_usd", USD, nullable=False),
        sa.Column("total_deposited_usd", USD, nullable=False),
        sa.Column(
            "taken_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(PROVIDER_CHECK, name="ck_provider_balance_snapshots_provider_valid"),
    )

    # Same pattern as 0001: RLS on, no access for anon, read-only for members.
    for table in ("usage_events", "org_budget_months", "provider_balance_snapshots"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON public.{table} FROM anon, authenticated")
    for table in ("usage_events", "org_budget_months"):
        op.execute(f"GRANT SELECT ON public.{table} TO authenticated")
        op.execute(
            f"CREATE POLICY {table}_member_read ON public.{table} FOR SELECT "
            "TO authenticated USING (public.is_org_member(org_id))"
        )
    # provider_balance_snapshots describes our own vendor account: server-only, no policy.


def downgrade() -> None:
    op.drop_table("provider_balance_snapshots")
    op.drop_table("org_budget_months")
    op.drop_table("usage_events")
