"""CLAUDE.md rule 1: org A's ids are invisible to a user from org B (always 404, never 403)."""

import uuid

import psycopg
import pytest

from .test_orgs import create_org

PROJECT = {"name": "A site", "domain": "a.example.com", "country_code": "IN", "language_code": "en"}


def add_research_rows(db: str, org_id: str, project_id: str) -> dict[str, str]:
    """A keyword research run, a domain overview and a tracked keyword in one project."""
    ids = {"run": str(uuid.uuid4()), "overview": str(uuid.uuid4()), "tracked": str(uuid.uuid4())}
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO keyword_research_runs (id, org_id, project_id, seed, seed_key, "
            "country_code, language_code, result_limit, status, result_count, cost_usd) "
            "VALUES (%s, %s, %s, 'secret seed', 'secret seed', 'IN', 'en', 10, 'done', 1, 0.01)",
            (ids["run"], org_id, project_id),
        )
        conn.execute(
            "INSERT INTO keyword_research_results (id, org_id, run_id, rank, keyword) "
            "VALUES (%s, %s, %s, 1, 'secret keyword')",
            (str(uuid.uuid4()), org_id, ids["run"]),
        )
        conn.execute(
            "INSERT INTO domain_overviews (id, org_id, project_id, domain, country_code, "
            "language_code, data, cost_usd) VALUES (%s, %s, %s, 'a.example.com', 'IN', 'en', "
            "'{\"top_limit\": 100}', 0.03)",
            (ids["overview"], org_id, project_id),
        )
        conn.execute(
            "INSERT INTO tracked_keywords (id, org_id, project_id, keyword, country_code, "
            "language_code) VALUES (%s, %s, %s, 'secret keyword', 'IN', 'en')",
            (ids["tracked"], org_id, project_id),
        )
        batch = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO rank_check_batches (id, org_id, project_id, status, trigger, depth) "
            "VALUES (%s, %s, %s, 'done', 'manual', 30)",
            (batch, org_id, project_id),
        )
        conn.execute(
            "INSERT INTO rank_check_tasks (id, org_id, batch_id, tracked_keyword_id, attempt, "
            "status, position) VALUES (%s, %s, %s, %s, 1, 'done', 4)",
            (str(uuid.uuid4()), org_id, batch, ids["tracked"]),
        )
        conn.execute(
            "INSERT INTO rank_results (id, org_id, tracked_keyword_id, batch_id, position, depth) "
            "VALUES (%s, %s, %s, %s, 4, 30)",
            (str(uuid.uuid4()), org_id, ids["tracked"], batch),
        )
        ids["audit"], ids["page"] = str(uuid.uuid4()), str(uuid.uuid4())
        conn.execute(
            "INSERT INTO audits (id, org_id, project_id, start_url, max_pages, status) "
            "VALUES (%s, %s, %s, 'https://www.example.com/', 10, 'done')",
            (ids["audit"], org_id, project_id),
        )
        conn.execute(
            "INSERT INTO audit_pages (id, org_id, audit_id, url, status_code, html_s3_key) "
            "VALUES (%s, %s, %s, 'https://www.example.com/secret', 200, 'org/x/page.html.gz')",
            (ids["page"], org_id, ids["audit"]),
        )
        conn.execute(
            "INSERT INTO audit_links (id, org_id, audit_id, from_page_id, to_url, is_internal) "
            "VALUES (%s, %s, %s, %s, 'https://www.example.com/x', true)",
            (str(uuid.uuid4()), org_id, ids["audit"], ids["page"]),
        )
        conn.execute(
            "INSERT INTO audit_issues (id, org_id, audit_id, page_id, code, severity) "
            "VALUES (%s, %s, %s, %s, 'missing_h1', 'warning')",
            (str(uuid.uuid4()), org_id, ids["audit"], ids["page"]),
        )
        conn.execute(
            "INSERT INTO audit_lighthouse (id, org_id, audit_id, page_id, url, performance) "
            "VALUES (%s, %s, %s, %s, 'https://www.example.com/secret', 90)",
            (str(uuid.uuid4()), org_id, ids["audit"], ids["page"]),
        )
    return ids


@pytest.fixture
async def two_orgs(api, db, make_user):
    alice, bob = make_user(), make_user()
    org_a = await create_org(api, alice, "Org A")
    await create_org(api, bob, "Org B")
    res = await api.post(f"/api/orgs/{org_a['id']}/projects", json=PROJECT, headers=alice.headers)
    project_id = res.json()["id"]
    return {
        "alice": alice,
        "bob": bob,
        "org_a": org_a["id"],
        "project_a": project_id,
        **add_research_rows(db, org_a["id"], project_id),
    }


