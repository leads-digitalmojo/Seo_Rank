"""Which URLs the crawler may fetch (SSRF protection, docs/07).

Every fetch the crawler makes (robots.txt, sitemaps, pages, external link
checks) goes through `UrlPolicy.check`, once per redirect hop:

1. Only http and https, only ports 80 and 443 (plus dev ports outside production),
   no user:password@ in the URL.
2. No internal host names (localhost, *.internal, metadata.google.internal, ...).
3. Resolve the name first, and refuse if ANY address it resolves to is not a
   public internet address (private, loopback, link-local, carrier NAT, cloud
   metadata, multicast, reserved), including IPv4 hidden inside IPv6 forms.
4. The caller then connects to the address returned here (it is "pinned"), so a
   second DNS answer cannot send the request somewhere else.
"""

import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], Awaitable[list[str]]]

DEFAULT_PORTS = frozenset({80, 443})
BLOCKED_HOSTNAMES = frozenset({"localhost", "metadata", "metadata.google.internal"})
BLOCKED_SUFFIXES = (".localhost", ".local", ".localdomain", ".internal", ".home.arpa", ".lan")
# Cloud metadata services (AWS/GCP/Azure, AWS over IPv6, Alibaba).
METADATA_IPS = frozenset(
    ipaddress.ip_address(a) for a in ("169.254.169.254", "fd00:ec2::254", "100.100.100.200")
)
CARRIER_NAT = ipaddress.ip_network("100.64.0.0/10")
NAT64 = ipaddress.ip_network("64:ff9b::/96")
# Hosts like "2130706433", "0x7f000001" or "127.1": numbers the system resolver
# would read as an IP address. No real top-level domain is a number.
_NUMERIC_LABEL = re.compile(r"^(0x[0-9a-f]*|[0-9]+)$")


class BlockedUrl(Exception):
    """The URL is not one the crawler may fetch. `reason` is safe to show."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class CheckedUrl:
    url: str
    parts: SplitResult
    host: str  # lowercased, no trailing dot, no brackets
    port: int
    ip: str  # the address to connect to


def is_public_ip(ip: IPAddress) -> bool:
    """True only for ordinary public internet addresses."""
    if isinstance(ip, ipaddress.IPv6Address):
        # IPv4 carried inside IPv6 is judged as the IPv4 address it reaches.
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            return is_public_ip(ip.sixtofour)
        if ip in NAT64:
            return is_public_ip(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if ip.teredo is not None:
            return False
    if ip in METADATA_IPS:
        return False
    if isinstance(ip, ipaddress.IPv4Address) and ip in CARRIER_NAT:
        return False
    return ip.is_global and not ip.is_multicast


def _host_ip(host: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


async def system_resolve(host: str, port: int) -> list[str]:
    """Every address the system resolver returns for `host`."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


class UrlPolicy:
    def __init__(
        self, resolver: Resolver = system_resolve, extra_ports: Iterable[int] = ()
    ) -> None:
        self.resolver = resolver
        self.allowed_ports = DEFAULT_PORTS | frozenset(extra_ports)

    def check_syntax(self, url: str) -> tuple[SplitResult, str, int]:
        """Checks that need no DNS lookup. Returns (parts, host, port)."""
        try:
            parts = urlsplit(url.strip())
            port = parts.port
        except ValueError as exc:
            raise BlockedUrl("not a valid URL") from exc
        if parts.scheme not in ("http", "https"):
            raise BlockedUrl("only http and https URLs can be crawled")
        if parts.username is not None or parts.password is not None or "@" in parts.netloc:
            raise BlockedUrl("URLs with a user name or password are not crawled")
        host = (parts.hostname or "").rstrip(".").lower()
        if not host:
            raise BlockedUrl("the URL has no host")
        try:
            # International names (bødk.dk) in their ASCII form (xn--bdk-ula.dk): what
            # DNS, the Host header and TLS use.
            host = host.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise BlockedUrl("the host name is not valid") from exc
        if port is None:
            port = 443 if parts.scheme == "https" else 80
        if port not in self.allowed_ports:
            raise BlockedUrl(f"port {port} is not allowed")
        if host in BLOCKED_HOSTNAMES or host.endswith(BLOCKED_SUFFIXES):
            raise BlockedUrl("internal host names are not crawled")
        literal = _host_ip(host)
        if literal is None and _NUMERIC_LABEL.match(host.rsplit(".", 1)[-1]):
            raise BlockedUrl("IP addresses written in this form are not crawled")
        if literal is not None and not is_public_ip(literal):
            raise BlockedUrl("private and internal addresses are not crawled")
        return parts, host, port

    async def check(self, url: str) -> CheckedUrl:
        """Full check, with DNS. Raises BlockedUrl."""
        parts, host, port = self.check_syntax(url)
        literal = _host_ip(host)
        if literal is not None:
            return CheckedUrl(url, parts, host, port, str(literal))
        try:
            addresses = await self.resolver(host, port)
        except (OSError, UnicodeError) as exc:
            raise BlockedUrl(f"could not resolve {host}") from exc
        if not addresses:
            raise BlockedUrl(f"could not resolve {host}")
        for address in addresses:
            ip = _host_ip(address.split("%", 1)[0])
            if ip is None or not is_public_ip(ip):
                raise BlockedUrl(f"{host} points to a private or internal address")
        return CheckedUrl(url, parts, host, port, addresses[0])
