"""M3 API: keyword research, domain overview and tracked keywords.

DataForSEO is never called: a fake serves recorded fixtures, and any request the
fake was not given fails the test (so "no call was made" is checked for free).
"""

from decimal import Decimal

import httpx
import psycopg
import pytest

from app.providers import get_dataforseo_factory, get_meter
from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.provider import DataForSeoProvider

from .conftest import make_test_settings
from .test_dataforseo import FakeDataForSeo, fixture
from .test_orgs import create_org

D = Decimal
PROJECT = {"name": "Shop", "domain": "www.example.com", "country_code": "IN", "language_code": "en"}


class Setup:
    def __init__(self, api, app, db, owner, org_id: str, project_id: str) -> None:
        self.api, self.app, self.db = api, app, db
        self.owner, self.org_id, self.project_id = owner, org_id, project_id

    def fake(self, *responses: object) -> FakeDataForSeo:
        """Serve these DataForSEO responses, in order, to the app's provider."""
        fake = FakeDataForSeo(*responses)
        settings = make_test_settings(self.db)

        def factory():
            def build(ctx):
                client = DataForSeoClient(
                    settings, transport=httpx.MockTransport(fake.handler), backoff_seconds=0
                )
                return DataForSeoProvider(client, get_meter(), ctx)

            return build

        self.app.dependency_overrides[get_dataforseo_factory] = factory
        return fake

    def sql(self, query: str, *params) -> list[tuple]:
        with psycopg.connect(self.db, autocommit=True) as conn:
            cur = conn.execute(query, params)
            return cur.fetchall() if cur.description else []

    def set_budget(self, usd: str) -> None:
        self.sql("UPDATE organizations SET monthly_budget_usd = %s WHERE id = %s", usd, self.org_id)

    async def research(self, body: dict, user=None, dry_run: bool = False) -> httpx.Response:
        url = f"/api/projects/{self.project_id}/keywords/research"
        if dry_run:
            url += "?dry_run=true"
        return await self.api.post(url, json=body, headers=(user or self.owner).headers)

    async def overview(self, body: dict, user=None, dry_run: bool = False) -> httpx.Response:
        url = f"/api/projects/{self.project_id}/domain-overview"
        if dry_run:
            url += "?dry_run=true"
        return await self.api.post(url, json=body, headers=(user or self.owner).headers)

    async def add_member(self, user, role: str) -> None:
        self.sql("INSERT INTO profiles (id, email) VALUES (%s, %s)", user.id, user.email)
        self.sql(
            "INSERT INTO org_members (id, org_id, user_id, role) "
            "VALUES (gen_random_uuid(), %s, %s, %s)",
            self.org_id,
            user.id,
            role,
        )


@pytest.fixture
async def setup(api, app_instance, db, make_user) -> Setup:
    owner = make_user()
    org = await create_org(api, owner, "Research org")
    res = await api.post(f"/api/orgs/{org['id']}/projects", json=PROJECT, headers=owner.headers)
    assert res.status_code == 201, res.text
    return Setup(api, app_instance, db, owner, org["id"], res.json()["id"])


def events(s: Setup) -> list[tuple]:
    return s.sql(
        "SELECT feature, project_id::text, status, actual_usd FROM usage_events ORDER BY created_at"
    )


# ---------------------------------------------------------------- keyword research


async def test_research_stores_results_and_meters_the_call(setup) -> None:
    fake = setup.fake(fixture("keyword_ideas.json"))
    res = await setup.research({"seed": "  SEO   Tools ", "limit": 2})
    assert res.status_code == 200, res.text
    run = res.json()
    assert run["cached"] is False
    assert (run["seed"], run["country_code"], run["language_code"]) == ("SEO Tools", "IN", "en")
    assert D(run["cost_usd"]) == D("0.01224")
    assert run["result_count"] == 2 and run["total_count"] == 51234
    first = run["results"][0]
    assert (first["keyword"], first["search_volume"], first["difficulty"]) == (
        "free seo tools",
        6600,
        41,
    )
    assert first["trend"][0] == {"year": 2026, "month": 10, "search_volume": 6600}
    assert first["ads_search_volume"] is None

    import json

    assert json.loads(fake.requests[0].content)[0]["keywords"] == ["seo tools"]
    assert events(setup) == [("keyword_research", setup.project_id, "settled", D("0.01224"))]

    again = await setup.api.get(f"/api/keyword-research/{run['id']}", headers=setup.owner.headers)
    assert again.json()["results"] == run["results"]
    listed = await setup.api.get(
        f"/api/projects/{setup.project_id}/keywords/research", headers=setup.owner.headers
    )
    assert [r["id"] for r in listed.json()["items"]] == [run["id"]]


