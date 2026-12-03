"""DataForSEO provider: parsing, metering, retries and error mapping.

No network: httpx.MockTransport serves recorded fixtures (docs/06 "Testing").
"""

import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from core.providers.dataforseo.client import CallFailed, DataForSeoClient
from core.providers.dataforseo.provider import DataForSeoProvider
from core.providers.errors import (
    BudgetExceeded,
    ProviderBalanceError,
    ProviderNotConfigured,
    ProviderRequestInvalid,
    ProviderUnavailable,
)

from .conftest import make_test_settings

D = Decimal
FIXTURES = Path(__file__).parent / "fixtures" / "dataforseo"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


class FakeDataForSeo:
    """Serves queued responses and records every request it receives."""

    def __init__(self, *responses: object) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, httpx.Response):
            return item
        return httpx.Response(200, json=item)


def provider_for(env, fake: FakeDataForSeo) -> DataForSeoProvider:
    client = DataForSeoClient(
        env.settings, transport=httpx.MockTransport(fake.handler), backoff_seconds=0
    )
    return DataForSeoProvider(client, env.meter(), env.ctx("keyword_research"))


def only_event(env) -> dict:
    cols = ["status", "estimated_usd", "actual_usd", "units", "request_id", "error", "endpoint"]
    rows = env.query(f"SELECT {', '.join(cols)} FROM usage_events")
    assert len(rows) == 1
    return dict(zip(cols, rows[0], strict=True))


def spent(env) -> Decimal:
    return env.query("SELECT spent_usd FROM org_budget_months")[0][0]


async def test_keyword_ideas_parses_and_settles_real_cost(usage_env) -> None:
    fake = FakeDataForSeo(fixture("keyword_ideas.json"))
    result = await provider_for(usage_env, fake).keyword_ideas("seo tools", "in", "EN", 2)

    assert [i.keyword for i in result.items] == ["free seo tools", "seo audit tool"]
    first = result.items[0]
    assert (first.search_volume, first.cpc, first.difficulty, first.intent) == (
        6600,
        0.85,
        41,
        "commercial",
    )
    assert first.monthly_searches[0].search_volume == 6600
    assert result.items[1].search_volume is None
    assert result.total_count == 51234
    assert result.cost_usd == D("0.01224")

    sent = json.loads(fake.requests[0].content)
    assert sent[0]["location_code"] == 2356
    assert sent[0]["language_code"] == "en"
    assert sent[0]["limit"] == 2
    assert fake.requests[0].headers["authorization"].startswith("Basic ")

    ev = only_event(usage_env)
    assert ev["status"] == "settled"
    assert ev["estimated_usd"] == D("0.01224")  # 0.012 + 2 rows x 0.00012
    assert ev["actual_usd"] == D("0.01224")
    assert ev["request_id"] == "12031200-1535-0387-0000-6b3a4e1f2c01"
    assert ev["units"]["result_count"] == 1
    assert len(ev["units"]["attempts"]) == 1
    assert "items" not in json.dumps(ev["units"])  # never the raw payload
    assert spent(usage_env) == D("0.01224")


async def test_over_budget_makes_no_request(usage_env) -> None:
    usage_env.set_budget("0")
    fake = FakeDataForSeo(fixture("keyword_ideas.json"))
    with pytest.raises(BudgetExceeded):
        await provider_for(usage_env, fake).keyword_ideas("seo tools", "IN", "en", 100)
    assert fake.requests == []
    assert usage_env.query("SELECT count(*) FROM usage_events")[0][0] == 0


async def test_server_error_is_retried_and_billed_once(usage_env) -> None:
    fake = FakeDataForSeo(httpx.Response(503), fixture("keyword_ideas.json"))
    await provider_for(usage_env, fake).keyword_ideas("seo tools", "IN", "en", 2)
    assert len(fake.requests) == 2
    ev = only_event(usage_env)
    assert ev["status"] == "settled"
    assert [a.get("http_status") for a in ev["units"]["attempts"]] == [503, 200]
    assert spent(usage_env) == D("0.01224")


async def test_retries_stop_after_two_and_release_the_hold(usage_env) -> None:
    fake = FakeDataForSeo(httpx.Response(500), httpx.Response(502), httpx.Response(503))
    with pytest.raises(ProviderUnavailable):
        await provider_for(usage_env, fake).keyword_ideas("seo tools", "IN", "en", 2)
    assert len(fake.requests) == 3  # first try + 2 retries
    ev = only_event(usage_env)
    assert ev["status"] == "failed"
    assert ev["actual_usd"] == D(0)
    assert len(ev["units"]["attempts"]) == 3


async def test_connection_failure_is_retried(usage_env) -> None:
    fake = FakeDataForSeo(httpx.ConnectError("refused"), fixture("keyword_ideas.json"))
    await provider_for(usage_env, fake).keyword_ideas("seo tools", "IN", "en", 2)
    assert len(fake.requests) == 2


async def test_read_timeout_is_never_retried_and_counts_the_estimate(usage_env) -> None:
    fake = FakeDataForSeo(httpx.ReadTimeout("slow"), fixture("keyword_ideas.json"))
    with pytest.raises(ProviderUnavailable):
        await provider_for(usage_env, fake).keyword_ideas("seo tools", "IN", "en", 2)
    assert len(fake.requests) == 1
    ev = only_event(usage_env)
    assert ev["status"] == "failed_billable"
    assert ev["actual_usd"] == ev["estimated_usd"]


