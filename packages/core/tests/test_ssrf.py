"""SSRF protection for the crawler (docs/07): every rule has a test here."""

import gzip
import os

import httpx
import pytest

from core.audit.fetch import SafeFetcher
from core.audit.url_policy import BlockedUrl, UrlPolicy

PUBLIC = "93.184.215.14"


def resolver_for(table: dict[str, list[str]]):
    calls: list[str] = []

    async def resolve(host: str, port: int) -> list[str]:
        calls.append(host)
        if host not in table:
            raise OSError("no such host")
        answer = table[host]
        # A list of lists is a sequence of answers over time (DNS rebinding).
        if answer and isinstance(answer[0], list):
            return answer.pop(0) if len(answer) > 1 else answer[0]  # type: ignore[return-value]
        return answer

    resolve.calls = calls  # type: ignore[attr-defined]
    return resolve


POLICY = UrlPolicy(resolver_for({"example.com": [PUBLIC]}))


@pytest.mark.parametrize(
    "url",
    [
        # Schemes and ports
        "file:///etc/passwd",
        "gopher://example.com/",
        "ftp://example.com/",
        "javascript:alert(1)",
        "http://example.com:8080/",
        "https://example.com:22/",
        # Credentials in the URL, including the user@host trick
        "http://user@example.com/",
        "http://example.com@127.0.0.1/",
        "http://user:pass@127.0.0.1/",
        # Internal names
        "http://localhost/",
        "http://localhost./",
        "http://LOCALHOST/",
        "http://app.localhost/",
        "http://metadata.google.internal/",
        "http://metadata/",
        "http://db.internal/",
        "http://printer.local/",
        "http://router.home.arpa/",
        # IPv4 written in forms the system resolver would accept
        "http://2130706433/",
        "http://0177.0.0.1/",
        "http://0x7f000001/",
        "http://0x7f.0.0.1/",
        "http://127.1/",
        # Private and special IPv4
        "http://127.0.0.1/",
        "http://127.255.255.254/",
        "http://10.0.0.1/",
        "http://172.16.0.1/",
        "http://172.31.255.255/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.0.1/",
        "http://0.0.0.0/",
        "http://100.64.0.1/",
        "http://100.100.100.200/",
        "http://224.0.0.1/",
        "http://255.255.255.255/",
        "http://198.18.0.1/",
        # IPv6: loopback, unspecified, unique local, link-local, metadata
        "http://[::1]/",
        "http://[::]/",
        "http://[fc00::1]/",
        "http://[fd12:3456::1]/",
        "http://[fd00:ec2::254]/",
        "http://[fe80::1]/",
        "http://[ff02::1]/",
        # IPv4 hidden inside IPv6
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:7f00:1]/",
        "http://[::ffff:169.254.169.254]/",
        "http://[2002:7f00:1::]/",  # 6to4 of 127.0.0.1
        "http://[64:ff9b::a00:1]/",  # NAT64 of 10.0.0.1
        "http://[2001:0:4136:e378:8000:63bf:3fff:fdd2]/",  # Teredo
        # Not URLs at all
        "http://",
        "not a url",
        "http://[::1/",
    ],
)
async def test_blocked(url: str) -> None:
    with pytest.raises(BlockedUrl):
        await POLICY.check(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/",
        "http://example.com/page?q=1#top",
        "https://EXAMPLE.com./",
        "http://8.8.8.8/",
        "http://172.15.0.1/",  # just outside 172.16/12
        "http://172.32.0.1/",
        "http://[2606:4700:4700::1111]/",
        "https://example.com:443/",
    ],
)
async def test_allowed(url: str) -> None:
    checked = await POLICY.check(url)
    assert checked.ip


async def test_name_resolving_to_a_private_address_is_blocked() -> None:
    policy = UrlPolicy(resolver_for({"evil.test": ["10.0.0.5"]}))
    with pytest.raises(BlockedUrl, match="private"):
        await policy.check("https://evil.test/")


async def test_any_private_answer_blocks_the_name() -> None:
    policy = UrlPolicy(resolver_for({"mixed.test": [PUBLIC, "127.0.0.1"]}))
    with pytest.raises(BlockedUrl):
        await policy.check("https://mixed.test/")


async def test_unresolvable_name_is_blocked() -> None:
    with pytest.raises(BlockedUrl, match="resolve"):
        await UrlPolicy(resolver_for({})).check("https://nowhere.test/")


async def test_dev_ports_only_when_allowed() -> None:
    with pytest.raises(BlockedUrl):
        await POLICY.check("http://example.com:8080/")
    policy = UrlPolicy(resolver_for({"example.com": [PUBLIC]}), extra_ports=[8080])
    assert (await policy.check("http://example.com:8080/")).port == 8080


# ---------- the fetcher ----------


class Site:
    """A fake internet: answers by Host header and records what was connected to."""

    def __init__(self, pages: dict[str, httpx.Response]) -> None:
        self.pages = pages
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = request.headers["host"] + request.url.raw_path.decode()
        return self.pages.get(key, httpx.Response(404, text="not found"))


def redirect(to: str, status: int = 301) -> httpx.Response:
    return httpx.Response(status, headers={"location": to})


def fetcher(site: Site, table: dict, max_bytes: int = 5 * 1024 * 1024) -> SafeFetcher:
    return SafeFetcher(
        "TestBot/1.0",
        UrlPolicy(resolver_for(table)),
        transport=httpx.MockTransport(site.handler),
        max_bytes=max_bytes,
    )


