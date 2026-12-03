"""Metered Anthropic Messages client (docs/08).

Every call: estimate (prompt size + max_tokens) -> reserve -> call -> settle on the
token counts in `response.usage`, priced by anthropic/pricing.py.

The SDK's own retries are turned off (`max_retries=0`) so that every attempt is
visible and logged here (CLAUDE.md rule 4). We retry at most twice, and only when
the request certainly did not run: connection failures, 429, 5xx and 529.
A timeout after sending may have been billed, so it is never retried.
"""

import asyncio
import json
import logging
from typing import Any

import anthropic
import httpx2
from anthropic.types import Message

from core.providers.anthropic.pricing import TokenUsage, cost_usd, estimate_usd
from core.providers.errors import (
    ProviderAuthFailed,
    ProviderError,
    ProviderNotConfigured,
    ProviderRateLimited,
    ProviderRequestInvalid,
    ProviderUnavailable,
)
from core.settings import Settings, get_settings
from core.usage.metering import Meter, UsageContext

logger = logging.getLogger(__name__)

PROVIDER = "anthropic"
ENDPOINT = "/v1/messages"
MAX_RETRIES = 2
BACKOFF_SECONDS = 1.0
MAX_OUTPUT_TOKENS = 16_000  # docs/08: cap output tokens per message


def token_usage(message: Message) -> TokenUsage:
    usage = message.usage
    created = usage.cache_creation
    write_5m = created.ephemeral_5m_input_tokens if created else 0
    write_1h = created.ephemeral_1h_input_tokens if created else 0
    if created is None and usage.cache_creation_input_tokens:
        write_5m = usage.cache_creation_input_tokens
    return TokenUsage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_input_tokens=usage.cache_read_input_tokens or 0,
        cache_write_5m_tokens=write_5m or 0,
        cache_write_1h_tokens=write_1h or 0,
    )


class AnthropicClient:
    """One instance per request or job: it carries who the calls are for."""

    def __init__(
        self,
        meter: Meter,
        ctx: UsageContext,
        settings: Settings | None = None,
        http_client: httpx2.AsyncClient | None = None,
        backoff_seconds: float = BACKOFF_SECONDS,
    ) -> None:
        settings = settings or get_settings()
        if settings.anthropic_api_key is None:
            raise ProviderNotConfigured("Anthropic is not configured", provider=PROVIDER)
        self.settings = settings
        self.meter = meter
        self.ctx = ctx
        self._backoff = backoff_seconds
        self._sdk = anthropic.AsyncAnthropic(
            api_key=settings.anthropic_api_key.get_secret_value(),
            max_retries=0,
            http_client=http_client,
        )

    async def create(
        self,
        *,
        messages: list[dict[str, Any]],
        max_tokens: int,
        model: str | None = None,
        system: str | None = None,
        **params: Any,
    ) -> Message:
        """messages.create with metering. `model` defaults to ANTHROPIC_MODEL_DEFAULT."""
        model = model or self.settings.anthropic_model_default
        max_tokens = min(max_tokens, MAX_OUTPUT_TOKENS)
        request: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "messages": messages}
        if system is not None:
            request["system"] = system
        request.update(params)

        prompt_chars = len(json.dumps([system, messages, params.get("tools")], default=str))
        estimate = estimate_usd(model, prompt_chars, max_tokens)
        reservation = await self.meter.reserve(
            self.ctx, PROVIDER, ENDPOINT, estimate, units={"model": model}
        )

        attempts: list[dict[str, object]] = []
        try:
            message = await self._call_with_retries(request, attempts)
        except _Failed as failed:
            units = {"model": model, "attempts": attempts}
            if failed.billable:
                await self.meter.settle_failed(reservation, failed.reason, None, units)
            else:
                await self.meter.release(reservation, failed.reason, units)
            raise failed.error from failed
        except BaseException:
            await self.meter.settle_failed(reservation, "unexpected error during call")
            raise

        usage = token_usage(message)
        actual = cost_usd(model, usage)
        await self.meter.settle(
            reservation,
            actual,
            units={
                "model": model,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cache_read_tokens": usage.cache_read_input_tokens,
                "cache_write_5m_tokens": usage.cache_write_5m_tokens,
                "cache_write_1h_tokens": usage.cache_write_1h_tokens,
                "stop_reason": message.stop_reason,
                "attempts": attempts,
            },
            request_id=message.id,
        )
        return message

    async def _call_with_retries(
        self, request: dict[str, Any], attempts: list[dict[str, object]]
    ) -> Message:
        for number in range(1, MAX_RETRIES + 2):
            try:
                message: Message = await self._sdk.messages.create(**request)
            except anthropic.APITimeoutError as exc:
                attempts.append({"number": number, "error": "timeout"})
                raise _Failed(
                    ProviderUnavailable("Anthropic did not answer in time", provider=PROVIDER),
                    billable=True,
                    reason="timeout after the request was sent",
                ) from exc
            except anthropic.APIConnectionError as exc:
                attempts.append({"number": number, "error": "connection"})
                if number <= MAX_RETRIES:
                    await self._sleep(number)
                    continue
                raise _Failed(
                    ProviderUnavailable("Could not reach Anthropic", provider=PROVIDER),
                    billable=False,
                    reason="connection error",
                ) from exc
            except anthropic.APIStatusError as exc:
                attempts.append({"number": number, "http_status": exc.status_code})
                retryable = exc.status_code == 429 or exc.status_code >= 500
                if retryable and number <= MAX_RETRIES:
                    await self._sleep(number)
                    continue
                raise _Failed(
                    _status_error(exc), billable=False, reason=f"HTTP {exc.status_code}"
                ) from exc
            attempts.append({"number": number, "ok": True})
            return message
        raise AssertionError("unreachable")

    async def _sleep(self, attempt_number: int) -> None:
        await asyncio.sleep(self._backoff * 2 ** (attempt_number - 1))


class _Failed(Exception):
    def __init__(self, error: ProviderError, *, billable: bool, reason: str) -> None:
        self.error = error
        self.billable = billable
        self.reason = reason
        super().__init__(reason)


def _status_error(exc: anthropic.APIStatusError) -> ProviderError:
    status = exc.status_code
    if status in (401, 403):
        return ProviderAuthFailed("Anthropic rejected our API key", provider=PROVIDER)
    if status == 429:
        return ProviderRateLimited(
            "Anthropic is rate limiting us. Try again in a minute.", provider=PROVIDER
        )
    if status >= 500:
        return ProviderUnavailable(
            "Anthropic is temporarily unavailable. Try again shortly.", provider=PROVIDER
        )
    return ProviderRequestInvalid(
        "Anthropic rejected the request", provider=PROVIDER, detail=str(exc.message)
    )
