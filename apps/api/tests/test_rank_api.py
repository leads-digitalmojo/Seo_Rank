"""M4 API: check now (with dry run), tracked keywords with positions, history, rank depth."""

from decimal import Decimal

import httpx
import pytest

from app.db import get_sessionmaker
from app.providers import get_dataforseo_factory, get_meter
from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.provider import DataForSeoProvider
from core.rank import checks

from .conftest import make_test_settings
from .test_rank_checks import FakeSerp, organic, serp_page
from .test_research_api import Setup, setup  # noqa: F401  (fixture)

D = Decimal


def use_fake_serp(s: Setup) -> FakeSerp:
    fake = FakeSerp()
    settings = make_test_settings(s.db)

    def build(ctx):
        client = DataForSeoClient(
            settings, transport=httpx.MockTransport(fake.handler), backoff_seconds=0
        )
        return DataForSeoProvider(client, get_meter(), ctx)

    s.app.dependency_overrides[get_dataforseo_factory] = lambda: build
    s.factory = build  # type: ignore[attr-defined]
    return fake


async def track(s: Setup, *keywords: str) -> None:
    res = await s.api.post(
        f"/api/projects/{s.project_id}/tracked-keywords",
        json={"keywords": list(keywords)},
        headers=s.owner.headers,
    )
    assert res.status_code == 201


async def check(s: Setup, dry_run: bool = False, user=None) -> httpx.Response:
    url = f"/api/projects/{s.project_id}/rank-checks" + ("?dry_run=true" if dry_run else "")
    return await s.api.post(url, headers=(user or s.owner).headers)


async def tracked(s: Setup, user=None) -> list[dict]:
    res = await s.api.get(
        f"/api/projects/{s.project_id}/tracked-keywords", headers=(user or s.owner).headers
    )
    assert res.status_code == 200
    return sorted(res.json()["items"], key=lambda k: k["keyword"])


async def collect(s: Setup) -> None:
    sessionmaker = get_sessionmaker()
    assert sessionmaker is not None
    await checks.collect(sessionmaker, s.factory)  # type: ignore[attr-defined]


async def test_check_now_then_positions_change_and_history(setup) -> None:  # noqa: F811
    fake = use_fake_serp(setup)
    await track(setup, "running shoes", "trail shoes")

    dry = (await check(setup, dry_run=True)).json()
    assert (dry["keyword_count"], dry["depth"]) == (2, 30)
    assert D(dry["estimate_usd"]) == D("0.0042") and dry["allowed"] is True
    assert fake.posts == []

    fake.pages = {
        "running shoes": [serp_page(organic(5, "www.example.com"))],
        "trail shoes": [serp_page(organic(1, "other.com"))],
    }
    res = await check(setup)
    assert res.status_code == 202, res.text
    assert res.json()["status"] == "running" and res.json()["trigger"] == "manual"
    rows = await tracked(setup)
    assert all(r["pending"] and r["checked_at"] is None for r in rows)

    again = await check(setup)  # one check at a time
    assert again.status_code == 409 and again.json()["error"]["code"] == "rank_check_running"
    assert (await check(setup, dry_run=True)).json()["running"] is True

    await collect(setup)
    rows = await tracked(setup)
    assert [(r["keyword"], r["position"], r["pending"]) for r in rows] == [
        ("running shoes", 5, False),
        ("trail shoes", None, False),
    ]
    assert rows[0]["url"] == "https://www.example.com/page-5" and rows[0]["depth"] == 30

    # A second check the next day: position moves from 5 to 3.
    setup.sql("UPDATE rank_results SET checked_at = checked_at - interval '1 day'")
    fake.pages["running shoes"] = [serp_page(organic(3, "example.com"))]
    assert (await check(setup)).status_code == 202
    await collect(setup)
    first = (await tracked(setup))[0]
    assert (first["position"], first["previous_position"]) == (3, 5)

    history = await setup.api.get(
        f"/api/tracked-keywords/{first['id']}/history?days=30", headers=setup.owner.headers
    )
    assert [p["position"] for p in history.json()] == [5, 3]  # oldest first

    checks_list = await setup.api.get(
        f"/api/projects/{setup.project_id}/rank-checks", headers=setup.owner.headers
    )
    assert [c["status"] for c in checks_list.json()["items"]] == ["done", "done"]
    assert D(checks_list.json()["items"][0]["cost_usd"]) == D("0.0042")


async def test_check_without_keywords_or_budget(setup) -> None:  # noqa: F811
    fake = use_fake_serp(setup)
    res = await check(setup)
    assert res.status_code == 422 and res.json()["error"]["code"] == "no_keywords"
    assert (await check(setup, dry_run=True)).json()["allowed"] is False

    await track(setup, "running shoes")
    setup.set_budget("0")
    res = await check(setup)
    assert res.status_code == 409 and res.json()["error"]["code"] == "budget_exceeded"
    assert fake.posts == []


async def test_viewer_reads_ranks_but_cannot_check(setup, make_user) -> None:  # noqa: F811
    use_fake_serp(setup)
    await track(setup, "running shoes")
    viewer = make_user()
    await setup.add_member(viewer, "viewer")
    assert (await check(setup, user=viewer)).status_code == 403
    assert (await check(setup, dry_run=True, user=viewer)).status_code == 403
    assert len(await tracked(setup, user=viewer)) == 1


@pytest.mark.parametrize(("depth", "status"), [(10, 200), (100, 200), (35, 422), (110, 422)])
async def test_rank_depth_setting(setup, depth, status) -> None:  # noqa: F811
    res = await setup.api.patch(
        f"/api/projects/{setup.project_id}", json={"rank_depth": depth}, headers=setup.owner.headers
    )
    assert res.status_code == status
    if status == 200:
        assert res.json()["rank_depth"] == depth


async def test_rank_depth_changes_the_estimate(setup) -> None:  # noqa: F811
    use_fake_serp(setup)
    await track(setup, "running shoes")
    await setup.api.patch(
        f"/api/projects/{setup.project_id}", json={"rank_depth": 10}, headers=setup.owner.headers
    )
    dry = (await check(setup, dry_run=True)).json()
    assert dry["depth"] == 10 and D(dry["estimate_usd"]) == D("0.0012")


async def test_dry_runs_do_not_count_toward_the_rate_limit(setup) -> None:  # noqa: F811
    use_fake_serp(setup)
    await track(setup, "running shoes")
    for _ in range(12):  # the page asks for the estimate often; only real checks count
        assert (await check(setup, dry_run=True)).status_code == 202
    assert (await check(setup)).status_code == 202
