"""M5 audit job: crawl a fake site, save pages and links, find issues, resume, cancel."""

import json
import uuid
from decimal import Decimal

import httpx
import pytest

from core.audit import job
from core.audit.fetch import SafeFetcher
from core.audit.url_policy import UrlPolicy
from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.provider import DataForSeoProvider
from core.storage import MemoryStorage

from .test_rank_checks import run_sql

PUBLIC_IPS = {
    "example.com": ["93.184.215.14"],
    "www.example.com": ["93.184.215.14"],
    "other.test": ["8.8.4.4"],
    "elsewhere.test": ["8.8.8.8"],
    "intranet.test": ["10.1.2.3"],
}


def page(title: str, *links: str, words: int = 250, description: bool = True) -> str:
    body = " ".join(["word"] * words)
    anchors = "".join(f'<a href="{href}">link</a>' for href in links)
    meta = f'<meta name="description" content="About {title}.">' if description else ""
    return (
        f"<html><head><title>{title} - a page title</title>{meta}</head>"
        f"<body><h1>{title}</h1><p>{body}</p>{anchors}</body></html>"
    )


class FakeSite:
    """Answers by Host header and path. Values: html str, int status, or httpx.Response."""

    def __init__(self, routes: dict[str, object]) -> None:
        self.routes = routes
        self.requests: list[str] = []
        self.on_request = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        key = request.headers["host"] + request.url.raw_path.decode()
        self.requests.append(f"{request.method} {key}")
        if self.on_request:
            self.on_request(key)
        answer = self.routes.get(key)
        if answer is None:
            return httpx.Response(404, html="<html><body>Not found</body></html>")
        if isinstance(answer, httpx.Response):
            return answer
        if isinstance(answer, int):
            return httpx.Response(answer, text="status")
        return httpx.Response(200, html=str(answer))

    def page_requests(self) -> list[str]:
        return [r for r in self.requests if not r.endswith(("robots.txt", ".xml"))]


def redirect(to: str) -> httpx.Response:
    return httpx.Response(301, headers={"location": to})


SITEMAP = """<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://example.com/</loc></url><url><loc>https://example.com/a</loc></url>
<url><loc>https://example.com/orphan</loc></url></urlset>"""


def standard_site() -> FakeSite:
    return FakeSite(
        {
            "example.com/robots.txt": httpx.Response(
                200, text="User-agent: *\nDisallow: /private\nSitemap: https://example.com/sm.xml"
            ),
            "example.com/sm.xml": httpx.Response(
                200, text=SITEMAP, headers={"content-type": "application/xml"}
            ),
            "example.com/": page(
                "Home",
                "/a",
                "/b",
                "/broken",
                "/chain1",
                "/private/x",
                "https://other.test/gone",
                "https://other.test/fine",
                "mailto:hi@example.com",
            ),
            "example.com/a": page("Page A", "/", "/b"),
            "example.com/b": page("Page B", "/", words=50, description=False),
            "example.com/broken": 404,
            "example.com/chain1": redirect("/chain2"),
            "example.com/chain2": redirect("/chain3"),
            "example.com/chain3": redirect("/a"),
            "example.com/orphan": page("Orphan", "/"),
            "other.test/gone": 404,
            "other.test/fine": page("Elsewhere"),
        }
    )


