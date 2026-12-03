"""M5 audit API: start (with dry run), validation, cancel, issues, pages, files."""

import uuid
from decimal import Decimal

import pytest

from app.jobs import get_job_queue
from app.services.audits import get_file_storage, get_url_policy
from core.audit.url_policy import UrlPolicy
from core.storage import MemoryStorage

from .test_research_api import Setup, setup  # noqa: F401  (fixture)

D = Decimal
DNS = {
    "example.com": ["93.184.215.14"],
    "www.example.com": ["93.184.215.14"],
    "blog.example.com": ["93.184.215.15"],
}


class FakeQueue:
    def __init__(self, fail: bool = False) -> None:
        self.audits: list[uuid.UUID] = []
        self.fail = fail

    async def enqueue_audit(self, audit_id: uuid.UUID) -> None:
        if self.fail:
            raise ConnectionError("redis down")
        self.audits.append(audit_id)


async def fake_resolve(host: str, port: int) -> list[str]:
    if host == "intranet.example.com":
        return ["10.0.0.7"]
    if host not in DNS:
        raise OSError("no such host")
    return DNS[host]


@pytest.fixture
def audit_setup(setup):  # noqa: F811
    queue = FakeQueue()
    storage = MemoryStorage()
    setup.app.dependency_overrides[get_job_queue] = lambda: queue
    setup.app.dependency_overrides[get_url_policy] = lambda: UrlPolicy(fake_resolve)
    setup.app.dependency_overrides[get_file_storage] = lambda: storage
    setup.queue, setup.storage = queue, storage
    return setup


async def start(s: Setup, body: dict | None = None, dry_run: bool = False, user=None):
    url = f"/api/projects/{s.project_id}/audits" + ("?dry_run=true" if dry_run else "")
    return await s.api.post(url, json=body or {}, headers=(user or s.owner).headers)


async def test_start_an_audit(audit_setup) -> None:
    s = audit_setup
    dry = await start(s, {"lighthouse_pages": 3}, dry_run=True)
    assert dry.status_code == 202, dry.text
    est = dry.json()
    # The test project's domain is www.example.com.
    assert est["start_url"] == "https://www.example.com/" and est["max_pages"] == 500
    assert D(est["estimate_usd"]) == D("0.015") and est["allowed"] and not est["running"]
    assert s.queue.audits == []

    res = await start(s, {"start_url": "https://blog.example.com/news#top", "max_pages": 50})
    assert res.status_code == 202, res.text
    audit = res.json()
    assert (audit["status"], audit["start_url"], audit["max_pages"]) == (
        "queued",
        "https://blog.example.com/news",
        50,
    )
    assert s.queue.audits == [uuid.UUID(audit["id"])]

    again = await start(s)
    assert again.status_code == 409 and again.json()["error"]["code"] == "audit_running"
    assert (await start(s, dry_run=True)).json()["running"] is True

    got = await s.api.get(f"/api/audits/{audit['id']}", headers=s.owner.headers)
    assert got.status_code == 200 and got.json()["id"] == audit["id"]
    listed = await s.api.get(f"/api/projects/{s.project_id}/audits", headers=s.owner.headers)
    assert [a["id"] for a in listed.json()["items"]] == [audit["id"]]


@pytest.mark.parametrize(
    ("start_url", "code"),
    [
        ("https://other-site.test/", "start_url_off_site"),
        ("https://example.com.evil.test/", "start_url_off_site"),
        ("ftp://example.com/", "invalid_start_url"),
        ("https://intranet.example.com/", "start_url_blocked"),
        ("https://missing.example.com/", "start_url_blocked"),
        ("https://example.com:8443/", "start_url_blocked"),
    ],
)
async def test_start_url_must_be_a_public_page_of_the_project(audit_setup, start_url, code) -> None:
    res = await start(audit_setup, {"start_url": start_url})
    assert res.status_code == 422 and res.json()["error"]["code"] == code, res.text
    assert audit_setup.queue.audits == []