async def test_rate_limit_status_is_retried(usage_env) -> None:
    limited = {"status_code": 40202, "status_message": "Rate limit", "cost": 0, "tasks": []}
    fake = FakeDataForSeo(limited, fixture("keyword_ideas.json"))
    await provider_for(usage_env, fake).keyword_ideas("seo tools", "IN", "en", 2)
    assert len(fake.requests) == 2


async def test_low_balance_is_a_clear_error_and_not_charged(usage_env) -> None:
    broke = {
        "status_code": 40210,
        "status_message": "Insufficient Funds.",
        "cost": 0,
        "tasks": [],
    }
    fake = FakeDataForSeo(broke)
    with pytest.raises(ProviderBalanceError):
        await provider_for(usage_env, fake).keyword_ideas("seo tools", "IN", "en", 2)
    assert len(fake.requests) == 1
    assert only_event(usage_env)["status"] == "failed"


async def test_failed_task_with_a_cost_is_charged(usage_env) -> None:
    body = fixture("keyword_ideas.json")
    body["tasks"][0].update(
        {"status_code": 40501, "status_message": "Invalid Field: 'keywords'.", "cost": 0.012}
    )
    body["cost"] = 0.012
    with pytest.raises(ProviderRequestInvalid):
        await provider_for(usage_env, FakeDataForSeo(body)).keyword_ideas("x", "IN", "en", 2)
    ev = only_event(usage_env)
    assert ev["status"] == "failed_billable"
    assert ev["actual_usd"] == D("0.012")


async def test_failed_task_without_a_cost_is_released(usage_env) -> None:
    body = fixture("keyword_ideas.json")
    body["tasks"][0].update({"status_code": 40501, "status_message": "Invalid Field.", "cost": 0})
    body["cost"] = 0
    with pytest.raises(ProviderRequestInvalid):
        await provider_for(usage_env, FakeDataForSeo(body)).keyword_ideas("x", "IN", "en", 2)
    assert only_event(usage_env)["status"] == "failed"


async def test_no_search_results_is_an_empty_success(usage_env) -> None:
    body = fixture("keyword_ideas.json")
    body["tasks"][0].update(
        {"status_code": 40102, "status_message": "No Search Results.", "result": None}
    )
    result = await provider_for(usage_env, FakeDataForSeo(body)).keyword_ideas(
        "zzqx", "IN", "en", 2
    )
    assert result.items == []
    assert only_event(usage_env)["status"] == "settled"


async def test_unsupported_country_is_rejected_before_reserving(usage_env) -> None:
    fake = FakeDataForSeo()
    with pytest.raises(ProviderRequestInvalid):
        await provider_for(usage_env, fake).keyword_ideas("seo", "XX", "en", 2)
    assert fake.requests == []
    assert usage_env.query("SELECT count(*) FROM usage_events")[0][0] == 0


async def test_posts_without_retry_are_tried_once(usage_env) -> None:
    fake = FakeDataForSeo(httpx.Response(503), httpx.Response(200, json={}))
    client = DataForSeoClient(
        usage_env.settings, transport=httpx.MockTransport(fake.handler), backoff_seconds=0
    )
    with pytest.raises(CallFailed):
        await client.post("/v3/serp/google/organic/task_post", [{}], retry=False)
    assert len(fake.requests) == 1


async def test_account_status_is_free_and_unmetered(usage_env) -> None:
    body = {
        "status_code": 20000,
        "cost": 0,
        "tasks": [
            {
                "status_code": 20000,
                "cost": 0,
                "result": [{"login": "acct", "money": {"balance": 37.1836, "total": 51}}],
            }
        ],
    }
    status = await provider_for(usage_env, FakeDataForSeo(body)).account_status()
    assert status.balance_usd == D("37.1836")
    assert usage_env.query("SELECT count(*) FROM usage_events")[0][0] == 0


def test_missing_credentials_are_reported(db) -> None:
    settings = make_test_settings(db, dataforseo_login=None)
    with pytest.raises(ProviderNotConfigured):
        DataForSeoClient(settings)


async def test_parses_a_recorded_live_response(usage_env) -> None:
    """keyword_ideas_live.json is a real Labs response (values scrubbed)."""
    fake = FakeDataForSeo(fixture("keyword_ideas_live.json"))
    result = await provider_for(usage_env, fake).keyword_ideas("example seed", "IN", "en", 3)
    assert len(result.items) == 3
    assert all(i.keyword and i.search_volume for i in result.items)
    assert all(i.difficulty is not None and i.monthly_searches for i in result.items)
    assert result.cost_usd == D("0.01236")
    assert only_event(usage_env)["actual_usd"] == D("0.01236")


async def test_ok_response_without_a_task_still_settles(usage_env) -> None:
    body = {"status_code": 20000, "status_message": "Ok.", "cost": 0.01224, "tasks": []}
    with pytest.raises(ProviderUnavailable):
        await provider_for(usage_env, FakeDataForSeo(body)).keyword_ideas("x", "IN", "en", 2)
    ev = only_event(usage_env)
    assert ev["status"] == "failed_billable"
    assert ev["actual_usd"] == D("0.01224")