class AuditEnv:
    def __init__(self, usage_env, site: FakeSite, storage=None, provider_factory=None) -> None:
        self.u = usage_env
        self.site = site
        self.fetcher_timeouts: list[float] = []
        self.project_id = uuid.uuid4()
        run_sql(
            usage_env.db,
            "INSERT INTO projects (id, org_id, name, domain, country_code, language_code) "
            "VALUES (%s, %s, 'Shop', 'example.com', 'IN', 'en')",
            self.project_id,
            usage_env.org_id,
        )

        async def resolve(host: str, port: int) -> list[str]:
            if host not in PUBLIC_IPS:
                raise OSError("no such host")
            return PUBLIC_IPS[host]

        def fetcher(max_bytes: int = 5 * 1024 * 1024, timeout: float = 15.0) -> SafeFetcher:
            self.fetcher_timeouts.append(timeout)
            return SafeFetcher(
                "DhronaSEOBot/1.0",
                UrlPolicy(resolve),
                transport=httpx.MockTransport(site.handler),
                timeout=timeout,
                max_bytes=max_bytes,
            )

        self.deps = job.AuditDeps(
            sessionmaker=usage_env.sessionmaker,
            settings=usage_env.settings,
            fetcher_factory=fetcher,
            provider_factory=provider_factory,
            storage=storage,
            request_interval=0,
        )

    def create(self, start_url="https://example.com/", max_pages=50, lighthouse=0) -> uuid.UUID:
        audit_id = uuid.uuid4()
        run_sql(
            self.u.db,
            "INSERT INTO audits (id, org_id, project_id, start_url, max_pages, lighthouse_pages, "
            "status, created_by) VALUES (%s, %s, %s, %s, %s, %s, 'queued', %s)",
            audit_id,
            self.u.org_id,
            self.project_id,
            start_url,
            max_pages,
            lighthouse,
            self.u.owner_id,
        )
        return audit_id

    async def run(self, audit_id: uuid.UUID) -> dict:
        await job.run_audit(self.deps, audit_id)
        return self.audit(audit_id)

    def audit(self, audit_id: uuid.UUID) -> dict:
        cols = (
            "status, error, pages_crawled, hit_page_limit, score, errors, warnings, notices, "
            "progress, cost_usd"
        )
        row = run_sql(self.u.db, f"SELECT {cols} FROM audits WHERE id = %s", audit_id)[0]
        return dict(zip(cols.split(", "), row, strict=True))

    def pages(self, audit_id) -> dict[str, tuple]:
        rows = run_sql(
            self.u.db,
            "SELECT url, status_code, blocked_by_robots, in_sitemap, inbound_links, redirects "
            "FROM audit_pages WHERE audit_id = %s",
            audit_id,
        )
        return {r[0].replace("https://example.com", ""): r[1:] for r in rows}

    def issues(self, audit_id) -> set[tuple[str, str]]:
        rows = run_sql(
            self.u.db,
            "SELECT i.code, coalesce(p.url, '') FROM audit_issues i "
            "LEFT JOIN audit_pages p ON p.id = i.page_id WHERE i.audit_id = %s",
            audit_id,
        )
        return {(code, url.replace("https://example.com", "")) for code, url in rows}


@pytest.fixture
def sent_emails(monkeypatch) -> list:
    sent: list = []

    async def fake_send(message, settings=None, client=None) -> bool:
        sent.append(message)
        return True

    monkeypatch.setattr(job, "send_email", fake_send)
    return sent


async def test_full_audit_of_a_small_site(usage_env, sent_emails) -> None:
    env = AuditEnv(usage_env, standard_site(), storage=MemoryStorage())
    audit_id = env.create()
    audit = await env.run(audit_id)
    assert audit["status"] == "done" and audit["progress"] == 100 and audit["error"] is None
    assert not audit["hit_page_limit"]

    pages = env.pages(audit_id)
    assert set(pages) == {"/", "/a", "/b", "/broken", "/chain1", "/private/x", "/orphan"}
    assert pages["/broken"][0] == 404
    assert pages["/private/x"][1] is True and pages["/private/x"][0] is None  # never fetched
    assert pages["/chain1"][0] == 301 and len(pages["/chain1"][4]) == 3
    assert pages["/orphan"][2] is True and pages["/orphan"][3] == 0
    assert pages["/a"][3] == 1  # linked from home (b links only to /)
    assert "GET example.com/private/x" not in env.site.requests

    issues = env.issues(audit_id)
    expected = {
        ("page_4xx", "/broken"),
        ("broken_internal_link", "/"),
        ("redirect_chain", "/chain1"),
        ("robots_blocked", "/private/x"),
        ("orphan_page", "/orphan"),
        ("thin_content", "/b"),
        ("missing_meta_description", "/b"),
        ("broken_external_link", "/"),
        ("missing_canonical", "/a"),
    }
    assert expected <= issues, expected - issues
    assert ("broken_external_link", "/") in issues  # other.test/gone; other.test/fine is fine
    errors = sum(1 for code, _ in issues if code in ("page_4xx", "broken_internal_link"))
    assert audit["errors"] >= errors and 0 <= audit["score"] < 100
    assert audit["pages_crawled"] == 6  # robots-blocked URLs are not counted

    # HTML of every analysed page is stored under the org's prefix.
    keys = list(env.deps.storage.files)
    assert keys and all(
        k.startswith(f"org/{usage_env.org_id}/project/{env.project_id}/") for k in keys
    )
    assert len(sent_emails) == 1 and "example.com" in sent_emails[0].subject