async def test_connects_to_the_checked_address_with_host_and_sni() -> None:
    site = Site({"example.com/": httpx.Response(200, text="hi")})
    async with fetcher(site, {"example.com": [PUBLIC]}) as f:
        result = await f.fetch("https://example.com/")
    assert result.status == 200 and result.body == b"hi"
    sent = site.requests[0]
    assert sent.url.host == PUBLIC  # pinned: no second DNS lookup by httpx
    assert sent.headers["host"] == "example.com"
    assert sent.extensions["sni_hostname"] == "example.com"  # certificate checked for the name
    assert sent.headers["user-agent"] == "TestBot/1.0"


async def test_dns_rebinding_uses_the_first_answer_and_rechecks_each_hop() -> None:
    # First lookup says public, the next says private: the first request goes to
    # the public address, and the redirect back to the same host is refused.
    table = {"rebind.test": [[PUBLIC], ["127.0.0.1"]]}
    site = Site({"rebind.test/": redirect("/admin")})
    async with fetcher(site, table) as f:
        result = await f.fetch("https://rebind.test/")
    assert [r.url.host for r in site.requests] == [PUBLIC]
    assert result.error is not None and result.error.startswith("blocked")


async def test_redirect_to_a_private_address_on_the_third_hop() -> None:
    site = Site(
        {
            "example.com/a": redirect("/b"),
            "example.com/b": redirect("https://other.test/c"),
            "other.test/c": redirect("http://169.254.169.254/latest/meta-data/"),
        }
    )
    async with fetcher(site, {"example.com": [PUBLIC], "other.test": ["8.8.4.4"]}) as f:
        result = await f.fetch("https://example.com/a")
    assert result.error == "blocked: private and internal addresses are not crawled"
    assert all(r.url.host != "169.254.169.254" for r in site.requests)
    assert [h.status for h in result.redirects] == [301, 301, 301]


@pytest.mark.parametrize(
    "target", ["file:///etc/passwd", "gopher://example.com/", "http://localhost/"]
)
async def test_redirect_to_a_forbidden_target(target: str) -> None:
    site = Site({"example.com/": redirect(target, 302)})
    async with fetcher(site, {"example.com": [PUBLIC]}) as f:
        result = await f.fetch("https://example.com/")
    assert result.error is not None and result.error.startswith("blocked")
    assert len(site.requests) == 1


async def test_at_most_five_redirects() -> None:
    pages = {f"example.com/{i}": redirect(f"/{i + 1}") for i in range(6)}
    pages["example.com/6"] = httpx.Response(200, text="end")
    site = Site(pages)
    async with fetcher(site, {"example.com": [PUBLIC]}) as f:
        too_many = await f.fetch("https://example.com/0")  # needs 6 redirects
        five = await f.fetch("https://example.com/1")  # needs 5
    assert too_many.error == "too many redirects"
    assert five.status == 200 and five.final_url == "https://example.com/6"


async def test_redirect_loop() -> None:
    site = Site({"example.com/a": redirect("/b"), "example.com/b": redirect("/a")})
    async with fetcher(site, {"example.com": [PUBLIC]}) as f:
        result = await f.fetch("https://example.com/a")
    assert result.error == "redirect loop"


async def test_body_is_capped_even_when_compressed() -> None:
    bomb = gzip.compress(b"0" * (3 * 1024 * 1024))  # about 3 KB on the wire
    site = Site(
        {"example.com/": httpx.Response(200, content=bomb, headers={"content-encoding": "gzip"})}
    )
    async with fetcher(site, {"example.com": [PUBLIC]}, max_bytes=1024 * 1024) as f:
        result = await f.fetch("https://example.com/")
    assert result.truncated and len(result.body) == 1024 * 1024


async def test_environment_proxies_are_ignored(monkeypatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.1:3128")
    monkeypatch.setenv("ALL_PROXY", "http://10.0.0.1:3128")
    site = Site({"example.com/": httpx.Response(200, text="direct")})
    async with fetcher(site, {"example.com": [PUBLIC]}) as f:
        result = await f.fetch("https://example.com/")
        assert all(not c.trust_env for c in f._clients.values())
    assert result.body == b"direct"


async def test_network_errors_come_back_as_errors() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with SafeFetcher(
        "TestBot/1.0",
        UrlPolicy(resolver_for({"example.com": [PUBLIC]})),
        transport=httpx.MockTransport(fail),
    ) as f:
        result = await f.fetch("https://example.com/")
    assert result.status == 0 and result.error == "request failed: ConnectError"


@pytest.mark.skipif(not os.environ.get("NETWORK_TESTS"), reason="set NETWORK_TESTS=1")
async def test_real_https_with_pinned_address_verifies_the_certificate() -> None:
    async with SafeFetcher("DhronaSEOBot/1.0 (test)") as f:
        result = await f.fetch("https://example.com/")
    assert result.status == 200, result.error


async def test_international_host_names_are_sent_in_ascii_form() -> None:
    seen: list[str] = []

    async def resolve(host: str, port: int) -> list[str]:
        seen.append(host)
        return [PUBLIC]

    checked = await UrlPolicy(resolve).check("https://bødk.dk/side")
    assert checked.host == "xn--bdk-0na.dk" and seen == ["xn--bdk-0na.dk"]
    site = Site({"xn--bdk-0na.dk/": httpx.Response(200, text="hej")})
    async with SafeFetcher(
        "TestBot/1.0", UrlPolicy(resolve), transport=httpx.MockTransport(site.handler)
    ) as f:
        result = await f.fetch("https://bødk.dk/")
    assert result.status == 200 and site.requests[0].headers["host"] == "xn--bdk-0na.dk"
