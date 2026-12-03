"""Site audit: audits, crawled pages, links, issues, Lighthouse scores (M5).

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AUDIT_TABLES = ("audits", "audit_pages", "audit_links", "audit_issues", "audit_lighthouse")


def upgrade() -> None:
    op.create_table(
        "audits",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("start_url", sa.Text(), nullable=False),
        sa.Column("max_pages", sa.Integer(), nullable=False),
        sa.Column("render_js", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("lighthouse_pages", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("progress", sa.Integer(), server_default="0", nullable=False),
        sa.Column("pages_crawled", sa.Integer(), server_default="0", nullable=False),
        sa.Column("hit_page_limit", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("score", sa.Numeric(precision=4, scale=1), nullable=True),
        sa.Column("errors", sa.Integer(), server_default="0", nullable=False),
        sa.Column("warnings", sa.Integer(), server_default="0", nullable=False),
        sa.Column("notices", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "cost_usd", sa.Numeric(precision=18, scale=8), server_default="0", nullable=False
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_progress_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed', 'cancelled')",
            name=op.f("ck_audits_status_valid"),
        ),
        sa.CheckConstraint(
            "lighthouse_pages BETWEEN 0 AND 10", name=op.f("ck_audits_lighthouse_pages_valid")
        ),
        sa.CheckConstraint("max_pages BETWEEN 1 AND 5000", name=op.f("ck_audits_max_pages_valid")),
        sa.CheckConstraint("progress BETWEEN 0 AND 100", name=op.f("ck_audits_progress_valid")),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["profiles.id"],
            name=op.f("fk_audits_created_by_profiles"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f("fk_audits_org_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_audits_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audits")),
    )
    op.create_index(
        "ix_audits_org_project_created",
        "audits",
        ["org_id", "project_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_audits_status_progress", "audits", ["status", "last_progress_at"], unique=False
    )
    op.create_index(
        "uq_audits_one_active",
        "audits",
        ["project_id"],
        unique=True,
        postgresql_where="status IN ('queued', 'running')",
    )
    op.create_table(
        "audit_pages",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("audit_id", sa.UUID(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("final_url", sa.Text(), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("fetch_error", sa.Text(), nullable=True),
        sa.Column(
            "redirects",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("content_type", sa.Text(), nullable=True),
        sa.Column("is_html", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("meta_description", sa.Text(), nullable=True),
        sa.Column("h1_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("word_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("canonical", sa.Text(), nullable=True),
        sa.Column("noindex", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("response_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("size_bytes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("depth", sa.Integer(), server_default="0", nullable=False),
        sa.Column("images_missing_alt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("mixed_content", sa.Integer(), server_default="0", nullable=False),
        sa.Column("javascript_shell", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("blocked_by_robots", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("in_sitemap", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("links_out", sa.Integer(), server_default="0", nullable=False),
        sa.Column("inbound_links", sa.Integer(), server_default="0", nullable=False),
        sa.Column("content_hash", sa.String(length=40), nullable=True),
        sa.Column("html_s3_key", sa.Text(), nullable=True),
        sa.Column(
            "crawled_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["audit_id"],
            ["audits.id"],
            name=op.f("fk_audit_pages_audit_id_audits"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f("fk_audit_pages_org_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_pages")),
        sa.UniqueConstraint("audit_id", "url", name=op.f("uq_audit_pages_audit_id")),
    )
    op.create_index("ix_audit_pages_org_audit", "audit_pages", ["org_id", "audit_id"], unique=False)
    op.create_table(
        "audit_issues",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("audit_id", sa.UUID(), nullable=False),
        sa.Column("page_id", sa.UUID(), nullable=True),
        sa.Column("code", sa.String(length=48), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column(
            "detail", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.CheckConstraint(
            "severity IN ('error', 'warning', 'notice')",
            name=op.f("ck_audit_issues_severity_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["audit_id"],
            ["audits.id"],
            name=op.f("fk_audit_issues_audit_id_audits"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f("fk_audit_issues_org_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["audit_pages.id"],
            name=op.f("fk_audit_issues_page_id_audit_pages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_issues")),
    )
    op.create_index(
        "ix_audit_issues_audit_code", "audit_issues", ["audit_id", "code"], unique=False
    )
    op.create_index(
        "ix_audit_issues_org_audit_severity",
        "audit_issues",
        ["org_id", "audit_id", "severity"],
        unique=False,
    )
    op.create_index("ix_audit_issues_page", "audit_issues", ["page_id"], unique=False)
    op.create_table(
        "audit_lighthouse",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("audit_id", sa.UUID(), nullable=False),
        sa.Column("page_id", sa.UUID(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("performance", sa.Integer(), nullable=True),
        sa.Column("seo", sa.Integer(), nullable=True),
        sa.Column("accessibility", sa.Integer(), nullable=True),
        sa.Column("best_practices", sa.Integer(), nullable=True),
        sa.Column("data_s3_key", sa.Text(), nullable=True),
        sa.Column(
            "cost_usd", sa.Numeric(precision=18, scale=8), server_default="0", nullable=False
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["audit_id"],
            ["audits.id"],
            name=op.f("fk_audit_lighthouse_audit_id_audits"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f("fk_audit_lighthouse_org_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["audit_pages.id"],
            name=op.f("fk_audit_lighthouse_page_id_audit_pages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_lighthouse")),
        sa.UniqueConstraint("audit_id", "page_id", name=op.f("uq_audit_lighthouse_audit_id")),
    )
    op.create_index(
        "ix_audit_lighthouse_org_audit", "audit_lighthouse", ["org_id", "audit_id"], unique=False
    )
    op.create_table(
        "audit_links",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("audit_id", sa.UUID(), nullable=False),
        sa.Column("from_page_id", sa.UUID(), nullable=False),
        sa.Column("to_url", sa.Text(), nullable=False),
        sa.Column("is_internal", sa.Boolean(), nullable=False),
        sa.Column("nofollow", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("check_error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["audit_id"],
            ["audits.id"],
            name=op.f("fk_audit_links_audit_id_audits"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["from_page_id"],
            ["audit_pages.id"],
            name=op.f("fk_audit_links_from_page_id_audit_pages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name=op.f("fk_audit_links_org_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_links")),
        sa.UniqueConstraint("from_page_id", "to_url", name=op.f("uq_audit_links_from_page_id")),
    )
    op.create_index(
        "ix_audit_links_audit_to_url", "audit_links", ["audit_id", "to_url"], unique=False
    )
    op.create_index("ix_audit_links_org_audit", "audit_links", ["org_id", "audit_id"], unique=False)

    # Same pattern as earlier migrations: RLS on, no access for anon, read-only for members.
    for table in AUDIT_TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON public.{table} FROM anon, authenticated")
        op.execute(f"GRANT SELECT ON public.{table} TO authenticated")
        op.execute(
            f"CREATE POLICY {table}_member_read ON public.{table} FOR SELECT "
            "TO authenticated USING (public.is_org_member(org_id))"
        )


def downgrade() -> None:
    op.drop_index("ix_audit_links_org_audit", table_name="audit_links")
    op.drop_index("ix_audit_links_audit_to_url", table_name="audit_links")
    op.drop_table("audit_links")
    op.drop_index("ix_audit_lighthouse_org_audit", table_name="audit_lighthouse")
    op.drop_table("audit_lighthouse")
    op.drop_index("ix_audit_issues_page", table_name="audit_issues")
    op.drop_index("ix_audit_issues_org_audit_severity", table_name="audit_issues")
    op.drop_index("ix_audit_issues_audit_code", table_name="audit_issues")
    op.drop_table("audit_issues")
    op.drop_index("ix_audit_pages_org_audit", table_name="audit_pages")
    op.drop_table("audit_pages")
    op.drop_index(
        "uq_audits_one_active",
        table_name="audits",
        postgresql_where="status IN ('queued', 'running')",
    )
    op.drop_index("ix_audits_status_progress", table_name="audits")
    op.drop_index("ix_audits_org_project_created", table_name="audits")
    op.drop_table("audits")