async def test_a_failing_email_does_not_fail_the_audit(usage_env, monkeypatch) -> None:
    calls: list = []

    async def broken_send(message, settings=None, client=None) -> bool:
        calls.append(message)
        raise ConnectionError("mail server down")

    monkeypatch.setattr(job, "send_email", broken_send)
    env = AuditEnv(usage_env, standard_site())
    audit = await env.run(env.create())
    assert len(calls) == 1
    assert audit["status"] == "done" and audit["error"] is None


async def test_page_limit_stops_the_crawl_and_skips_orphan_checks(usage_env, sent_emails) -> None:
    routes: dict[str, object] = {
        f"example.com/p{i}": page(f"P{i}", f"/p{i + 1}") for i in range(20)
    }
    routes["example.com/"] = page("Home", "/p0")
    routes["example.com/sm.xml"] = httpx.Response(200, text=SITEMAP)
    routes["example.com/robots.txt"] = httpx.Response(
        200, text="Sitemap: https://example.com/sm.xml"
    )
    env = AuditEnv(usage_env, FakeSite(routes))
    audit_id = env.create(max_pages=5)
    audit = await env.run(audit_id)
    assert audit["status"] == "done" and audit["hit_page_limit"]
    assert audit["pages_crawled"] == 5
    assert not any(code == "orphan_page" for code, _ in env.issues(audit_id))


async def test_redirects_count_toward_the_page_limit(usage_env, sent_emails) -> None:
    # Every link redirects, so each fetch would add two rows: never more than max_pages.
    routes: dict[str, object] = {"example.com/": page("Home", *[f"/old{i}" for i in range(10)])}
    for i in range(10):
        routes[f"example.com/old{i}"] = redirect(f"/new{i}")
        routes[f"example.com/new{i}"] = page(f"New {i}")
    env = AuditEnv(usage_env, FakeSite(routes))
    audit_id = env.create(max_pages=6)
    audit = await env.run(audit_id)
    assert audit["status"] == "done" and audit["hit_page_limit"]
    assert len(env.pages(audit_id)) == audit["pages_crawled"] <= 6


async def test_external_links_use_a_short_timeout(usage_env, sent_emails) -> None:
    env = AuditEnv(usage_env, standard_site())
    await env.run(env.create())
    assert job.EXTERNAL_TIMEOUT in env.fetcher_timeouts


async def test_every_fetched_page_is_saved(usage_env, sent_emails) -> None:
    # Regression: a page analysed while another worker saved the buffer was lost.
    routes: dict[str, object] = {
        f"example.com/p{i}": page(f"P{i}", "/", f"/p{(i * 7 + 1) % 300}", f"/p{(i * 13 + 3) % 300}")
        for i in range(300)
    }
    routes["example.com/"] = page("Home", *[f"/p{i}" for i in range(0, 300, 5)])
    site = FakeSite(routes)
    env = AuditEnv(usage_env, site)
    audit_id = env.create(max_pages=300)
    audit = await env.run(audit_id)
    fetched = {r.split(" ", 1)[1].removeprefix("example.com") for r in site.page_requests()}
    assert len(fetched) == 300 and set(env.pages(audit_id)) == fetched
    assert audit["pages_crawled"] == 300