async def test_limits_and_budget(audit_setup) -> None:
    s = audit_setup
    assert (await start(s, {"max_pages": 5001})).status_code == 422
    assert (await start(s, {"lighthouse_pages": 11})).status_code == 422
    s.set_budget("0")
    dry = (await start(s, {"lighthouse_pages": 2}, dry_run=True)).json()
    assert dry["allowed"] is False
    res = await start(s, {"lighthouse_pages": 2})
    assert res.status_code == 409 and res.json()["error"]["code"] == "budget_exceeded"
    # Crawling alone costs nothing per call, so it still runs on a zero budget.
    assert (await start(s)).status_code == 202


async def test_queue_down_fails_the_audit_instead_of_leaving_it_queued(audit_setup) -> None:
    s = audit_setup
    s.app.dependency_overrides[get_job_queue] = lambda: FakeQueue(fail=True)
    res = await start(s)
    assert res.status_code == 503
    assert s.sql("SELECT status FROM audits") == [("failed",)]
    s.app.dependency_overrides[get_job_queue] = lambda: s.queue
    assert (await start(s)).status_code == 202  # not blocked by the failed one


async def test_cancel(audit_setup, make_user) -> None:
    s = audit_setup
    audit_id = (await start(s)).json()["id"]
    viewer = make_user()
    await s.add_member(viewer, "viewer")
    assert (
        await s.api.post(f"/api/audits/{audit_id}/cancel", headers=viewer.headers)
    ).status_code == 403
    res = await s.api.post(f"/api/audits/{audit_id}/cancel", headers=s.owner.headers)
    assert res.status_code == 200 and res.json()["status"] == "cancelled"
    again = await s.api.post(f"/api/audits/{audit_id}/cancel", headers=s.owner.headers)
    assert again.status_code == 409


async def test_viewers_read_but_cannot_start(audit_setup, make_user) -> None:
    s = audit_setup
    viewer = make_user()
    await s.add_member(viewer, "viewer")
    assert (await start(s, user=viewer)).status_code == 403
    assert (await start(s, dry_run=True, user=viewer)).status_code == 403
    audit_id = (await start(s)).json()["id"]
    assert (await s.api.get(f"/api/audits/{audit_id}", headers=viewer.headers)).status_code == 200


def seed_results(s: Setup, audit_id: str, storage: MemoryStorage) -> dict[str, str]:
    """Pages, issues and a Lighthouse row as the worker would have saved them."""
    org = s.org_id
    ids = {name: str(uuid.uuid4()) for name in ("home", "about", "gone")}
    s.sql("UPDATE audits SET status = 'done', progress = 100, score = 82.5 WHERE id = %s", audit_id)
    for name, url, status in (
        ("home", "https://example.com/", 200),
        ("about", "https://example.com/about", 200),
        ("gone", "https://example.com/gone", 404),
    ):
        key = f"org/{org}/pages/{ids[name]}.html.gz" if name == "home" else None
        s.sql(
            "INSERT INTO audit_pages (id, org_id, audit_id, url, status_code, is_html, title, "
            "html_s3_key) VALUES (%s, %s, %s, %s, %s, true, %s, %s)",
            ids[name], org, audit_id, url, status, name.title(), key,
        )  # fmt: skip
    for page, code, severity in (
        ("gone", "page_4xx", "error"),
        ("home", "broken_internal_link", "error"),
        ("home", "missing_h1", "warning"),
        ("about", "missing_h1", "warning"),
        ("about", "thin_content", "notice"),
    ):
        s.sql(
            "INSERT INTO audit_issues (id, org_id, audit_id, page_id, code, severity, detail) "
            "VALUES (%s, %s, %s, %s, %s, %s, '{}')",
            str(uuid.uuid4()), org, audit_id, ids[page], code, severity,
        )  # fmt: skip
    s.sql(
        "INSERT INTO audit_lighthouse (id, org_id, audit_id, page_id, url, performance, seo, "
        "cost_usd, data_s3_key) VALUES (%s, %s, %s, %s, 'https://example.com/', 91, 100, 0.005, "
        "'org/x/lh.json.gz')",
        str(uuid.uuid4()), org, audit_id, ids["home"],
    )  # fmt: skip
    return ids


