"""Tenancy: profiles, organizations, org_members, org_invitations, projects + RLS.

Revision ID: 0001
Revises:
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE_CHECK = "role IN ('owner', 'admin', 'member', 'viewer')"
TABLES = ["profiles", "organizations", "org_members", "org_invitations", "projects"]


def upgrade() -> None:
    op.create_table(
        "profiles",
        # id == auth.users.id; deleting the auth user deletes the profile.
        sa.Column(
            "id",
            UUID(as_uuid=True),
            sa.ForeignKey("auth.users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("email", sa.Text, nullable=False),
        sa.Column("full_name", sa.Text),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_table(
        "organizations",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("slug", sa.String(80), nullable=False, unique=True),
        sa.Column("monthly_budget_usd", sa.Numeric(12, 2), nullable=False, server_default="100"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_table(
        "org_members",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "org_id",
            UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("org_id", "user_id", name="uq_org_members_org_id"),
        sa.CheckConstraint(ROLE_CHECK, name="ck_org_members_role_valid"),
    )
    op.create_index("ix_org_members_user_id", "org_members", ["user_id"])
    op.create_table(
        "org_invitations",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "org_id",
            UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("email", sa.Text, nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "invited_by", UUID(as_uuid=True), sa.ForeignKey("profiles.id", ondelete="SET NULL")
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(ROLE_CHECK, name="ck_org_invitations_role_valid"),
    )
    op.create_index("ix_org_invitations_org_id_email", "org_invitations", ["org_id", "email"])
    op.create_table(
        "projects",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "org_id",
            UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("domain", sa.String(253), nullable=False),
        sa.Column("country_code", sa.String(2), nullable=False),
        sa.Column("language_code", sa.String(8), nullable=False),
        sa.Column(
            "created_by", UUID(as_uuid=True), sa.ForeignKey("profiles.id", ondelete="SET NULL")
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_projects_org_id_created_at", "projects", ["org_id", "created_at"])

    # ---- Row Level Security (second safety net, docs/04) ----
    # The API connects as the table owner and bypasses RLS, so app-level org filters
    # remain mandatory. RLS protects data if anything ever talks to Supabase's Data API
    # directly with a user token or the public anon key.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.is_org_member(target_org uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = ''
        AS $$
          SELECT EXISTS (
            SELECT 1 FROM public.org_members m
            WHERE m.org_id = target_org AND m.user_id = auth.uid()
          );
        $$;
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.is_org_member(uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.is_org_member(uuid) TO authenticated")

    # Supabase grants ALL on new public tables to anon and authenticated by default.
    # Tighten that: anon gets nothing, authenticated may only SELECT (filtered by RLS).
    # (RLS does not cover TRUNCATE, so revoking privileges matters too.)
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON public.{table} FROM anon, authenticated")
        if table != "org_invitations":  # token hashes never leave the server
            op.execute(f"GRANT SELECT ON public.{table} TO authenticated")

    # Alembic's own bookkeeping table also lives in public: hide it from the Data API.
    op.execute("ALTER TABLE public.alembic_version ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.alembic_version FROM anon, authenticated")

    # Read-only policies for signed-in users. No write policies: all writes go through the API.
    # org_invitations gets no policy at all (token hashes stay server-side).
    op.execute(
        "CREATE POLICY profiles_self_read ON public.profiles FOR SELECT TO authenticated "
        "USING (id = auth.uid())"
    )
    op.execute(
        "CREATE POLICY organizations_member_read ON public.organizations FOR SELECT "
        "TO authenticated USING (public.is_org_member(id))"
    )
    op.execute(
        "CREATE POLICY org_members_member_read ON public.org_members FOR SELECT "
        "TO authenticated USING (public.is_org_member(org_id))"
    )
    op.execute(
        "CREATE POLICY projects_member_read ON public.projects FOR SELECT "
        "TO authenticated USING (public.is_org_member(org_id))"
    )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
    op.execute("DROP FUNCTION IF EXISTS public.is_org_member(uuid)")