async def test_a_second_run_resumes_without_fetching_saved_pages_again(
    usage_env, sent_emails
) -> None:
    env = AuditEnv(usage_env, standard_site())
    audit_id = env.create()
    await env.run(audit_id)
    before = env.pages(audit_id)
    env.site.requests.clear()
    # As if the worker died after saving: Arq runs the job again.
    run_sql(usage_env.db, "UPDATE audits SET status = 'running' WHERE id = %s", audit_id)
    audit = await env.run(audit_id)
    assert audit["status"] == "done"
    assert env.pages(audit_id) == before
    fetched_pages = [r for r in env.site.page_requests() if "other.test" not in r]
    assert fetched_pages == ["GET example.com/"]  # only the start URL, to anchor the site


async def test_cancel_stops_the_crawl(usage_env, sent_emails) -> None:
    # Wide, not a chain: the crawl stops at depth 10.
    routes: dict[str, object] = {f"example.com/p{i}": page(f"P{i}", "/") for i in range(100)}
    routes["example.com/"] = page("Home", *[f"/p{i}" for i in range(100)])
    site = FakeSite(routes)
    env = AuditEnv(usage_env, site)
    audit_id = env.create(max_pages=200)

    def cancel_after_some(key: str) -> None:
        if key == "example.com/p30":
            run_sql(usage_env.db, "UPDATE audits SET status = 'cancelled' WHERE id = %s", audit_id)

    site.on_request = cancel_after_some
    audit = await env.run(audit_id)
    assert audit["status"] == "cancelled"
    assert len(site.page_requests()) < 60
    assert sent_emails == []


@pytest.mark.parametrize(
    ("routes", "start", "message"),
    [
        ({"example.com/": 403}, "https://example.com/", "blocks crawlers"),
        (
            {"example.com/": redirect("https://elsewhere.test/")},
            "https://example.com/",
            "another site",
        ),
        ({}, "https://intranet.test/", "cannot be crawled"),
        ({}, "http://example.com:8080/", "cannot be crawled"),
        ({}, "https://nowhere.test/", "cannot be crawled"),
    ],
)
async def test_start_url_problems_fail_the_audit(
    usage_env, sent_emails, routes, start, message
) -> None:
    env = AuditEnv(usage_env, FakeSite(routes))
    audit = await env.run(env.create(start_url=start))
    assert audit["status"] == "failed" and message in audit["error"], audit["error"]


async def test_site_that_starts_refusing_us(usage_env, sent_emails) -> None:
    routes: dict[str, object] = {f"example.com/p{i}": 429 for i in range(20)}
    routes["example.com/"] = page("Home", *[f"/p{i}" for i in range(20)])
    env = AuditEnv(usage_env, FakeSite(routes))
    audit_id = env.create()
    audit = await env.run(audit_id)
    assert audit["status"] == "done" and "refusing" in audit["error"]
    assert ("crawler_blocked", "") in env.issues(audit_id)
    assert audit["pages_crawled"] < 20


async def test_only_queued_or_running_audits_run(usage_env, sent_emails) -> None:
    env = AuditEnv(usage_env, standard_site())
    audit_id = env.create()
    run_sql(usage_env.db, "UPDATE audits SET status = 'cancelled' WHERE id = %s", audit_id)
    assert (await env.run(audit_id))["status"] == "cancelled"
    assert env.site.requests == []


