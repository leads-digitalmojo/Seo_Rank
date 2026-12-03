"""Rank tracking: project rank depth, check batches, SERP tasks, rank results (M4).

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USD = sa.Numeric(18, 8)


def _fk(name: str, table: str, ondelete: str = "CASCADE", nullable: bool = False) -> sa.Column:
    return sa.Column(
        name, UUID(as_uuid=True), sa.ForeignKey(f"{table}.id", ondelete=ondelete), nullable=nullable
    )


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.add_column(
        "projects", sa.Column("rank_depth", sa.Integer(), nullable=False, server_default="30")
    )
    op.create_check_constraint(
        "ck_projects_rank_depth_valid",
        "projects",
        "rank_depth BETWEEN 10 AND 100 AND rank_depth % 10 = 0",
    )

    op.create_table(
        "rank_check_batches",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        _fk("org_id", "organizations"),
        _fk("project_id", "projects"),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("keyword_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", USD, nullable=False, server_default="0"),
        sa.Column("error", sa.Text()),
        _fk("created_by", "profiles", ondelete="SET NULL", nullable=True),
        _now("submitted_at"),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('running', 'done', 'failed')", name="ck_rank_check_batches_status_valid"
        ),
        sa.CheckConstraint(
            "trigger IN ('scheduled', 'manual')", name="ck_rank_check_batches_trigger_valid"
        ),
    )
    op.create_index(
        "ix_rank_check_batches_org_project_submitted",
        "rank_check_batches",
        ["org_id", "project_id", "submitted_at"],
    )
    op.create_index(
        "uq_rank_check_batches_one_running",
        "rank_check_batches",
        ["project_id"],
        unique=True,
        postgresql_where="status = 'running'",
    )

    op.create_table(
        "rank_check_tasks",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        _fk("org_id", "organizations"),
        _fk("batch_id", "rank_check_batches"),
        _fk("tracked_keyword_id", "tracked_keywords"),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("provider_task_id", sa.Text()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("position", sa.Integer()),
        sa.Column("url", sa.Text()),
        sa.Column("serp_features", JSONB(), nullable=False, server_default="[]"),
        sa.Column("error", sa.Text()),
        _now("posted_at"),
        sa.Column("collected_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('queued', 'done', 'failed')", name="ck_rank_check_tasks_status_valid"
        ),
    )
    op.create_index("ix_rank_check_tasks_org_batch", "rank_check_tasks", ["org_id", "batch_id"])
    op.create_index(
        "ix_rank_check_tasks_status_posted", "rank_check_tasks", ["status", "posted_at"]
    )

    op.create_table(
        "rank_results",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        _fk("org_id", "organizations"),
        _fk("tracked_keyword_id", "tracked_keywords"),
        _fk("batch_id", "rank_check_batches"),
        _now("checked_at"),
        sa.Column("position", sa.Integer()),
        sa.Column("url", sa.Text()),
        sa.Column("serp_features", JSONB(), nullable=False, server_default="[]"),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.UniqueConstraint("batch_id", "tracked_keyword_id", name="uq_rank_results_batch_id"),
    )
    op.create_index(
        "ix_rank_results_org_keyword_checked",
        "rank_results",
        ["org_id", "tracked_keyword_id", "checked_at"],
    )

    # Same pattern as earlier migrations: RLS on, no access for anon, read-only for members.
    for table in ("rank_check_batches", "rank_check_tasks", "rank_results"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON public.{table} FROM anon, authenticated")
        op.execute(f"GRANT SELECT ON public.{table} TO authenticated")
        op.execute(
            f"CREATE POLICY {table}_member_read ON public.{table} FOR SELECT "
            "TO authenticated USING (public.is_org_member(org_id))"
        )


def downgrade() -> None:
    op.drop_table("rank_results")
    op.drop_table("rank_check_tasks")
    op.drop_table("rank_check_batches")
    op.drop_constraint("ck_projects_rank_depth_valid", "projects")
    op.drop_column("projects", "rank_depth")
