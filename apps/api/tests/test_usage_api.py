"""Usage endpoints (docs/05 Usage, docs/08 usage screens) and budget settings."""

import csv
import io
import uuid
from decimal import Decimal

import httpx
import pytest
from fastapi import APIRouter

from app.main import create_app
from core.providers.errors import BudgetExceeded, ProviderBalanceError
from core.usage.metering import UsageContext

from .test_orgs import add_member, create_org

D = Decimal


async def spend(usage_env, org_id: str, user_id, feature: str, usd: str, provider="dataforseo"):
    meter = usage_env.meter()
    ctx = UsageContext(org_id=uuid.UUID(org_id), feature=feature, user_id=user_id)
    res = await meter.reserve(ctx, provider, f"/{feature}", D(usd))
    await meter.settle(res, D(usd))
    return res


@pytest.fixture
async def org_with_usage(api, usage_env, make_user):
    alice = make_user()
    org = await create_org(api, alice, "Spender")
    await spend(usage_env, org["id"], alice.id, "keyword_research", "0.024")
    await spend(usage_env, org["id"], alice.id, "keyword_research", "0.012")
    await spend(usage_env, org["id"], alice.id, "ai_chat", "0.002", provider="anthropic")
    return {"alice": alice, "org": org["id"]}


async def test_list_shows_events_newest_first_with_user(api, org_with_usage) -> None:
    alice, org = org_with_usage["alice"], org_with_usage["org"]
    res = await api.get(f"/api/orgs/{org}/usage", headers=alice.headers)
    assert res.status_code == 200, res.text
    items = res.json()["items"]
    assert [i["feature"] for i in items] == ["ai_chat", "keyword_research", "keyword_research"]
    assert items[0]["user_email"] == alice.email
    assert items[0]["status"] == "settled"
    assert D(items[0]["actual_usd"]) == D("0.002")


async def test_list_filters_and_pages(api, org_with_usage) -> None:
    alice, org = org_with_usage["alice"], org_with_usage["org"]
    res = await api.get(
        f"/api/orgs/{org}/usage", params={"provider": "anthropic"}, headers=alice.headers
    )
    assert [i["provider"] for i in res.json()["items"]] == ["anthropic"]

    page1 = (
        await api.get(f"/api/orgs/{org}/usage", params={"limit": 2}, headers=alice.headers)
    ).json()
    assert len(page1["items"]) == 2 and page1["next_cursor"]
    page2 = (
        await api.get(
            f"/api/orgs/{org}/usage",
            params={"limit": 2, "cursor": page1["next_cursor"]},
            headers=alice.headers,
        )
    ).json()
    assert len(page2["items"]) == 1 and page2["next_cursor"] is None

    res = await api.get(
        f"/api/orgs/{org}/usage",
        params={"from": "2001-01-01", "to": "2001-01-31"},
        headers=alice.headers,
    )
    assert res.json()["items"] == []