async def test_same_seed_within_24_hours_is_free(setup) -> None:
    setup.fake(fixture("keyword_ideas.json"))  # one response only: a second call would fail
    first = (await setup.research({"seed": "seo tools", "limit": 2})).json()

    again = await setup.research({"seed": "SEO  tools", "limit": 1})  # fewer rows: covered
    assert again.status_code == 200
    assert again.json()["cached"] is True and again.json()["id"] == first["id"]
    assert len(events(setup)) == 1  # nothing new was metered

    dry = (await setup.research({"seed": "seo tools", "limit": 2}, dry_run=True)).json()
    assert dry["cached"] is True and D(dry["estimate_usd"]) == 0


async def test_cache_misses_on_more_rows_another_market_or_after_24_hours(setup) -> None:
    setup.fake(
        fixture("keyword_ideas.json"),
        fixture("keyword_ideas.json"),
        fixture("keyword_ideas.json"),
        fixture("keyword_ideas.json"),
    )
    first = (await setup.research({"seed": "seo tools", "limit": 2})).json()
    bigger = (await setup.research({"seed": "seo tools", "limit": 50})).json()
    assert bigger["cached"] is False

    other = (await setup.research({"seed": "seo tools", "limit": 2, "country_code": "US"})).json()
    assert other["cached"] is False and other["country_code"] == "US"

    setup.sql("UPDATE keyword_research_runs SET created_at = now() - interval '25 hours'")
    stale = (await setup.research({"seed": "seo tools", "limit": 2})).json()
    assert stale["cached"] is False and stale["id"] != first["id"]
    assert len(events(setup)) == 4


async def test_dry_run_estimates_without_calling(setup) -> None:
    setup.fake()  # no responses: any call fails
    res = await setup.research({"seed": "seo tools", "limit": 100}, dry_run=True)
    assert res.status_code == 200
    body = res.json()
    assert D(body["estimate_usd"]) == D("0.024")  # $0.012 + 100 rows x $0.00012
    assert body["cached"] is False and body["allowed"] is True
    assert D(body["remaining_usd"]) == D("100")

    with_volume = (
        await setup.research(
            {"seed": "seo tools", "limit": 100, "exact_volume": True}, dry_run=True
        )
    ).json()
    assert D(with_volume["estimate_usd"]) == D("0.114")  # plus one Google Ads request

    setup.set_budget("0.02")
    assert (await setup.research({"seed": "x", "limit": 100}, dry_run=True)).json()[
        "allowed"
    ] is False
    assert events(setup) == []


async def test_over_budget_research_is_refused_before_any_call(setup) -> None:
    setup.set_budget("0")
    setup.fake()
    res = await setup.research({"seed": "seo tools"})
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "budget_exceeded"
    assert setup.sql("SELECT count(*) FROM keyword_research_runs") == [(0,)]


async def test_exact_volume_adds_google_ads_numbers(setup) -> None:
    fake = setup.fake(fixture("keyword_ideas.json"), fixture("ads_search_volume.json"))
    run = (await setup.research({"seed": "seo tools", "limit": 2, "exact_volume": True})).json()
    assert run["exact_volume"] is True and run["note"] is None
    assert [r["ads_search_volume"] for r in run["results"]] == [8100, None]
    assert D(run["cost_usd"]) == D("0.01224") + D("0.09")
    assert fake.requests[1].url.path.endswith("/google_ads/search_volume/live")
    assert [e[0] for e in events(setup)] == ["keyword_research", "keyword_research"]


async def test_exact_volume_refused_up_front_when_both_calls_do_not_fit(setup) -> None:
    setup.set_budget("0.05")  # ideas fit ($0.024), ideas + Google Ads ($0.114) do not
    setup.fake()
    res = await setup.research({"seed": "seo tools", "limit": 100, "exact_volume": True})
    assert res.status_code == 409
    assert events(setup) == []


