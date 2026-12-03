"""Metered Anthropic client: token pricing, retries and billing on failure.

No network: an httpx2 MockTransport stands in for the Messages API.
"""

import json
from decimal import Decimal

import httpx2
import pytest

from core.providers.anthropic.client import AnthropicClient
from core.providers.anthropic.pricing import TokenUsage, cost_usd, estimate_usd
from core.providers.errors import BudgetExceeded, ProviderRequestInvalid, ProviderUnavailable

D = Decimal


def message(input_tokens=1000, output_tokens=200, cache_read=0) -> dict:
    return {
        "id": "msg_test_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": [{"type": "text", "text": "hello"}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": cache_read,
        },
    }


class FakeAnthropic:
    def __init__(self, *responses: object) -> None:
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, httpx2.Response):
            return item
        return httpx2.Response(200, json=item)


def client_for(env, fake: FakeAnthropic) -> AnthropicClient:
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(fake.handler))
    return AnthropicClient(
        env.meter(), env.ctx("ai_test"), env.settings, http_client=http, backoff_seconds=0
    )


def error_body(kind: str) -> dict:
    return {"type": "error", "error": {"type": kind, "message": "nope"}}


def only_event(env) -> dict:
    cols = ["status", "estimated_usd", "actual_usd", "units", "request_id"]
    rows = env.query(f"SELECT {', '.join(cols)} FROM usage_events")
    assert len(rows) == 1
    return dict(zip(cols, rows[0], strict=True))


def test_token_pricing() -> None:
    usage = TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)
    assert cost_usd("claude-sonnet-5-5", usage) == D("12")
    short = TokenUsage(input_tokens=50_000, output_tokens=1_000_000)
    assert cost_usd("claude-haiku-5-5", short) == D("0.505")  # $0.10 / $0.50 rates
    assert cost_usd("claude-opus-5-5", usage) == D("24")
    assert cost_usd("claude-sonnet-5-5", TokenUsage(cache_read_input_tokens=1_000_000)) == D("0.10")
    assert cost_usd("claude-sonnet-5-5", TokenUsage(cache_write_5m_tokens=1_000_000)) == D("2.50")


def test_haiku_long_prompts_use_the_higher_tier() -> None:
    long_prompt = TokenUsage(input_tokens=200_000, output_tokens=1_000)
    assert cost_usd("claude-haiku-5-5", long_prompt) == D("0.1025")  # $0.50 / $2.50 rates


def test_unknown_model_has_no_price() -> None:
    with pytest.raises(ValueError):
        cost_usd("claude-unknown", TokenUsage(input_tokens=1))


def test_estimate_is_an_upper_bound() -> None:
    estimate = estimate_usd("claude-haiku-5-5", prompt_chars=4000, max_tokens=500)
    actual = cost_usd("claude-haiku-5-5", TokenUsage(input_tokens=1000, output_tokens=500))
    assert estimate > actual


async def test_create_settles_on_token_usage(usage_env) -> None:
    fake = FakeAnthropic(message(input_tokens=1000, output_tokens=200))
    result = await client_for(usage_env, fake).create(
        model="claude-haiku-5-5", max_tokens=500, messages=[{"role": "user", "content": "hi"}]
    )
    assert result.content[0].text == "hello"
    sent = json.loads(fake.requests[0].content)
    assert sent["model"] == "claude-haiku-5-5"
    assert "temperature" not in sent

    ev = only_event(usage_env)
    assert ev["status"] == "settled"
    assert ev["actual_usd"] == D("0.0002")  # 1000 x $0.10/M + 200 x $0.50/M
    assert ev["units"]["input_tokens"] == 1000
    assert ev["units"]["output_tokens"] == 200
    assert ev["request_id"] == "msg_test_1"


async def test_output_tokens_are_capped(usage_env) -> None:
    fake = FakeAnthropic(message())
    await client_for(usage_env, fake).create(
        model="claude-haiku-5-5", max_tokens=999_999, messages=[{"role": "user", "content": "x"}]
    )
    assert json.loads(fake.requests[0].content)["max_tokens"] == 16_000


async def test_overloaded_is_retried_and_logged(usage_env) -> None:
    fake = FakeAnthropic(httpx2.Response(529, json=error_body("overloaded_error")), message())
    await client_for(usage_env, fake).create(
        model="claude-haiku-5-5", max_tokens=100, messages=[{"role": "user", "content": "x"}]
    )
    assert len(fake.requests) == 2
    attempts = only_event(usage_env)["units"]["attempts"]
    assert attempts[0]["http_status"] == 529


async def test_timeout_is_not_retried_and_counts_the_estimate(usage_env) -> None:
    fake = FakeAnthropic(httpx2.ReadTimeout("slow"), message())
    with pytest.raises(ProviderUnavailable):
        await client_for(usage_env, fake).create(
            model="claude-haiku-5-5", max_tokens=100, messages=[{"role": "user", "content": "x"}]
        )
    assert len(fake.requests) == 1
    ev = only_event(usage_env)
    assert ev["status"] == "failed_billable"
    assert ev["actual_usd"] == ev["estimated_usd"]


async def test_bad_request_is_released(usage_env) -> None:
    fake = FakeAnthropic(httpx2.Response(400, json=error_body("invalid_request_error")))
    with pytest.raises(ProviderRequestInvalid):
        await client_for(usage_env, fake).create(
            model="claude-haiku-5-5", max_tokens=100, messages=[{"role": "user", "content": "x"}]
        )
    assert only_event(usage_env)["status"] == "failed"


async def test_over_budget_makes_no_request(usage_env) -> None:
    usage_env.set_budget("0")
    fake = FakeAnthropic(message())
    with pytest.raises(BudgetExceeded):
        await client_for(usage_env, fake).create(
            model="claude-haiku-5-5", max_tokens=100, messages=[{"role": "user", "content": "x"}]
        )
    assert fake.requests == []
