"""robots.txt and sitemaps: what the crawler may fetch, and which pages the site lists."""

import time
import zlib
from collections import deque
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from protego import Protego

from core.audit.fetch import SafeFetcher
from core.audit.urls import is_internal, normalize_url

MAX_ROBOTS_BYTES = 500 * 1024  # what Google reads (RFC 9309 minimum)
MAX_SITEMAP_BYTES = 10 * 1024 * 1024
MAX_SITEMAP_DOCS = 50
MAX_SITEMAP_DEPTH = 3
SITEMAP_TIME_BUDGET = 60.0  # seconds for all sitemaps together; slow ones are skipped
MAX_CRAWL_DELAY = 10.0  # seconds; a longer Crawl-delay is capped and reported


@dataclass
class Robots:
    """Parsed robots.txt. A missing or unreadable robots.txt allows everything."""

    text: str | None
    user_agent: str
    _parser: Protego | None = None

    def __post_init__(self) -> None:
        if self.text is not None:
            self._parser = Protego.parse(self.text)

    def allowed(self, url: str) -> bool:
        return self._parser is None or bool(self._parser.can_fetch(url, self.user_agent))

    @property
    def crawl_delay(self) -> float | None:
        if self._parser is None:
            return None
        delay = self._parser.crawl_delay(self.user_agent)
        return float(delay) if delay is not None else None

    @property
    def sitemaps(self) -> list[str]:
        return list(self._parser.sitemaps) if self._parser is not None else []


async def fetch_robots(fetcher: SafeFetcher, origin: str, user_agent: str) -> Robots:
    result = await fetcher.fetch(f"{origin}/robots.txt")
    if result.error or result.status != 200:
        # 4xx: no rules. 5xx or no answer: Google treats the site as off-limits for
        # a while; we crawl anyway but only after the start URL check succeeded.
        return Robots(None, user_agent)
    return Robots(result.body[:MAX_ROBOTS_BYTES].decode("utf-8", "replace"), user_agent)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]  # drop the XML namespace


def _maybe_gunzip(body: bytes) -> bytes | None:
    """Sitemaps may be served as .xml.gz files. None if it unpacks to more than the cap."""
    if not body.startswith(b"\x1f\x8b"):
        return body
    unpacker = zlib.decompressobj(wbits=31)
    try:
        data = unpacker.decompress(body, MAX_SITEMAP_BYTES)
    except zlib.error:
        return None
    return None if unpacker.unconsumed_tail else data


def parse_sitemap(body: bytes, base: str) -> tuple[list[str], list[str]]:
    """(page URLs, nested sitemap URLs). Unparseable XML gives two empty lists."""
    try:
        root: Element = ElementTree.fromstring(body)
    except (ElementTree.ParseError, DefusedXmlException, ValueError):
        return [], []
    pages: list[str] = []
    nested: list[str] = []
    kind = _local(root.tag)
    for entry in root:
        loc = next((c.text for c in entry if _local(c.tag) == "loc" and c.text), None)
        url = normalize_url(loc, base) if loc else None
        if url is None:
            continue
        if kind == "sitemapindex" and _local(entry.tag) == "sitemap":
            nested.append(url)
        elif kind == "urlset" and _local(entry.tag) == "url":
            pages.append(url)
    return pages, nested


@dataclass
class SitemapResult:
    urls: list[str] = field(default_factory=list)
    documents_read: int = 0


async def fetch_sitemaps(
    fetcher: SafeFetcher, origin: str, robots: Robots, site_host: str, limit: int
) -> SitemapResult:
    """Page URLs on this site from the sitemaps robots.txt names, else /sitemap.xml."""
    start = robots.sitemaps or [f"{origin}/sitemap.xml"]
    queue: deque[tuple[str, int]] = deque((url, 0) for url in start)
    seen: set[str] = set()
    found: dict[str, None] = {}
    result = SitemapResult()
    deadline = time.monotonic() + SITEMAP_TIME_BUDGET
    while (
        queue
        and result.documents_read < MAX_SITEMAP_DOCS
        and len(found) < limit
        and time.monotonic() < deadline
    ):
        url, depth = queue.popleft()
        if url in seen or not is_internal(url, site_host):
            continue
        seen.add(url)
        fetched = await fetcher.fetch(url)
        result.documents_read += 1
        if fetched.error or fetched.status != 200 or fetched.truncated:
            continue
        body = _maybe_gunzip(fetched.body)
        if body is None:
            continue
        pages, nested = parse_sitemap(body, fetched.final_url)
        for page in pages:
            if is_internal(page, site_host):
                found.setdefault(page)
        if depth < MAX_SITEMAP_DEPTH:
            queue.extend((n, depth + 1) for n in nested)
    result.urls = list(found)[:limit]
    return result