async def test_failed_exact_volume_keeps_the_paid_ideas(setup) -> None:
    broken = {**fixture("ads_search_volume.json"), "status_code": 40501, "cost": 0}
    setup.fake(fixture("keyword_ideas.json"), broken)
    run = (await setup.research({"seed": "seo tools", "limit": 2, "exact_volume": True})).json()
    assert run["exact_volume"] is False and "could not be fetched" in run["note"]
    assert run["result_count"] == 2 and D(run["cost_usd"]) == D("0.01224")
    # A later request for exact volume is not served from this run.
    setup.fake(fixture("keyword_ideas.json"), fixture("ads_search_volume.json"))
    retry = (await setup.research({"seed": "seo tools", "limit": 2, "exact_volume": True})).json()
    assert retry["cached"] is False and retry["exact_volume"] is True


async def test_language_must_exist_for_the_country(setup) -> None:
    setup.fake()
    res = await setup.research({"seed": "autos", "country_code": "DE"})  # project language: en
    assert res.status_code == 422
    assert "available in: de" in res.json()["error"]["message"]
    ok = await setup.research(
        {"seed": "autos", "country_code": "DE", "language_code": "de"}, dry_run=True
    )
    assert ok.status_code == 200


async def test_viewer_reads_but_cannot_run_paid_tools(setup, make_user) -> None:
    viewer = make_user()
    await setup.add_member(viewer, "viewer")
    setup.fake()
    for dry in (False, True):
        res = await setup.research({"seed": "seo tools"}, user=viewer, dry_run=dry)
        assert res.status_code == 403
        res = await setup.overview({}, user=viewer, dry_run=dry)
        assert res.status_code == 403
    res = await setup.api.post(
        f"/api/projects/{setup.project_id}/tracked-keywords",
        json={"keywords": ["x"]},
        headers=viewer.headers,
    )
    assert res.status_code == 403
    listed = await setup.api.get(
        f"/api/projects/{setup.project_id}/keywords/research", headers=viewer.headers
    )
    assert listed.status_code == 200


async def test_member_can_run_research(setup, make_user) -> None:
    member = make_user()
    await setup.add_member(member, "member")
    setup.fake(fixture("keyword_ideas.json"))
    res = await setup.research({"seed": "seo tools", "limit": 2}, user=member)
    assert res.status_code == 200


async def test_paid_requests_are_rate_limited_but_dry_runs_are_not(setup) -> None:
    setup.fake(fixture("keyword_ideas.json"))
    for _ in range(10):  # 1 paid call, then 9 cached answers
        assert (await setup.research({"seed": "seo tools", "limit": 2})).status_code == 200
    res = await setup.research({"seed": "seo tools", "limit": 2})
    assert res.status_code == 429 and res.json()["error"]["code"] == "rate_limited"
    dry = await setup.research({"seed": "seo tools", "limit": 2}, dry_run=True)
    assert dry.status_code == 200


async def test_archived_project_hides_its_runs(setup) -> None:
    setup.fake(fixture("keyword_ideas.json"))
    run = (await setup.research({"seed": "seo tools", "limit": 2})).json()
    await setup.api.delete(f"/api/projects/{setup.project_id}", headers=setup.owner.headers)
    res = await setup.api.get(f"/api/keyword-research/{run['id']}", headers=setup.owner.headers)
    assert res.status_code == 404


# ---------------------------------------------------------------- domain overview


async def test_domain_overview_defaults_to_the_project_domain(setup) -> None:
    import json

    fake = setup.fake(fixture("domain_rank_overview.json"), fixture("ranked_keywords.json"))
    res = await setup.overview({"top_limit": 3})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["domain"] == "example.com" and body["cached"] is False
    assert json.loads(fake.requests[0].content)[0]["target"] == "example.com"
    assert body["data"]["organic_keywords"] == 817
    assert [k["keyword"] for k in body["data"]["top_keywords"]][:1] == ["example widgets"]
    assert D(body["cost_usd"]) == D("0.02448")
    assert [e[0] for e in events(setup)] == ["domain_overview", "domain_overview"]

    again = (await setup.overview({"domain": "https://Example.com/", "top_limit": 3})).json()
    assert again["cached"] is True and again["id"] == body["id"]
    more = await setup.overview({"top_limit": 50}, dry_run=True)
    assert more.json()["cached"] is False  # wants more keywords than were fetched

    got = await setup.api.get(f"/api/domain-overviews/{body['id']}", headers=setup.owner.headers)
    assert got.json()["data"] == body["data"]
    listed = await setup.api.get(
        f"/api/projects/{setup.project_id}/domain-overviews", headers=setup.owner.headers
    )
    assert [o["id"] for o in listed.json()["items"]] == [body["id"]]


