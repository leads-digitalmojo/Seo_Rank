"""DataForSEO HTTP client: auth, retries, concurrency limits and error mapping (docs/06).

Retry rules (CLAUDE.md rule 4: failed paid calls can still be billed):
- Retry only when DataForSEO certainly did not run the request: connection
  failures before anything was sent, HTTP 429/5xx, or a top-level rate-limit
  status (40202, 40209). At most MAX_RETRIES extra attempts, with backoff.
- Never retry after a read timeout: the request was sent and may be billed.
- Never retry non-idempotent posts (`retry=False`, used for SERP task_post).
- Every attempt is recorded and returned, so the caller logs it on the usage event.
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from weakref import WeakKeyDictionary

import httpx

from core.providers.errors import (
    ProviderAuthFailed,
    ProviderBalanceError,
    ProviderError,
    ProviderNotConfigured,
    ProviderRateLimited,
    ProviderRequestInvalid,
    ProviderUnavailable,
)
from core.settings import Settings, get_settings
from core.usage.metering import to_usd

logger = logging.getLogger(__name__)

PROVIDER = "dataforseo"
LIVE_URL = "https://api.dataforseo.com"
SANDBOX_URL = "https://sandbox.dataforseo.com"
TIMEOUT = httpx.Timeout(60.0, connect=10.0)  # Lighthouse, the slowest call, takes tens of seconds
MAX_RETRIES = 2
BACKOFF_SECONDS = 1.0
PER_CLIENT_CONCURRENCY = 4  # docs/06: at most 4 simultaneous calls per request
PER_PROCESS_CONCURRENCY = 8  # and a cap for the whole API or worker process

OK = 20000
TASK_CREATED = 20100
NO_RESULTS = 40102
# https://docs.dataforseo.com/v3/appendix/errors/ (also GET /v3/appendix/errors, free)
AUTH_CODES = {40100, 40104, 40207}
BALANCE_CODES = {40200, 40201, 40203, 40204, 40210}
RATE_LIMIT_CODES = {40202, 40209}
UPSTREAM_CODES = {40101, 40103, 50000, 50001, 50301, 50302, 50303, 50304, 50401, 50402}

_process_limits: "WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = (
    WeakKeyDictionary()
)


def _process_limit() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    if loop not in _process_limits:
        _process_limits[loop] = asyncio.Semaphore(PER_PROCESS_CONCURRENCY)
    return _process_limits[loop]


@dataclass
class Attempt:
    number: int
    http_status: int | None = None
    status_code: int | None = None  # DataForSEO's top-level status_code
    error: str | None = None
    ms: int = 0

    def as_dict(self) -> dict[str, object]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class CallResult:
    """A parsed response plus what it took to get it."""

    body: dict[str, Any]
    attempts: list[Attempt] = field(default_factory=list)

    @property
    def cost_usd(self) -> Decimal:
        """Total cost DataForSEO reports for this request (sum over its tasks)."""
        return to_usd(self.body.get("cost") or 0)


class CallFailed(Exception):
    """The request failed. `billable` says whether DataForSEO may have charged for it."""

    def __init__(
        self,
        error: ProviderError,
        *,
        billable: bool,
        attempts: list[Attempt],
        cost_usd: Decimal | None = None,
    ) -> None:
        self.error = error
        self.billable = billable
        self.attempts = attempts
        self.cost_usd = cost_usd
        super().__init__(str(error))


class DataForSeoClient:
    """Thin async client. One instance per request or job (its concurrency cap is per instance)."""

    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        backoff_seconds: float = BACKOFF_SECONDS,
    ) -> None:
        settings = settings or get_settings()
        if not settings.dataforseo_login or settings.dataforseo_password is None:
            raise ProviderNotConfigured("DataForSEO is not configured", provider=PROVIDER)
        self._auth = httpx.BasicAuth(
            settings.dataforseo_login, settings.dataforseo_password.get_secret_value()
        )
        self.base_url = SANDBOX_URL if settings.dataforseo_mode == "sandbox" else LIVE_URL
        self._transport = transport
        self._backoff = backoff_seconds
        self._limit = asyncio.Semaphore(PER_CLIENT_CONCURRENCY)

    async def post(
        self, path: str, tasks: list[dict[str, Any]], *, retry: bool = True
    ) -> CallResult:
        return await self._request("POST", path, tasks, retry=retry)

    async def get(self, path: str) -> CallResult:
        return await self._request("GET", path, None, retry=True)

    async def _request(
        self, method: str, path: str, payload: list[dict[str, Any]] | None, *, retry: bool
    ) -> CallResult:
        attempts: list[Attempt] = []
        max_attempts = 1 + (MAX_RETRIES if retry else 0)
        async with self._limit, _process_limit(), self._http() as http:
            for number in range(1, max_attempts + 1):
                attempt = Attempt(number)
                attempts.append(attempt)
                started = time.monotonic()
                try:
                    response = await http.request(method, path, json=payload)
                except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
                    # Nothing reached DataForSEO, so nothing was billed.
                    attempt.error = type(exc).__name__
                    attempt.ms = _ms(started)
                    if number < max_attempts:
                        await self._sleep(number)
                        continue
                    raise CallFailed(
                        ProviderUnavailable(
                            "Could not reach DataForSEO", provider=PROVIDER, detail=str(exc)
                        ),
                        billable=False,
                        attempts=attempts,
                    ) from exc
                except httpx.HTTPError as exc:
                    # Sent, then timed out or broke: it may have run and been billed. No retry.
                    attempt.error = type(exc).__name__
                    attempt.ms = _ms(started)
                    timed_out = isinstance(exc, httpx.TimeoutException)
                    message = (
                        "DataForSEO did not answer in time"
                        if timed_out
                        else "DataForSEO's answer could not be read"
                    )
                    raise CallFailed(
                        ProviderUnavailable(message, provider=PROVIDER, detail=str(exc)),
                        billable=True,
                        attempts=attempts,
                    ) from exc

                attempt.ms = _ms(started)
                attempt.http_status = response.status_code
                body = _json(response)
                status = body.get("status_code") if body else None
                attempt.status_code = status if isinstance(status, int) else None

                retryable = response.status_code == 429 or response.status_code >= 500
                retryable = retryable or attempt.status_code in RATE_LIMIT_CODES
                if retryable and number < max_attempts:
                    await self._sleep(number)
                    continue

                if response.status_code >= 400 or body is None:
                    raise _http_failure(response.status_code, body, attempts)
                if attempt.status_code != OK:
                    raise _status_failure(body, attempts)
                return CallResult(body, attempts)
        raise AssertionError("unreachable")

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            auth=self._auth,
            timeout=TIMEOUT,
            transport=self._transport,
            headers={"Accept-Encoding": "gzip"},
        )

    async def _sleep(self, attempt_number: int) -> None:
        await asyncio.sleep(self._backoff * 2 ** (attempt_number - 1))


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _json(response: httpx.Response) -> dict[str, Any] | None:
    try:
        data = response.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def classify(status_code: int | None, message: str) -> tuple[ProviderError, bool]:
    """Map a DataForSEO status code to our error, and whether a retry could help."""
    text = message or "DataForSEO request failed"
    if status_code in AUTH_CODES:
        return ProviderAuthFailed(
            "DataForSEO rejected our credentials", provider=PROVIDER, detail=text
        ), False
    if status_code in BALANCE_CODES:
        return ProviderBalanceError(
            "The DataForSEO account balance or spending limit needs attention",
            provider=PROVIDER,
            detail=text,
        ), False
    if status_code in RATE_LIMIT_CODES:
        return ProviderRateLimited(
            "DataForSEO is rate limiting us. Try again in a minute.",
            provider=PROVIDER,
            detail=text,
        ), True
    if status_code in UPSTREAM_CODES or (status_code or 0) >= 50000:
        return ProviderUnavailable(
            "DataForSEO is temporarily unavailable. Try again shortly.",
            provider=PROVIDER,
            detail=text,
        ), True
    # The vendor's text stays in `detail` (logged, and kept on the usage event), not the message.
    return ProviderRequestInvalid(
        "DataForSEO rejected the request. Check the input and try again.",
        provider=PROVIDER,
        detail=text,
    ), False


def _status_failure(body: dict[str, Any], attempts: list[Attempt]) -> CallFailed:
    """The whole request failed (top-level status_code is not 20000)."""
    status = body.get("status_code")
    error, _ = classify(
        status if isinstance(status, int) else None, str(body.get("status_message"))
    )
    cost = to_usd(body.get("cost") or 0)
    return CallFailed(error, billable=cost > 0, attempts=attempts, cost_usd=cost)


def _http_failure(
    http_status: int, body: dict[str, Any] | None, attempts: list[Attempt]
) -> CallFailed:
    if http_status in (401, 403):
        error: ProviderError = ProviderAuthFailed(
            "DataForSEO rejected our credentials", provider=PROVIDER, detail=f"HTTP {http_status}"
        )
    elif http_status == 402:
        error = ProviderBalanceError(
            "The DataForSEO account balance needs attention", provider=PROVIDER
        )
    elif http_status == 429:
        error = ProviderRateLimited(
            "DataForSEO is rate limiting us. Try again in a minute.", provider=PROVIDER
        )
    elif http_status >= 500:
        error = ProviderUnavailable(
            "DataForSEO is temporarily unavailable. Try again shortly.",
            provider=PROVIDER,
            detail=f"HTTP {http_status}",
        )
    else:
        error = ProviderRequestInvalid(
            "DataForSEO rejected the request", provider=PROVIDER, detail=f"HTTP {http_status}"
        )
    cost = to_usd((body or {}).get("cost") or 0)
    return CallFailed(error, billable=cost > 0, attempts=attempts, cost_usd=cost)