async def test_issue_summary_issues_pages_and_files(audit_setup) -> None:
    s = audit_setup
    audit_id = (await start(s)).json()["id"]
    ids = seed_results(s, audit_id, s.storage)
    h = s.owner.headers

    summary = (await s.api.get(f"/api/audits/{audit_id}/issue-summary", headers=h)).json()
    assert [(i["code"], i["count"]) for i in summary] == [
        ("broken_internal_link", 1),
        ("page_4xx", 1),
        ("missing_h1", 2),
        ("thin_content", 1),
    ]
    assert summary[0]["severity"] == "error" and summary[0]["fix"]

    issues = await s.api.get(f"/api/audits/{audit_id}/issues?code=missing_h1&limit=1", headers=h)
    body = issues.json()
    assert len(body["items"]) == 1 and body["next_cursor"]
    rest = await s.api.get(
        f"/api/audits/{audit_id}/issues?code=missing_h1&cursor={body['next_cursor']}", headers=h
    )
    urls = {body["items"][0]["page_url"], rest.json()["items"][0]["page_url"]}
    assert urls == {"https://example.com/", "https://example.com/about"}
    errors = (await s.api.get(f"/api/audits/{audit_id}/issues?severity=error", headers=h)).json()
    assert {i["code"] for i in errors["items"]} == {"page_4xx", "broken_internal_link"}

    pages = (await s.api.get(f"/api/audits/{audit_id}/pages?limit=2", headers=h)).json()
    assert [(p["url"], p["issue_count"]) for p in pages["items"]] == [
        ("https://example.com/", 2),
        ("https://example.com/about", 2),
    ]
    more = await s.api.get(f"/api/audits/{audit_id}/pages?cursor={pages['next_cursor']}", headers=h)
    assert [p["url"] for p in more.json()["items"]] == ["https://example.com/gone"]
    thin = await s.api.get(f"/api/audits/{audit_id}/pages?issue_code=thin_content", headers=h)
    assert [p["url"] for p in thin.json()["items"]] == ["https://example.com/about"]

    home = (await s.api.get(f"/api/audits/{audit_id}/pages/{ids['home']}", headers=h)).json()
    assert {i["code"] for i in home["issues"]} == {"broken_internal_link", "missing_h1"}
    assert home["lighthouse"]["performance"] == 91 and home["lighthouse"]["has_report"]
    assert home["has_html"] is True

    html = await s.api.get(f"/api/audits/{audit_id}/pages/{ids['home']}/files/html", headers=h)
    assert html.status_code == 200 and html.json()["expires_in"] == 300
    assert f"org/{s.org_id}/" in html.json()["url"]
    none = await s.api.get(f"/api/audits/{audit_id}/pages/{ids['about']}/files/html", headers=h)
    assert none.status_code == 404 and none.json()["error"]["code"] == "not_stored"

    lighthouse = (await s.api.get(f"/api/audits/{audit_id}/lighthouse", headers=h)).json()
    assert [(r["performance"], D(r["cost_usd"])) for r in lighthouse] == [(91, D("0.005"))]

    # A page id from this audit under a different audit id is not found.
    other = str(uuid.uuid4())
    assert (
        await s.api.get(f"/api/audits/{other}/pages/{ids['home']}", headers=h)
    ).status_code == 404


async def test_files_need_storage(audit_setup) -> None:
    s = audit_setup
    audit_id = (await start(s)).json()["id"]
    ids = seed_results(s, audit_id, s.storage)
    s.app.dependency_overrides[get_file_storage] = lambda: None
    res = await s.api.get(
        f"/api/audits/{audit_id}/pages/{ids['home']}/files/html", headers=s.owner.headers
    )
    assert res.status_code == 404