async def test_summary_totals(api, org_with_usage) -> None:
    alice, org = org_with_usage["alice"], org_with_usage["org"]
    res = await api.get(f"/api/orgs/{org}/usage/summary", headers=alice.headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert D(body["spent_usd"]) == D("0.038")
    assert D(body["reserved_usd"]) == D(0)
    assert D(body["budget_usd"]) == D("100")
    assert body["budget_warning"] is False
    by_feature = {b["key"]: (D(b["usd"]), b["calls"]) for b in body["by_feature"]}
    assert by_feature == {"keyword_research": (D("0.036"), 2), "ai_chat": (D("0.002"), 1)}
    assert [b["key"] for b in body["by_feature"]] == ["keyword_research", "ai_chat"]
    assert len(body["by_day"]) == 1
    assert D(body["by_day"][0]["usd"]) == D("0.038")


async def test_summary_of_an_empty_past_month(api, org_with_usage) -> None:
    alice, org = org_with_usage["alice"], org_with_usage["org"]
    res = await api.get(
        f"/api/orgs/{org}/usage/summary", params={"month": "2001-05"}, headers=alice.headers
    )
    assert res.status_code == 200
    assert res.json()["month"] == "2001-05-01"
    assert D(res.json()["spent_usd"]) == D(0)
    bad = await api.get(
        f"/api/orgs/{org}/usage/summary", params={"month": "May"}, headers=alice.headers
    )
    assert bad.status_code == 422


async def test_org_shows_this_months_spend_and_warning(api, usage_env, org_with_usage) -> None:
    alice, org = org_with_usage["alice"], org_with_usage["org"]
    body = (await api.get(f"/api/orgs/{org}", headers=alice.headers)).json()
    assert D(body["spent_this_month_usd"]) == D("0.038")
    assert body["budget_warning"] is False

    await api.patch(f"/api/orgs/{org}", json={"monthly_budget_usd": "0.04"}, headers=alice.headers)
    body = (await api.get(f"/api/orgs/{org}", headers=alice.headers)).json()
    assert body["budget_warning"] is True  # 0.038 of 0.04


async def test_csv_export(api, org_with_usage) -> None:
    alice, org = org_with_usage["alice"], org_with_usage["org"]
    res = await api.get(f"/api/orgs/{org}/usage/export.csv", headers=alice.headers)
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(res.text)))
    assert rows[0][:4] == ["created_at", "user", "feature", "provider"]
    assert len(rows) == 4
    assert {r[2] for r in rows[1:]} == {"keyword_research", "ai_chat"}


async def test_csv_export_neutralises_formulas(api, usage_env, make_user) -> None:
    alice = make_user()
    org = await create_org(api, alice, "Formula")
    await spend(usage_env, org["id"], alice.id, "=HYPERLINK(1)", "0.001")
    res = await api.get(f"/api/orgs/{org['id']}/usage/export.csv", headers=alice.headers)
    row = list(csv.reader(io.StringIO(res.text)))[1]
    assert row[2] == "'=HYPERLINK(1)"


async def test_viewer_can_see_usage(api, make_user, org_with_usage) -> None:
    alice, org = org_with_usage["alice"], org_with_usage["org"]
    viewer = make_user()
    await add_member(api, alice, viewer, org, "viewer")
    for path in ("usage", "usage/summary", "usage/export.csv"):
        res = await api.get(f"/api/orgs/{org}/{path}", headers=viewer.headers)
        assert res.status_code == 200, path


async def test_only_owner_changes_budget_and_month_row_follows(
    api, usage_env, make_user, org_with_usage
) -> None:
    alice, org = org_with_usage["alice"], org_with_usage["org"]
    admin = make_user()
    await add_member(api, alice, admin, org, "admin")
    res = await api.patch(
        f"/api/orgs/{org}", json={"monthly_budget_usd": "500"}, headers=admin.headers
    )
    assert res.status_code == 403

    res = await api.patch(
        f"/api/orgs/{org}", json={"monthly_budget_usd": "250"}, headers=alice.headers
    )
    assert res.status_code == 200
    row = usage_env.query("SELECT budget_usd FROM org_budget_months WHERE org_id = %s", org)
    assert row == [(D("250.00"),)]


async def test_error_envelopes_for_budget_and_provider_errors() -> None:
    app = create_app()
    router = APIRouter()

    @router.get("/boom/budget")
    async def budget() -> None:
        raise BudgetExceeded("org", D("100"), D("99.99"), D("0"), D("0.024"))

    @router.get("/boom/provider")
    async def provider() -> None:
        raise ProviderBalanceError("Balance too low", provider="dataforseo", detail="secret text")

    app.include_router(router)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/boom/budget")
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "budget_exceeded"
        assert res.json()["error"]["details"]["estimate_usd"] == "0.024"

        res = await client.get("/boom/provider")
        assert res.status_code == 502
        assert res.json()["error"]["code"] == "provider_error"
        assert "secret text" not in res.text