async def test_domain_overview_dry_run_and_bad_domain(setup) -> None:
    setup.fake()
    dry = (await setup.overview({"domain": "other.com", "top_limit": 100}, dry_run=True)).json()
    assert D(dry["estimate_usd"]) == D("0.03612")
    bad = await setup.overview({"domain": "127.0.0.1"})
    assert bad.status_code == 422


async def test_partial_domain_overview_is_not_reused(setup, monkeypatch) -> None:
    setup.set_budget("0.03")
    setup.fake(fixture("domain_rank_overview.json"))

    async def budget_looked_fine(self, ctx, estimate) -> None:
        return None

    monkeypatch.setattr("core.usage.metering.Meter.check", budget_looked_fine)
    body = (await setup.overview({"top_limit": 100})).json()
    assert body["data"]["note"] and body["data"]["top_keywords"] == []
    dry = (await setup.overview({"top_limit": 100}, dry_run=True)).json()
    assert dry["cached"] is False


# ---------------------------------------------------------------- tracked keywords


async def track(setup, keywords, user=None, **extra) -> httpx.Response:
    return await setup.api.post(
        f"/api/projects/{setup.project_id}/tracked-keywords",
        json={"keywords": keywords, **extra},
        headers=(user or setup.owner).headers,
    )


async def test_add_list_stop_and_re_add_tracked_keywords(setup) -> None:
    res = await track(setup, ["Free SEO Tools", "free  seo tools", "seo audit tool"])
    assert res.status_code == 201
    body = res.json()
    assert (body["added"], body["already_tracked"]) == (2, 0)
    assert {k["keyword"] for k in body["items"]} == {"free seo tools", "seo audit tool"}
    assert body["items"][0]["country_code"] == "IN" and body["items"][0]["device"] == "desktop"

    again = (await track(setup, ["free seo tools"])).json()
    assert (again["added"], again["already_tracked"]) == (0, 1)
    mobile = (await track(setup, ["free seo tools"], device="mobile")).json()
    assert mobile["added"] == 1

    url = f"/api/projects/{setup.project_id}/tracked-keywords"
    listed = (await setup.api.get(url, headers=setup.owner.headers)).json()["items"]
    assert len(listed) == 3

    target = next(k for k in listed if k["keyword"] == "seo audit tool")
    res = await setup.api.delete(
        f"/api/tracked-keywords/{target['id']}", headers=setup.owner.headers
    )
    assert res.status_code == 204
    listed = (await setup.api.get(url, headers=setup.owner.headers)).json()["items"]
    assert "seo audit tool" not in {k["keyword"] for k in listed}

    back = (await track(setup, ["seo audit tool"])).json()
    assert back["added"] == 1 and back["items"][0]["id"] == target["id"]  # same row, re-activated


async def test_tracking_limit_per_project(setup, monkeypatch) -> None:
    monkeypatch.setattr("app.services.tracked_keywords.MAX_ACTIVE_PER_PROJECT", 2)
    assert (await track(setup, ["a", "b"])).status_code == 201
    res = await track(setup, ["c"])
    assert res.status_code == 409 and res.json()["error"]["code"] == "tracking_limit"
    assert (await track(setup, ["a"])).status_code == 201  # already tracked: no new slot needed


async def test_locations_list(api, make_user) -> None:
    user = make_user()
    res = await api.get("/api/locations", headers=user.headers)
    by_code = {loc["country_code"]: loc for loc in res.json()}
    assert by_code["IN"]["languages"] == ["en", "hi"]
    assert by_code["DE"]["languages"] == ["de"]
    assert "IS" not in by_code  # Labs has no data for Iceland
