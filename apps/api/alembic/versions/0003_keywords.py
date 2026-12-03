"""Keyword research runs and results, domain overviews, tracked keywords (M3).

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USD = sa.Numeric(18, 8)


def _org_id() -> sa.Column:
    return sa.Column(
        "org_id",
        UUID(as_uuid=True),
        sa.ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )


def _project_id() -> sa.Column:
    return sa.Column(
        "project_id",
        UUID(as_uuid=True),
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )


def _created_by() -> sa.Column:
    return sa.Column(
        "created_by", UUID(as_uuid=True), sa.ForeignKey("profiles.id", ondelete="SET NULL")
    )


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.create_table(
        "keyword_research_runs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        _org_id(),
        _project_id(),
        sa.Column("seed", sa.String(200), nullable=False),
        sa.Column("seed_key", sa.String(200), nullable=False),
        sa.Column("country_code", sa.String(2), nullable=False),
        sa.Column("language_code", sa.String(8), nullable=False),
        sa.Column("result_limit", sa.Integer(), nullable=False),
        sa.Column("exact_volume", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("total_count", sa.Integer()),
        sa.Column("result_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", USD, nullable=False, server_default="0"),
        _created_by(),
        _now("created_at"),
    )
    op.create_index(
        "ix_keyword_research_runs_org_project_created",
        "keyword_research_runs",
        ["org_id", "project_id", "created_at"],
    )
    op.create_index(
        "ix_keyword_research_runs_cache",
        "keyword_research_runs",
        ["org_id", "project_id", "seed_key", "country_code", "language_code", "created_at"],
    )

    op.create_table(
        "keyword_research_results",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        _org_id(),
        sa.Column(
            "run_id",
            UUID(as_uuid=True),
            sa.ForeignKey("keyword_research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("keyword", sa.Text(), nullable=False),
        sa.Column("search_volume", sa.Integer()),
        sa.Column("cpc", sa.Float()),
        sa.Column("competition", sa.Float()),
        sa.Column("competition_level", sa.String(16)),
        sa.Column("difficulty", sa.Integer()),
        sa.Column("intent", sa.String(24)),
        sa.Column("trend", JSONB(), nullable=False, server_default="[]"),
        sa.Column("ads_search_volume", sa.Integer()),
    )
    op.create_index(
        "ix_keyword_research_results_org_run_rank",
        "keyword_research_results",
        ["org_id", "run_id", "rank"],
    )

    op.create_table(
        "domain_overviews",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        _org_id(),
        _project_id(),
        sa.Column("domain", sa.String(253), nullable=False),
        sa.Column("country_code", sa.String(2), nullable=False),
        sa.Column("language_code", sa.String(8), nullable=False),
        sa.Column("data", JSONB(), nullable=False),
        sa.Column("cost_usd", USD, nullable=False, server_default="0"),
        _created_by(),
        _now("fetched_at"),
    )
    op.create_index(
        "ix_domain_overviews_org_project_fetched",
        "domain_overviews",
        ["org_id", "project_id", "fetched_at"],
    )
    op.create_index(
        "ix_domain_overviews_cache",
        "domain_overviews",
        ["org_id", "project_id", "domain", "country_code", "language_code", "fetched_at"],
    )

    op.create_table(
        "tracked_keywords",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        _org_id(),
        _project_id(),
        sa.Column("keyword", sa.Text(), nullable=False),
        sa.Column("country_code", sa.String(2), nullable=False),
        sa.Column("language_code", sa.String(8), nullable=False),
        sa.Column("device", sa.String(8), nullable=False, server_default="desktop"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="true"),
        _created_by(),
        _now("created_at"),
        sa.UniqueConstraint(
            "project_id", "keyword", "country_code", "device", name="uq_tracked_keywords_project_id"
        ),
        sa.CheckConstraint(
            "device IN ('desktop', 'mobile')", name="ck_tracked_keywords_device_valid"
        ),
    )
    op.create_index("ix_tracked_keywords_org_project", "tracked_keywords", ["org_id", "project_id"])

    # Same pattern as 0001/0002: RLS on, no access for anon, read-only for members.
    for table in (
        "keyword_research_runs",
        "keyword_research_results",
        "domain_overviews",
        "tracked_keywords",
    ):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON public.{table} FROM anon, authenticated")
        op.execute(f"GRANT SELECT ON public.{table} TO authenticated")
        op.execute(
            f"CREATE POLICY {table}_member_read ON public.{table} FOR SELECT "
            "TO authenticated USING (public.is_org_member(org_id))"
        )


def downgrade() -> None:
    op.drop_table("tracked_keywords")
    op.drop_table("domain_overviews")
    op.drop_table("keyword_research_results")
    op.drop_table("keyword_research_runs")