ENDPOINTS = [
    ("GET", "/api/orgs/{org}", None),
    ("PATCH", "/api/orgs/{org}", {"name": "hacked"}),
    ("GET", "/api/orgs/{org}/members", None),
    ("PATCH", "/api/orgs/{org}/members/{alice}", {"role": "viewer"}),
    ("DELETE", "/api/orgs/{org}/members/{alice}", None),
    ("POST", "/api/orgs/{org}/invitations", {"email": "bob2@example.com", "role": "owner"}),
    ("GET", "/api/orgs/{org}/projects", None),
    ("POST", "/api/orgs/{org}/projects", PROJECT),
    ("GET", "/api/projects/{project}", None),
    ("PATCH", "/api/projects/{project}", {"name": "hacked"}),
    ("DELETE", "/api/projects/{project}", None),
    ("GET", "/api/orgs/{org}/usage", None),
    ("GET", "/api/orgs/{org}/usage/summary", None),
    ("GET", "/api/orgs/{org}/usage/export.csv", None),
    ("POST", "/api/projects/{project}/keywords/research", {"seed": "x"}),
    ("POST", "/api/projects/{project}/keywords/research?dry_run=true", {"seed": "x"}),
    ("GET", "/api/projects/{project}/keywords/research", None),
    ("GET", "/api/keyword-research/{run}", None),
    ("POST", "/api/projects/{project}/domain-overview", {}),
    ("POST", "/api/projects/{project}/domain-overview?dry_run=true", {}),
    ("GET", "/api/projects/{project}/domain-overviews", None),
    ("GET", "/api/domain-overviews/{overview}", None),
    ("GET", "/api/projects/{project}/tracked-keywords", None),
    ("POST", "/api/projects/{project}/tracked-keywords", {"keywords": ["x"]}),
    ("GET", "/api/tracked-keywords/{tracked}/history", None),
    ("POST", "/api/projects/{project}/rank-checks", None),
    ("POST", "/api/projects/{project}/rank-checks?dry_run=true", None),
    ("GET", "/api/projects/{project}/rank-checks", None),
    ("PATCH", "/api/projects/{project}", {"rank_depth": 100}),
    ("DELETE", "/api/tracked-keywords/{tracked}", None),
    ("POST", "/api/projects/{project}/audits", {}),
    ("POST", "/api/projects/{project}/audits?dry_run=true", {}),
    ("GET", "/api/projects/{project}/audits", None),
    ("GET", "/api/audits/{audit}", None),
    ("POST", "/api/audits/{audit}/cancel", None),
    ("GET", "/api/audits/{audit}/issue-summary", None),
    ("GET", "/api/audits/{audit}/issues", None),
    ("GET", "/api/audits/{audit}/pages", None),
    ("GET", "/api/audits/{audit}/pages/{page}", None),
    ("GET", "/api/audits/{audit}/pages/{page}/files/html", None),
    ("GET", "/api/audits/{audit}/pages/{page}/files/lighthouse", None),
    ("GET", "/api/audits/{audit}/lighthouse", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ENDPOINTS)
async def test_other_org_gets_404(api, two_orgs, method, path, body) -> None:
    url = path.format(
        org=two_orgs["org_a"],
        project=two_orgs["project_a"],
        alice=two_orgs["alice"].id,
        run=two_orgs["run"],
        overview=two_orgs["overview"],
        tracked=two_orgs["tracked"],
        audit=two_orgs["audit"],
        page=two_orgs["page"],
    )
    res = await api.request(method, url, json=body, headers=two_orgs["bob"].headers)
    assert res.status_code == 404, (method, url, res.text)
    assert res.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(("method", "path", "body"), ENDPOINTS)
async def test_unknown_ids_get_404(api, two_orgs, method, path, body) -> None:
    url = path.format(
        org=uuid.uuid4(),
        project=uuid.uuid4(),
        alice=uuid.uuid4(),
        run=uuid.uuid4(),
        overview=uuid.uuid4(),
        tracked=uuid.uuid4(),
        audit=uuid.uuid4(),
        page=uuid.uuid4(),
    )
    res = await api.request(method, url, json=body, headers=two_orgs["alice"].headers)
    assert res.status_code == 404


async def test_nothing_changed_after_attacks(api, two_orgs) -> None:
    alice = two_orgs["alice"]
    org = (await api.get(f"/api/orgs/{two_orgs['org_a']}", headers=alice.headers)).json()
    assert org["name"] == "Org A"
    project = (
        await api.get(f"/api/projects/{two_orgs['project_a']}", headers=alice.headers)
    ).json()
    assert project["name"] == "A site"


async def test_me_lists_only_own_orgs(api, two_orgs) -> None:
    me = (await api.get("/api/me", headers=two_orgs["bob"].headers)).json()
    assert [o["name"] for o in me["organizations"]] == ["Org B"]