async def test_sweeper_fails_stale_audits(usage_env) -> None:
    env = AuditEnv(usage_env, standard_site())
    stale, fresh, never = env.create(), uuid.uuid4(), uuid.uuid4()
    run_sql(
        usage_env.db,
        "UPDATE audits SET status = 'running', last_progress_at = now() - interval '31 minutes' "
        "WHERE id = %s",
        stale,
    )
    # One active audit per project: the others go on their own projects.
    for audit_id, status, age in ((fresh, "running", "1 minute"), (never, "queued", "2 hours")):
        other = AuditEnv(usage_env, standard_site())
        run_sql(
            usage_env.db,
            "INSERT INTO audits (id, org_id, project_id, start_url, max_pages, status, "
            f"created_at, last_progress_at) VALUES (%s, %s, %s, 'https://example.com/', 10, "
            f"'{status}', now() - interval '{age}', now() - interval '{age}')",
            audit_id,
            usage_env.org_id,
            other.project_id,
        )
    assert await job.sweep_stale_audits(usage_env.sessionmaker) == 2
    status = dict(run_sql(usage_env.db, "SELECT id, status FROM audits"))
    assert (status[stale], status[fresh], status[never]) == ("failed", "running", "failed")


def lighthouse_body(performance: float = 0.91) -> dict:
    report = {
        "categories": {
            "performance": {"score": performance},
            "seo": {"score": 1},
            "accessibility": {"score": 0.876},
            "best-practices": {"score": None},
        }
    }
    task = {
        "id": "lh",
        "status_code": 20000,
        "status_message": "Ok.",
        "cost": 0.005,
        "result": [report],
    }
    return {"status_code": 20000, "status_message": "Ok.", "cost": 0.005, "tasks": [task]}


async def test_lighthouse_is_metered_and_never_paid_twice(usage_env, sent_emails) -> None:
    calls: list[dict] = []

    def dataforseo(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content)[0])
        return httpx.Response(200, json=lighthouse_body())

    def provider(ctx):
        client = DataForSeoClient(usage_env.settings, transport=httpx.MockTransport(dataforseo))
        return DataForSeoProvider(client, usage_env.meter(), ctx)

    storage = MemoryStorage()
    env = AuditEnv(usage_env, standard_site(), storage=storage, provider_factory=provider)
    audit_id = env.create(lighthouse=2)
    audit = await env.run(audit_id)
    assert audit["status"] == "done" and Decimal(audit["cost_usd"]) == Decimal("0.01")
    assert [c["url"] for c in calls] == ["https://example.com/", "https://example.com/a"]
    scores = run_sql(
        usage_env.db,
        "SELECT performance, seo, accessibility, best_practices, data_s3_key IS NOT NULL "
        "FROM audit_lighthouse WHERE audit_id = %s",
        audit_id,
    )
    assert scores[0] == (91, 100, 88, None, True)
    events = run_sql(
        usage_env.db,
        "SELECT feature, actual_usd, status FROM usage_events WHERE org_id = %s",
        usage_env.org_id,
    )
    assert events == [("site_audit", Decimal("0.005"), "settled")] * 2

    run_sql(usage_env.db, "UPDATE audits SET status = 'running' WHERE id = %s", audit_id)
    await env.run(audit_id)
    assert len(calls) == 2  # already scored: no second charge


async def test_lighthouse_stops_at_the_budget(usage_env, sent_emails) -> None:
    calls: list = []

    def provider(ctx):
        transport = httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(500))
        client = DataForSeoClient(usage_env.settings, transport=transport)
        return DataForSeoProvider(client, usage_env.meter(), ctx)

    usage_env.set_budget("0")
    env = AuditEnv(usage_env, standard_site(), provider_factory=provider)
    audit_id = env.create(lighthouse=3)
    audit = await env.run(audit_id)
    assert audit["status"] == "done" and calls == []
    errors = run_sql(
        usage_env.db, "SELECT error FROM audit_lighthouse WHERE audit_id = %s", audit_id
    )
    assert len(errors) == 1 and "budget" in errors[0][0].lower()


def test_external_broken_rules() -> None:
    assert job.external_broken(404, None) and job.external_broken(410, None)
    assert job.external_broken(503, None)
    assert job.external_broken(None, "blocked: could not resolve gone.test")
    assert not job.external_broken(403, None) and not job.external_broken(429, None)
    assert not job.external_broken(999, None)  # LinkedIn's answer to bots
    assert not job.external_broken(None, "timeout")
    assert not job.external_broken(None, "blocked: private and internal addresses are not crawled")
