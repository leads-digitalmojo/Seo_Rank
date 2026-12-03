"""The crawler's only way to fetch a URL: SSRF-checked, pinned, capped.

- Every hop (the first request and each redirect) is checked by UrlPolicy, which
  resolves DNS; we then connect to that exact address. The original host name
  is still sent as the Host header and as the TLS server name (SNI), so the
  certificate is verified for the real host.
- Redirects are followed by hand, at most 5.
- Bodies are read up to `max_bytes` after decompression (so a small gzip
  "bomb" cannot fill memory); the rest is dropped and `truncated` is set.
- Proxy settings from the environment are ignored (`trust_env=False`); a proxy
  would make the connection to an address we did not check.
"""

import time
from dataclasses import dataclass, field
from urllib.parse import urljoin

import httpx

from core.audit.url_policy import BlockedUrl, CheckedUrl, UrlPolicy

REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
MAX_REDIRECTS = 5
MAX_BYTES = 5 * 1024 * 1024
TIMEOUT_SECONDS = 15.0
MAX_CLIENTS = 32


@dataclass
class Hop:
    url: str
    status: int


@dataclass
class FetchResult:
    url: str  # the URL asked for
    final_url: str  # after redirects
    status: int  # final status; 0 when nothing was received
    headers: httpx.Headers = field(default_factory=httpx.Headers)
    body: bytes = b""
    truncated: bool = False
    elapsed_ms: int = 0
    redirects: list[Hop] = field(default_factory=list)  # each redirect response, in order
    error: str | None = None  # "blocked: ...", "timeout", "too many redirects", ...

    @property
    def content_type(self) -> str:
        value: str = self.headers.get("content-type", "")
        return value.split(";", 1)[0].strip().lower()

    def text(self) -> str:
        charset = "utf-8"
        for part in self.headers.get("content-type", "").split(";")[1:]:
            key, _, value = part.strip().partition("=")
            if key.lower() == "charset" and value:
                charset = value.strip("\"' ")
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


def _pinned_url(checked: CheckedUrl) -> str:
    """The same URL with the checked IP address in place of the host name."""
    ip = f"[{checked.ip}]" if ":" in checked.ip else checked.ip
    default = 443 if checked.parts.scheme == "https" else 80
    netloc = ip if checked.port == default else f"{ip}:{checked.port}"
    return checked.parts._replace(netloc=netloc, fragment="").geturl()


def _host_header(checked: CheckedUrl) -> str:
    host = f"[{checked.host}]" if ":" in checked.host else checked.host
    default = 443 if checked.parts.scheme == "https" else 80
    return host if checked.port == default else f"{host}:{checked.port}"


class SafeFetcher:
    """Use as `async with SafeFetcher(...) as fetcher:`."""

    def __init__(
        self,
        user_agent: str,
        policy: UrlPolicy | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = TIMEOUT_SECONDS,
        max_bytes: int = MAX_BYTES,
    ) -> None:
        self.user_agent = user_agent
        self.policy = policy or UrlPolicy()
        self.transport = transport
        self.timeout = timeout
        self.max_bytes = max_bytes
        # One client per host name: a pooled connection is tied to an IP address,
        # and two sites on the same address must not share a TLS connection.
        self._clients: dict[str, httpx.AsyncClient] = {}

    async def __aenter__(self) -> "SafeFetcher":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        clients, self._clients = list(self._clients.values()), {}
        for client in clients:
            await client.aclose()

    async def _client(self, host: str) -> httpx.AsyncClient:
        client = self._clients.get(host)
        if client is None:
            if len(self._clients) >= MAX_CLIENTS:  # many external hosts: close the oldest
                await self._clients.pop(next(iter(self._clients))).aclose()
            client = httpx.AsyncClient(
                transport=self.transport,
                trust_env=False,
                follow_redirects=False,
                timeout=self.timeout,
                headers={"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate"},
            )
            self._clients[host] = client
        return client

    async def fetch(self, url: str, method: str = "GET", follow: bool = True) -> FetchResult:
        """Never raises for network or policy problems: they come back in `error`."""
        result = FetchResult(url=url, final_url=url, status=0)
        started = time.monotonic()
        current = url
        seen = {url}
        try:
            for _ in range(MAX_REDIRECTS + 1):
                checked = await self.policy.check(current)
                status, headers, body, truncated = await self._once(checked, method)
                result.final_url, result.status, result.headers = current, status, headers
                if not (follow and status in REDIRECT_STATUSES and headers.get("location")):
                    result.body, result.truncated = body, truncated
                    return result
                result.redirects.append(Hop(current, status))
                current = urljoin(current, headers["location"].strip())
                if current in seen:
                    result.error = "redirect loop"
                    return result
                seen.add(current)
                if status == 303:
                    method = "GET"
            result.error = "too many redirects"
            return result
        except BlockedUrl as exc:
            result.error = f"blocked: {exc.reason}"
            return result
        except httpx.TimeoutException:
            result.error = "timeout"
            return result
        except httpx.HTTPError as exc:
            result.error = f"request failed: {type(exc).__name__}"
            return result
        except (UnicodeError, ValueError) as exc:  # a URL httpx cannot send
            result.error = f"invalid URL: {type(exc).__name__}"
            return result
        finally:
            result.elapsed_ms = int((time.monotonic() - started) * 1000)

    async def _once(
        self, checked: CheckedUrl, method: str
    ) -> tuple[int, httpx.Headers, bytes, bool]:
        client = await self._client(checked.host)
        request = client.build_request(
            method,
            _pinned_url(checked),
            headers={"Host": _host_header(checked)},
            extensions={"sni_hostname": checked.host},
        )
        response = await client.send(request, stream=True)
        try:
            if method == "HEAD" or response.status_code in REDIRECT_STATUSES:
                return response.status_code, response.headers, b"", False
            chunks: list[bytes] = []
            size = 0
            truncated = False
            async for chunk in response.aiter_bytes():
                chunks.append(chunk)
                size += len(chunk)
                if size > self.max_bytes:
                    truncated = True
                    break
            body = b"".join(chunks)[: self.max_bytes]
            return response.status_code, response.headers, body, truncated
        finally:
            await response.aclose()
