"""M4 rank checks: submit, collect, second reads, results, schedule (core.rank.checks).

DataForSEO is a fake that answers task_post and task_get like the real API
(shapes from the docs and OpenSEO's recorded responses; checked live in M4).
"""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import psycopg
import pytest

from core.providers.base import SerpItem
from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.provider import DataForSeoProvider
from core.providers.errors import BudgetExceeded
from core.rank import checks

D = Decimal
PER_TASK = D("0.0021")  # top 30 with resolve_poisoned_results


def organic(rank: int, domain: str, url: str | None = None) -> dict:
    return {
        "type": "organic",
        "rank_group": rank,
        "rank_absolute": rank + 2,  # ads and boxes above push the absolute rank down
        "domain": domain,
        "url": url or f"https://{domain}/page-{rank}",
        "breadcrumb": f"https://{domain} › page",
    }


def serp_page(*items: dict, status: int = 20000, message: str = "Ok.") -> dict:
    result = [{"keyword": "x", "type": "organic", "items_count": len(items), "items": list(items)}]
    return {
        "status_code": 20000,
        "status_message": "Ok.",
        "cost": 0,
        "tasks": [
            {
                "id": "ignored",
                "status_code": status,
                "status_message": message,
                "cost": 0,
                "result": result if status == 20000 else None,
            }
        ],
    }


IN_QUEUE = serp_page(status=40602, message="Task In Queue.")


class FakeSerp:
    """task_post accepts every task (ids t1, t2, ...); task_get answers from `pages`."""

    def __init__(self) -> None:
        self.posts: list[list[dict]] = []
        self.pages: dict[str, list[dict]] = {}  # keyword -> answers, one per read
        self.by_task: dict[str, str] = {}  # task id -> keyword
        self.reads: dict[str, int] = {}
        self.reject: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/task_post"):
            tasks = json.loads(request.content)
            self.posts.append(tasks)
            entries = []
            for t in tasks:
                if t["keyword"] in self.reject:
                    entries.append(
                        {"id": "x", "status_code": 40501, "status_message": "Invalid Field",
                         "cost": 0, "data": {"tag": t["tag"]}}
                    )  # fmt: skip
                    continue
                task_id = f"t{len(self.by_task) + 1}"
                self.by_task[task_id] = t["keyword"]
                entries.append(
                    {"id": task_id, "status_code": 20100, "status_message": "Task Created.",
                     "cost": float(PER_TASK), "data": {"tag": t["tag"]}}
                )  # fmt: skip
            cost = sum(e["cost"] for e in entries)
            body = {"status_code": 20000, "status_message": "Ok.", "cost": cost, "tasks": entries}
            return httpx.Response(200, json=body)
        task_id = path.rsplit("/", 1)[-1]
        keyword = self.by_task[task_id]
        answers = self.pages.get(keyword, [IN_QUEUE])
        n = self.reads.get(task_id, 0)
        self.reads[task_id] = n + 1
        return httpx.Response(200, json=answers[min(n, len(answers) - 1)])

    def posted_keywords(self) -> list[str]:
        return [t["keyword"] for post in self.posts for t in post]


class Env:
    def __init__(self, usage_env, fake: FakeSerp, project_id: uuid.UUID) -> None:
        self.u, self.fake, self.project_id = usage_env, fake, project_id

    def factory(self):
        def build(ctx):
            client = DataForSeoClient(
                self.u.settings, transport=httpx.MockTransport(self.fake.handler), backoff_seconds=0
            )
            return DataForSeoProvider(client, self.u.meter(), ctx)

        return build

    async def start(self) -> uuid.UUID:
        return await checks.start_check(
            self.u.sessionmaker, self.u.meter(), self.factory(), self.project_id, "manual"
        )

    async def collect(self, now: datetime | None = None) -> dict[str, int]:
        return await checks.collect(self.u.sessionmaker, self.factory(), now=now)

    def sql(self, query: str, *params) -> list[tuple]:
        return run_sql(self.u.db, query, *params)

    def positions(self) -> dict[str, int | None]:
        rows = self.sql(
            "SELECT k.keyword, r.position FROM rank_results r "
            "JOIN tracked_keywords k ON k.id = r.tracked_keyword_id ORDER BY r.checked_at"
        )
        return dict(rows)

    def batch(self) -> tuple:
        return self.sql(
            "SELECT status, cost_usd, keyword_count, depth, error FROM rank_check_batches "
            "ORDER BY submitted_at DESC LIMIT 1"
        )[0]


def run_sql(db: str, query: str, *params) -> list[tuple]:
    with psycopg.connect(db, autocommit=True) as conn:
        cur = conn.execute(query, params)
        return cur.fetchall() if cur.description else []


