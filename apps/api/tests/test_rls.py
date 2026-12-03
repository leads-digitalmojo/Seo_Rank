"""Row Level Security and grants (second safety net): what a client would get through
Supabase's Data API, simulated with the `authenticated` / `anon` roles and JWT claims.
The test stub grants ALL on new tables to both roles, like Supabase does."""

import json

import psycopg
import pytest

from .test_tenant_isolation import two_orgs  # noqa: F401  (fixture)


def run_as(db: str, role: str, sub: str | None, sql: str) -> list[tuple]:
    with psycopg.connect(db) as conn:
        conn.execute(f"SET ROLE {role}")
        if sub:
            conn.execute(
                "SELECT set_config('request.jwt.claims', %s, true)", (json.dumps({"sub": sub}),)
            )
        cur = conn.execute(sql)
        return cur.fetchall() if cur.description else []


def count(db: str, role: str, sub: str | None, table: str) -> int:
    return run_as(db, role, sub, f"SELECT count(*) FROM public.{table}")[0][0]


def test_every_public_table_has_rls(db) -> None:
    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT c.relname, c.relrowsecurity FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r'"
        ).fetchall()
    assert rows, "no tables found"
    assert [name for name, rls in rows if not rls] == []


async def test_rls_limits_rows_to_members(api, db, two_orgs) -> None:  # noqa: F811
    alice, bob = str(two_orgs["alice"].id), str(two_orgs["bob"].id)
    assert count(db, "authenticated", alice, "projects") == 1
    assert count(db, "authenticated", bob, "projects") == 0
    assert count(db, "authenticated", bob, "organizations") == 1  # only Org B
    assert count(db, "authenticated", bob, "org_members") == 1
    assert count(db, "authenticated", bob, "profiles") == 1  # only self


async def test_rls_limits_usage_rows_to_members(api, db, two_orgs) -> None:  # noqa: F811
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO usage_events (id, org_id, provider, endpoint, feature, estimated_usd, "
            "status) VALUES (gen_random_uuid(), %s, 'dataforseo', 'x', 'x', 0.01, 'settled')",
            (two_orgs["org_a"],),
        )
        conn.execute(
            "INSERT INTO org_budget_months (org_id, month, budget_usd) "
            "VALUES (%s, date_trunc('month', now())::date, 100)",
            (two_orgs["org_a"],),
        )
    alice, bob = str(two_orgs["alice"].id), str(two_orgs["bob"].id)
    for table in ("usage_events", "org_budget_months"):
        assert count(db, "authenticated", alice, table) == 1
        assert count(db, "authenticated", bob, table) == 0


async def test_rls_limits_research_rows_to_members(api, db, two_orgs) -> None:  # noqa: F811
    # two_orgs put one row of each in Org A's project.
    alice, bob = str(two_orgs["alice"].id), str(two_orgs["bob"].id)
    for table in RESEARCH_TABLES:
        assert count(db, "authenticated", alice, table) == 1
        assert count(db, "authenticated", bob, table) == 0


RESEARCH_TABLES = (
    "keyword_research_runs",
    "keyword_research_results",
    "domain_overviews",
    "tracked_keywords",
    "rank_check_batches",
    "rank_check_tasks",
    "rank_results",
    "audits",
    "audit_pages",
    "audit_links",
    "audit_issues",
    "audit_lighthouse",
)


@pytest.mark.parametrize(
    "table",
    [
        "projects",
        "organizations",
        "org_members",
        "profiles",
        "org_invitations",
        "alembic_version",
        "usage_events",
        "org_budget_months",
        "provider_balance_snapshots",
        *RESEARCH_TABLES,
    ],
)
def test_anon_has_no_access(db, table) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        count(db, "anon", None, table)


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO public.projects (id, org_id, name, domain, country_code, language_code) "
        "VALUES (gen_random_uuid(), gen_random_uuid(), 'x', 'x.com', 'IN', 'en')",
        "UPDATE public.organizations SET name = 'x'",
        "DELETE FROM public.org_members",
        "TRUNCATE public.projects",
        "SELECT * FROM public.org_invitations",
        "SELECT * FROM public.alembic_version",
        "UPDATE public.alembic_version SET version_num = 'x'",
        "SELECT * FROM public.provider_balance_snapshots",
        "UPDATE public.org_budget_months SET spent_usd = 0",
        "INSERT INTO public.usage_events (id, org_id, provider, endpoint, feature, "
        "estimated_usd, status) VALUES (gen_random_uuid(), gen_random_uuid(), 'dataforseo', "
        "'x', 'x', 0, 'settled')",
        "DELETE FROM public.usage_events",
        "UPDATE public.keyword_research_runs SET cost_usd = 0",
        "DELETE FROM public.keyword_research_results",
        "UPDATE public.domain_overviews SET data = '{}'",
        "UPDATE public.rank_results SET position = 1",
        "DELETE FROM public.rank_check_batches",
        "UPDATE public.audits SET status = 'cancelled'",
        "DELETE FROM public.audit_pages",
        "UPDATE public.audit_issues SET severity = 'notice'",
        "DELETE FROM public.audit_links",
        "UPDATE public.audit_lighthouse SET performance = 100",
        "INSERT INTO public.tracked_keywords (id, org_id, project_id, keyword, country_code, "
        "language_code) VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
        "'x', 'IN', 'en')",
    ],
)
def test_authenticated_cannot_write_or_read_internal_tables(db, sql) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        run_as(db, "authenticated", "00000000-0000-0000-0000-000000000001", sql)