def add_project(
    usage_env, domain: str = "example.com", keywords=(("shoes", "desktop"),)
) -> uuid.UUID:
    project_id = uuid.uuid4()
    with psycopg.connect(usage_env.db, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO projects (id, org_id, name, domain, country_code, language_code) "
            "VALUES (%s, %s, 'Shop', %s, 'IN', 'en')",
            (project_id, usage_env.org_id, domain),
        )
        for keyword, device in keywords:
            conn.execute(
                "INSERT INTO tracked_keywords (id, org_id, project_id, keyword, country_code, "
                "language_code, device) VALUES (%s, %s, %s, %s, 'IN', 'en', %s)",
                (uuid.uuid4(), usage_env.org_id, project_id, keyword, device),
            )
    return project_id


@pytest.fixture
def env(usage_env) -> Env:
    keywords = (
        ("running shoes", "desktop"),
        ("trail shoes", "desktop"),
        ("running shoes", "mobile"),
    )
    return Env(usage_env, FakeSerp(), add_project(usage_env, "www.example.com", keywords))


# ---------------------------------------------------------------- matching


@pytest.mark.parametrize(
    ("domain", "expected"),
    [
        ("example.com", 3),
        ("www.example.com", 3),
        ("blog.example.com", 3),  # subdomains count
        ("notexample.com", None),  # a different site that ends in the name
        ("example.com.evil.io", None),
    ],
)
def test_position_matches_domain_www_and_subdomains(domain, expected) -> None:
    items = [
        SerpItem(type="paid", rank_group=1, domain="example.com"),  # ads never count
        SerpItem(type="organic", rank_group=1, domain="other.com"),
        SerpItem(type="organic", rank_group=3, domain=domain, url="https://x/y"),
    ]
    position, _ = checks.match_position(items, "www.example.com")
    assert position == expected


# ---------------------------------------------------------------- submit


async def test_check_posts_one_task_per_keyword_and_device(env) -> None:
    await env.start()
    # Desktop and mobile are separate POSTs (grouped by market and device).
    assert len(env.fake.posts) == 2
    sent = env.fake.posts[0][0]
    assert sent["location_code"] == 2356 and sent["language_code"] == "en"
    assert sent["depth"] == 30 and sent["resolve_poisoned_results"] is True
    assert sorted(env.fake.posted_keywords()) == ["running shoes", "running shoes", "trail shoes"]
    assert env.batch()[:4] == ("running", 3 * PER_TASK, 3, 30)
    events = env.sql("SELECT feature, status, estimated_usd, actual_usd FROM usage_events")
    assert sorted(events) == sorted(
        [
            ("rank_tracking", "settled", 2 * PER_TASK, 2 * PER_TASK),
            ("rank_tracking", "settled", PER_TASK, PER_TASK),
        ]
    )
    assert env.sql("SELECT count(*) FROM rank_check_tasks WHERE status = 'queued'") == [(3,)]


async def test_only_one_check_runs_per_project(env) -> None:
    await env.start()
    with pytest.raises(checks.RankCheckError) as err:
        await env.start()
    assert err.value.code == "rank_check_running"
    assert len(env.fake.posts) == 2  # nothing more was posted


async def test_over_budget_check_is_refused_before_posting(env) -> None:
    env.u.set_budget("0")  # three keywords need $0.0063
    with pytest.raises(BudgetExceeded):
        await env.start()
    assert env.fake.posts == []
    assert env.batch()[0] == "failed"
    assert env.sql("SELECT count(*) FROM usage_events") == [(0,)]


async def test_project_without_keywords_is_refused(usage_env) -> None:
    project_id = add_project(usage_env, keywords=())
    e = Env(usage_env, FakeSerp(), project_id)
    with pytest.raises(checks.RankCheckError) as err:
        await e.start()
    assert err.value.code == "no_keywords"


async def test_rejected_task_is_recorded_as_failed(env) -> None:
    env.fake.reject.add("trail shoes")
    await env.start()
    rows = env.sql("SELECT status, error FROM rank_check_tasks WHERE error IS NOT NULL")
    assert rows == [("failed", "40501: Invalid Field")]


# ---------------------------------------------------------------- collect


async def test_collect_stores_positions_and_closes_the_batch(env) -> None:
    env.fake.pages = {
        "running shoes": [serp_page(organic(1, "other.com"), organic(4, "www.example.com"))],
        "trail shoes": [serp_page(organic(1, "other.com"))],  # not in the top 30
    }
    await env.start()
    stats = await env.collect()
    assert stats["collected"] == 3 and stats["retried"] == 0
    rows = env.sql(
        "SELECT k.keyword, k.device, r.position, r.url, r.depth FROM rank_results r "
        "JOIN tracked_keywords k ON k.id = r.tracked_keyword_id ORDER BY k.keyword, k.device"
    )
    assert rows == [
        ("running shoes", "desktop", 4, "https://www.example.com/page-4", 30),
        ("running shoes", "mobile", 4, "https://www.example.com/page-4", 30),
        ("trail shoes", "desktop", None, None, 30),
    ]
    status, *_ = env.batch()
    assert status == "done"


async def test_pending_tasks_wait_then_time_out(env) -> None:
    await env.start()  # the fake answers "Task In Queue" for everything
    assert (await env.collect())["pending"] == 3
    assert env.batch()[0] == "running"
    later = datetime.now(UTC) + timedelta(hours=4)
    stats = await env.collect(now=later)
    assert stats["failed"] == 3 and stats["retried"] == 0  # timed out: not posted again
    assert env.positions() == {}
    assert env.batch()[0] == "failed"


async def test_google_redirect_results_count_for_the_real_site(env) -> None:
    goto = {
        "type": "organic",
        "rank_group": 2,
        "rank_absolute": 2,
        "domain": "google.com",
        "url": "https://www.google.com/goto?url=abc",
        "breadcrumb": "https://www.example.com › shoes",
    }
    env.fake.pages = {"running shoes": [serp_page(organic(1, "other.com"), goto)]}
    await env.start()
    await env.collect()
    assert env.positions()["running shoes"] == 2


async def test_failed_task_is_read_again_at_most_twice(env) -> None:
    failed = serp_page(status=50000, message="Internal Error.")
    env.fake.pages = {"trail shoes": [failed]}  # every read fails
    await env.start()
    for _ in range(4):
        await env.collect()
    attempts = env.sql(
        "SELECT t.attempt FROM rank_check_tasks t JOIN tracked_keywords k "
        "ON k.id = t.tracked_keyword_id WHERE k.keyword = 'trail shoes' ORDER BY t.attempt"
    )
    assert attempts == [(1,), (2,), (3,)]  # first read + 2 retries, then stop
    assert "trail shoes" not in env.positions()


async def test_suspect_miss_gets_a_second_read_and_the_best_wins(env) -> None:
    found = serp_page(organic(6, "example.com"))
    missing = serp_page(organic(1, "other.com"))
    # First check: ranks 6. Second check: first read misses, second read finds 7.
    env.fake.pages = {"trail shoes": [found], "running shoes": [missing]}
    await env.start()
    await env.collect()
    env.sql("UPDATE rank_check_batches SET submitted_at = now() - interval '1 day'")

    env.fake.pages = {"trail shoes": [missing], "running shoes": [missing]}
    await env.start()
    await env.collect()  # trail shoes missed after ranking: read again
    assert env.batch()[0] == "running"
    reposted = env.fake.posts[-1]
    assert [t["keyword"] for t in reposted] == ["trail shoes"]
    env.fake.pages["trail shoes"] = [serp_page(organic(7, "example.com"))]
    await env.collect()
    latest = env.sql(
        "SELECT r.position FROM rank_results r "
        "JOIN tracked_keywords k ON k.id = r.tracked_keyword_id "
        "WHERE k.keyword = 'trail shoes' ORDER BY r.checked_at DESC LIMIT 1"
    )
    assert latest == [(7,)]
    # running shoes never ranked, so its miss was trusted (no second read).
    assert env.sql(
        "SELECT count(*) FROM rank_check_tasks t "
        "JOIN tracked_keywords k ON k.id = t.tracked_keyword_id "
        "WHERE k.keyword = 'running shoes' AND t.attempt = 2"
    ) == [(0,)]


# ---------------------------------------------------------------- daily schedule


async def test_daily_schedule_checks_each_project_once(usage_env) -> None:
    fake = FakeSerp()
    first = add_project(usage_env, "a.example.com")
    recent = add_project(usage_env, "b.example.com")
    add_project(usage_env, "c.example.com", keywords=())  # nothing to check
    archived = add_project(usage_env, "d.example.com")
    run_sql(usage_env.db, "UPDATE projects SET archived_at = now() WHERE id = %s", archived)
    e = Env(usage_env, fake, recent)
    await e.start()  # "check now" earlier today
    fake.posts.clear()

    stats = await checks.run_daily_checks(usage_env.sessionmaker, usage_env.meter(), e.factory())
    assert stats == {"started": 1, "skipped": 0, "failed": 0}
    assert len(fake.posts) == 1
    trigger = usage_env.query("SELECT trigger FROM rank_check_batches WHERE project_id = %s", first)
    assert trigger == [("scheduled",)]


async def test_daily_schedule_skips_over_budget_projects(usage_env) -> None:
    fake = FakeSerp()
    add_project(usage_env)
    usage_env.set_budget("0")
    e = Env(usage_env, fake, uuid.uuid4())
    stats = await checks.run_daily_checks(usage_env.sessionmaker, usage_env.meter(), e.factory())
    assert stats == {"started": 0, "skipped": 1, "failed": 0}
    assert fake.posts == []
