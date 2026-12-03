"""Run one site audit (docs/07): discover, crawl, check links, Lighthouse, issues, score.

The job runs in the worker. It is safe to run again for the same audit (Arq
retries it if the worker dies): pages and links already saved are kept and the
crawl continues from them, and pages that already have Lighthouse scores are
not paid for twice.

Progress is saved every few pages; `last_progress_at` is the heartbeat the
sweeper uses. Cancelling (or the sweeper failing the audit) changes `status`,
which the job sees at its next save and stops.
"""

import asyncio
import gzip
import json
import logging
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.audit.analyzer import Link, analyze
from core.audit.discovery import MAX_CRAWL_DELAY, Robots, fetch_robots, fetch_sitemaps
from core.audit.fetch import FetchResult, SafeFetcher
from core.audit.issues import (
    BrokenLink,
    Issue,
    PageRecord,
    audit_score,
    duplicate_issues,
    link_issues,
    orphan_issues,
    page_issues,
)
from core.audit.url_policy import BlockedUrl, UrlPolicy
from core.audit.urls import is_internal, looks_like_page, normalize_url
from core.db.models import (
    Audit,
    AuditIssue,
    AuditLighthouse,
    AuditLink,
    AuditPage,
    AuditStatus,
    Profile,
    Project,
)
from core.email.zeptomail import EmailMessage, send_email
from core.providers.base import SeoDataProvider
from core.providers.errors import BudgetExceeded, ProviderError
from core.settings import Settings
from core.storage import Storage, audit_prefix
from core.usage.metering import UsageContext

logger = logging.getLogger(__name__)

FEATURE = "site_audit"
MAX_DEPTH = 10
CONCURRENCY = 4
REQUEST_INTERVAL = 0.5  # seconds between requests to the site: 2 a second (docs/07)
SAVE_EVERY = 20  # pages
MAX_LINKS_PER_PAGE = 1000
MAX_ROBOTS_ROWS = 1000
SITEMAP_FACTOR = 5  # read up to 5 x max_pages sitemap URLs (for orphan checks)
BLOCKED_STREAK = 5  # this many 403/429 answers in a row: the site blocks us
MAX_EXTERNAL_CHECKS = 500
EXTERNAL_CONCURRENCY = 8  # different sites mostly; each host still has its own throttle
EXTERNAL_TIMEOUT = 8.0  # seconds; social sites often hang on bots, and a link check is a yes/no
EXTERNAL_HEARTBEAT_EVERY = 10  # links: keeps progress moving and the sweeper away
EXTERNAL_MAX_BYTES = 64 * 1024
STALE_RUNNING = timedelta(minutes=30)
STALE_QUEUED = timedelta(hours=1)
CRAWL_SHARE = 80  # progress 0..80 while crawling, then links, Lighthouse, issues
BOT_CHALLENGE_MARKERS = (
    "just a moment...",
    "attention required! | cloudflare",
    "cf-browser-verification",
    "checking your browser",
    "verifying you are human",
)

FetcherFactory = Callable[..., SafeFetcher]
ProviderFactory = Callable[[UsageContext], SeoDataProvider]


class CrawlFailed(Exception):
    """The audit cannot run (start URL unreachable, blocked, off-site). Shown to users."""


@dataclass
class AuditDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    settings: Settings
    fetcher_factory: FetcherFactory
    provider_factory: ProviderFactory | None = None
    storage: Storage | None = None
    request_interval: float = REQUEST_INTERVAL


def default_fetcher_factory(settings: Settings) -> FetcherFactory:
    def build(max_bytes: int = 5 * 1024 * 1024, timeout: float = 15.0) -> SafeFetcher:
        policy = UrlPolicy(extra_ports=settings.crawler_extra_ports)
        return SafeFetcher(
            settings.crawler_user_agent, policy, timeout=timeout, max_bytes=max_bytes
        )

    return build


def _now() -> datetime:
    return datetime.now(UTC)


class Throttle:
    """At most one request every `interval` seconds, shared by all crawl workers."""

    def __init__(self, interval: float) -> None:
        self.interval = interval
        self._next = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.interval
        if delay > 0:
            await asyncio.sleep(delay)

    def slow_down(self) -> None:
        self.interval = min(max(self.interval * 2, 1.0), MAX_CRAWL_DELAY)


def is_bot_block(result: FetchResult) -> bool:
    """A refusal aimed at crawlers rather than a missing page."""
    if result.status in (401, 403, 429):
        return True
    if result.status in (200, 202, 503):
        snippet = result.body[:4096].decode("utf-8", "replace").lower()
        return any(marker in snippet for marker in BOT_CHALLENGE_MARKERS)
    return False


def _is_html(result: FetchResult) -> bool:
    if result.content_type in ("text/html", "application/xhtml+xml"):
        return True
    return not result.content_type and result.body.lstrip()[:1] == b"<"


@dataclass
class AuditInfo:
    id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID
    start_url: str
    max_pages: int
    lighthouse_pages: int
    created_by: uuid.UUID | None
    domain: str


@dataclass
class PendingPage:
    row: dict[str, Any]
    links: list[Link]
    html: bytes | None


@dataclass
class Crawl:
    """State of one crawl in memory. Saved to the database every SAVE_EVERY pages."""

    info: AuditInfo
    site_host: str
    robots: Robots
    sitemap: set[str]
    seen: set[str] = field(default_factory=set)
    queue: deque[tuple[str, int]] = field(default_factory=deque)
    sitemap_queue: deque[str] = field(default_factory=deque)
    visits: int = 0  # page rows started (the page limit counts these; a redirect is two)
    saved_pages: int = 0
    robots_rows: int = 0
    in_flight: int = 0
    blocked_streak: int = 0
    site_blocked: bool = False
    stopped: bool = False  # cancelled or failed from outside
    hit_page_limit: bool = False
    buffer: list[PendingPage] = field(default_factory=list)

    def next_url(self) -> tuple[str, int] | None:
        if self.queue:
            return self.queue.popleft()
        while self.sitemap_queue:
            url = self.sitemap_queue.popleft()
            if url not in self.seen:
                self.seen.add(url)
                return url, 1
        return None

    def add_link_target(self, url: str, depth: int) -> None:
        if depth > MAX_DEPTH or url in self.seen or not looks_like_page(url):
            return
        if not is_internal(url, self.site_host):
            return
        self.seen.add(url)
        self.queue.append((url, depth))


# ---------- entry points ----------


async def run_audit(deps: AuditDeps, audit_id: uuid.UUID) -> None:
    info = await _start(deps, audit_id)
    if info is None:
        return
    try:
        crawl = await _crawl(deps, info)
        if crawl.stopped:
            return
        await _check_external_links(deps, info)
        if info.lighthouse_pages > 0:
            await _lighthouse(deps, info)
        done = await _finish(deps, info, crawl)
        if done:
            await _email_done(deps, info)
    except CrawlFailed as exc:
        await _fail(deps, info.id, str(exc))
    except Exception:
        logger.exception("site audit %s failed", info.id)
        await _fail(deps, info.id, "The audit stopped because of an internal error.")


async def sweep_stale_audits(
    sessionmaker: async_sessionmaker[AsyncSession], now: datetime | None = None
) -> int:
    """Fail audits that stopped making progress (worker died) or never started."""
    now = now or _now()
    async with sessionmaker() as session:
        running = await session.execute(
            update(Audit)
            .where(
                Audit.status == AuditStatus.running,
                Audit.last_progress_at < now - STALE_RUNNING,
            )
            .values(
                status=AuditStatus.failed,
                error="The audit stopped responding (no progress for 30 minutes).",
                finished_at=now,
            )
        )
        queued = await session.execute(
            update(Audit)
            .where(Audit.status == AuditStatus.queued, Audit.created_at < now - STALE_QUEUED)
            .values(
                status=AuditStatus.failed,
                error="The audit never started. Is the worker running?",
                finished_at=now,
            )
        )
        await session.commit()
    return int(running.rowcount or 0) + int(queued.rowcount or 0)  # type: ignore[attr-defined]


# ---------- start, fail, progress ----------


async def _start(deps: AuditDeps, audit_id: uuid.UUID) -> AuditInfo | None:
    async with deps.sessionmaker() as session:
        audit = await session.get(Audit, audit_id)
        if audit is None or audit.status not in (AuditStatus.queued, AuditStatus.running):
            return None
        project = await session.get(Project, audit.project_id)
        assert project is not None and project.org_id == audit.org_id
        now = _now()
        audit.status = AuditStatus.running
        audit.started_at = audit.started_at or now
        audit.last_progress_at = now
        await session.commit()
        return AuditInfo(
            id=audit.id,
            org_id=audit.org_id,
            project_id=audit.project_id,
            start_url=audit.start_url,
            max_pages=audit.max_pages,
            lighthouse_pages=audit.lighthouse_pages,
            created_by=audit.created_by,
            domain=project.domain,
        )


async def _fail(deps: AuditDeps, audit_id: uuid.UUID, message: str) -> None:
    async with deps.sessionmaker() as session:
        await session.execute(
            update(Audit)
            .where(Audit.id == audit_id, Audit.status == AuditStatus.running)
            .values(status=AuditStatus.failed, error=message, finished_at=_now())
        )
        await session.commit()


async def _heartbeat(deps: AuditDeps, info: AuditInfo, **values: Any) -> bool:
    """Save progress. False when the audit is no longer running (cancelled/failed)."""
    async with deps.sessionmaker() as session:
        result = await session.execute(
            update(Audit)
            .where(Audit.id == info.id, Audit.status == AuditStatus.running)
            .values(last_progress_at=_now(), **values)
        )
        await session.commit()
    return bool(result.rowcount)  # type: ignore[attr-defined]


# ---------- crawl ----------


async def _crawl(deps: AuditDeps, info: AuditInfo) -> Crawl:
    ua_token = deps.settings.crawler_user_agent.split("/", 1)[0]
    async with deps.fetcher_factory() as fetcher:
        try:
            UrlPolicy().check_syntax(info.start_url)
        except BlockedUrl as exc:
            raise CrawlFailed(f"The start URL cannot be crawled: {exc.reason}.") from exc
        first = await fetcher.fetch(info.start_url)
        if first.error and first.error.startswith("blocked"):
            raise CrawlFailed(f"The start URL cannot be crawled: {first.error[9:]}.")
        if first.status == 0:
            raise CrawlFailed(f"Could not reach {info.start_url} ({first.error}).")
        if is_bot_block(first):
            raise CrawlFailed(
                f"The site blocks crawlers (HTTP {first.status} on the start URL). "
                "Allow DhronaSEOBot, or try again later."
            )
        final = normalize_url(first.final_url) or info.start_url
        if not is_internal(final, info.domain, include_subdomains=True):
            raise CrawlFailed(f"The start URL redirects to another site ({final}).")
        parts = urlsplit(final)
        origin = f"{parts.scheme}://{parts.netloc}"
        site_host = parts.hostname or info.domain

        robots = await fetch_robots(fetcher, origin, ua_token)
        sitemap = await fetch_sitemaps(
            fetcher, origin, robots, site_host, info.max_pages * SITEMAP_FACTOR
        )
        crawl = Crawl(info, site_host, robots, set(sitemap.urls))
        delay = min(robots.crawl_delay or 0.0, MAX_CRAWL_DELAY)
        throttle = Throttle(max(deps.request_interval, delay))

        await _resume(deps, crawl)
        start = normalize_url(info.start_url) or info.start_url
        if start not in crawl.seen:
            crawl.seen.add(start)
            crawl.visits += 1
            await _record(deps, crawl, start, 0, first)
        crawl.sitemap_queue.extend(u for u in sitemap.urls if u not in crawl.seen)

        lock = asyncio.Lock()
        await asyncio.gather(
            *(_crawl_worker(deps, crawl, fetcher, throttle, lock) for _ in range(CONCURRENCY))
        )
        await _save(deps, crawl, lock, final=True)
    return crawl


async def _resume(deps: AuditDeps, crawl: Crawl) -> None:
    """Pick up pages saved by an earlier run of this job."""
    info = crawl.info
    async with deps.sessionmaker() as session:
        rows = (
            await session.execute(
                select(
                    AuditPage.url,
                    AuditPage.final_url,
                    AuditPage.depth,
                    AuditPage.blocked_by_robots,
                ).where(AuditPage.org_id == info.org_id, AuditPage.audit_id == info.id)
            )
        ).all()
        if not rows:
            return
        for url, final_url, _, blocked in rows:
            crawl.seen.add(url)
            if final_url:
                crawl.seen.add(final_url)
            if blocked:
                crawl.robots_rows += 1
            else:
                crawl.saved_pages += 1
        crawl.visits = crawl.saved_pages
        targets = await session.execute(
            select(AuditLink.to_url, func.min(AuditPage.depth))
            .join(AuditPage, AuditPage.id == AuditLink.from_page_id)
            .where(
                AuditLink.org_id == info.org_id,
                AuditLink.audit_id == info.id,
                AuditLink.is_internal.is_(True),
            )
            .group_by(AuditLink.to_url)
        )
        for to_url, depth in targets.all():
            crawl.add_link_target(to_url, depth + 1)
    logger.info("audit %s resumes after %s saved pages", info.id, crawl.saved_pages)


async def _crawl_worker(
    deps: AuditDeps, crawl: Crawl, fetcher: SafeFetcher, throttle: Throttle, lock: asyncio.Lock
) -> None:
    while not crawl.stopped and not crawl.site_blocked:
        item = crawl.next_url()
        if item is None:
            if crawl.in_flight == 0:
                return
            await asyncio.sleep(0.05)  # another worker may still add links
            continue
        url, depth = item
        if not crawl.robots.allowed(url):
            if crawl.robots_rows < MAX_ROBOTS_ROWS:
                crawl.robots_rows += 1
                crawl.buffer.append(PendingPage(_robots_row(crawl, url, depth), [], None))
            continue
        if crawl.visits >= crawl.info.max_pages:
            crawl.hit_page_limit = True
            return
        crawl.visits += 1
        crawl.in_flight += 1
        try:
            await throttle.wait()
            result = await fetcher.fetch(url)
            if result.status == 429:
                throttle.slow_down()
            await _record(deps, crawl, url, depth, result)
        finally:
            crawl.in_flight -= 1
        if len(crawl.buffer) >= SAVE_EVERY:
            await _save(deps, crawl, lock)


# Every page row has every column (one multi-row INSERT needs the same keys).
PAGE_DEFAULTS: dict[str, Any] = {
    "final_url": None,
    "status_code": None,
    "fetch_error": None,
    "redirects": [],
    "content_type": None,
    "is_html": False,
    "title": None,
    "meta_description": None,
    "h1_count": 0,
    "word_count": 0,
    "canonical": None,
    "noindex": False,
    "response_ms": 0,
    "size_bytes": 0,
    "images_missing_alt": 0,
    "mixed_content": 0,
    "javascript_shell": False,
    "blocked_by_robots": False,
    "links_out": 0,
    "content_hash": None,
}


def _base_row(crawl: Crawl, url: str, depth: int) -> dict[str, Any]:
    return {
        **PAGE_DEFAULTS,
        "id": uuid.uuid4(),
        "org_id": crawl.info.org_id,
        "audit_id": crawl.info.id,
        "url": url,
        "depth": depth,
        "in_sitemap": url in crawl.sitemap,
    }


def _robots_row(crawl: Crawl, url: str, depth: int) -> dict[str, Any]:
    return {**_base_row(crawl, url, depth), "blocked_by_robots": True}


async def _record(deps: AuditDeps, crawl: Crawl, url: str, depth: int, result: FetchResult) -> None:
    """Turn one fetch into page rows: a redirect row for `url` when it redirected,
    and a row for the page it landed on (if that page is on this site)."""
    if is_bot_block(result):
        crawl.blocked_streak += 1
        if crawl.blocked_streak >= BLOCKED_STREAK:
            crawl.site_blocked = True
    else:
        crawl.blocked_streak = 0

    if not result.redirects:
        # Build the page before touching the buffer: `_save` may swap the buffer
        # while we wait for the analysis, and the page must go into the new one.
        content = await _content_page(crawl, url, depth, result)
        crawl.buffer.append(content)
        return
    redirect_row = {
        **_base_row(crawl, url, depth),
        "status_code": result.redirects[0].status,
        "redirects": [hop.url for hop in result.redirects],
        "final_url": result.final_url,
        "fetch_error": result.error,
        "response_ms": result.elapsed_ms,
    }
    crawl.buffer.append(PendingPage(redirect_row, [], None))
    landed = normalize_url(result.final_url)
    if (
        result.error is None
        and landed is not None
        and is_internal(landed, crawl.site_host)
        and landed not in crawl.seen
    ):
        # The landing page is a second page row, so it counts toward the page limit.
        if crawl.visits >= crawl.info.max_pages:
            crawl.hit_page_limit = True
            return
        crawl.visits += 1
        crawl.seen.add(landed)
        content = await _content_page(crawl, landed, depth, result)
        crawl.buffer.append(content)


async def _content_page(crawl: Crawl, url: str, depth: int, result: FetchResult) -> PendingPage:
    row = {
        **_base_row(crawl, url, depth),
        "status_code": result.status,
        "fetch_error": result.error,
        "content_type": result.content_type or None,
        "response_ms": result.elapsed_ms,
        "size_bytes": len(result.body),
    }
    if not (200 <= result.status < 300 and _is_html(result)):
        return PendingPage(row, [], None)
    facts = await asyncio.to_thread(
        analyze, result.text(), url, crawl.site_host, result.headers.get("x-robots-tag")
    )
    links = facts.links[:MAX_LINKS_PER_PAGE]
    row.update(
        is_html=True,
        title=facts.title,
        meta_description=facts.meta_description,
        h1_count=facts.h1_count,
        word_count=facts.word_count,
        canonical=facts.canonical,
        noindex=facts.noindex,
        images_missing_alt=facts.images_missing_alt,
        mixed_content=len(facts.mixed_content),
        javascript_shell=facts.javascript_shell,
        content_hash=facts.content_hash,
        links_out=len(links),
    )
    for link in links:
        if link.internal:
            crawl.add_link_target(link.url, depth + 1)
    return PendingPage(row, links, result.body)


async def _save(deps: AuditDeps, crawl: Crawl, lock: asyncio.Lock, final: bool = False) -> None:
    """Write buffered pages and their links, then the heartbeat. Pages saved by an
    earlier run of the job (same URL) are skipped, and so are their links."""
    async with lock:
        pending, crawl.buffer = crawl.buffer, []
        info = crawl.info
        if pending:
            async with deps.sessionmaker() as session:
                inserted = set(
                    (
                        await session.scalars(
                            insert(AuditPage)
                            .values([p.row for p in pending])
                            .on_conflict_do_nothing(index_elements=["audit_id", "url"])
                            .returning(AuditPage.id)
                        )
                    ).all()
                )
                link_rows = [
                    {
                        "id": uuid.uuid4(),
                        "org_id": info.org_id,
                        "audit_id": info.id,
                        "from_page_id": p.row["id"],
                        "to_url": link.url,
                        "is_internal": link.internal,
                        "nofollow": link.nofollow,
                    }
                    for p in pending
                    if p.row["id"] in inserted
                    for link in p.links
                ]
                for start in range(0, len(link_rows), 1000):
                    await session.execute(
                        insert(AuditLink)
                        .values(link_rows[start : start + 1000])
                        .on_conflict_do_nothing(index_elements=["from_page_id", "to_url"])
                    )
                await session.commit()
            crawl.saved_pages += sum(
                1 for p in pending if p.row["id"] in inserted and not p.row.get("blocked_by_robots")
            )
            await _store_html(deps, info, [p for p in pending if p.row["id"] in inserted])
        progress = min(CRAWL_SHARE, crawl.saved_pages * CRAWL_SHARE // max(info.max_pages, 1))
        if not await _heartbeat(deps, info, pages_crawled=crawl.saved_pages, progress=progress):
            crawl.stopped = True


async def _store_html(deps: AuditDeps, info: AuditInfo, pages: list[PendingPage]) -> None:
    if deps.storage is None:
        return
    prefix = audit_prefix(info.org_id, info.project_id, info.id)
    keys: list[dict[str, Any]] = []
    for page in pages:
        if page.html is None:
            continue
        key = f"{prefix}/pages/{page.row['id']}.html.gz"
        try:
            await deps.storage.put(
                key, gzip.compress(page.html), "text/plain; charset=utf-8", "gzip"
            )
        except Exception:
            logger.warning("could not store page HTML for audit %s", info.id, exc_info=True)
            continue
        keys.append({"id": page.row["id"], "html_s3_key": key})
    if keys:
        async with deps.sessionmaker() as session:
            await session.execute(update(AuditPage), keys)
            await session.commit()


# ---------- external links ----------


def external_broken(status: int | None, error: str | None) -> bool:
    """Broken for sure: gone (404/410), server error, or the domain no longer exists.
    Timeouts and refusals (401/403/429/999) are not counted: many sites refuse bots."""
    if error:
        return error.startswith("blocked: could not resolve")
    return status is not None and (status in (404, 410) or 500 <= status <= 599)


async def _check_external_links(deps: AuditDeps, info: AuditInfo) -> None:
    async with deps.sessionmaker() as session:
        urls = (
            await session.scalars(
                select(AuditLink.to_url)
                .where(
                    AuditLink.org_id == info.org_id,
                    AuditLink.audit_id == info.id,
                    AuditLink.is_internal.is_(False),
                    AuditLink.status_code.is_(None),
                    AuditLink.check_error.is_(None),
                )
                .group_by(AuditLink.to_url)
                .limit(MAX_EXTERNAL_CHECKS)
            )
        ).all()
    if not urls:
        return
    gate = asyncio.Semaphore(EXTERNAL_CONCURRENCY)
    hosts: dict[str, Throttle] = {}
    done = 0

    async with deps.fetcher_factory(
        max_bytes=EXTERNAL_MAX_BYTES, timeout=EXTERNAL_TIMEOUT
    ) as fetcher:

        async def check(url: str) -> None:
            nonlocal done
            async with gate:
                try:
                    status, error = await _check_one(fetcher, hosts, deps, url)
                except Exception:  # one odd link must never stop the audit
                    logger.warning("external link check failed for %s", url, exc_info=True)
                    status, error = None, "check failed"
                async with deps.sessionmaker() as session:
                    await session.execute(
                        update(AuditLink)
                        .where(AuditLink.audit_id == info.id, AuditLink.to_url == url)
                        .values(status_code=status, check_error=error)
                    )
                    await session.commit()
                done += 1
                if done % EXTERNAL_HEARTBEAT_EVERY == 0:
                    await _heartbeat(deps, info, progress=CRAWL_SHARE + 10 * done // len(urls))

        await asyncio.gather(*(check(u) for u in urls))


async def _check_one(
    fetcher: SafeFetcher, hosts: dict[str, Throttle], deps: AuditDeps, url: str
) -> tuple[int | None, str | None]:
    host = urlsplit(url).hostname or ""
    await hosts.setdefault(host, Throttle(deps.request_interval)).wait()
    result = await fetcher.fetch(url, "HEAD")
    if result.status in (403, 405, 501) and not result.error:
        result = await fetcher.fetch(url)  # some servers refuse HEAD only
    return result.status or None, (result.error or "")[:200] or None


# ---------- Lighthouse ----------


async def _lighthouse(deps: AuditDeps, info: AuditInfo) -> None:
    """Scores for the start page and the shallowest healthy pages. Paid, metered."""
    if deps.provider_factory is None:
        return
    async with deps.sessionmaker() as session:
        pages = (
            await session.execute(
                select(AuditPage.id, AuditPage.url)
                .where(
                    AuditPage.org_id == info.org_id,
                    AuditPage.audit_id == info.id,
                    AuditPage.status_code.between(200, 299),
                    AuditPage.is_html.is_(True),
                    AuditPage.noindex.is_(False),
                )
                .order_by(AuditPage.depth, AuditPage.url)
                .limit(info.lighthouse_pages)
            )
        ).all()
        done = set(
            (
                await session.scalars(
                    select(AuditLighthouse.page_id).where(AuditLighthouse.audit_id == info.id)
                )
            ).all()
        )
    ctx = UsageContext(
        org_id=info.org_id, feature=FEATURE, user_id=info.created_by, project_id=info.project_id
    )
    provider = deps.provider_factory(ctx)
    for page_id, url in pages:
        if page_id in done:
            continue  # scored by an earlier run of this job: never pay twice
        if not await _heartbeat(deps, info, progress=CRAWL_SHARE + 12):
            return
        row: dict[str, Any] = {"org_id": info.org_id, "audit_id": info.id, "page_id": page_id}
        try:
            result = await provider.lighthouse(url)
        except BudgetExceeded as exc:
            await _save_lighthouse(deps, info, {**row, "url": url, "error": str(exc)})
            return
        except ProviderError as exc:
            await _save_lighthouse(deps, info, {**row, "url": url, "error": str(exc)[:500]})
            continue
        key = None
        if deps.storage is not None and result.raw:
            prefix = audit_prefix(info.org_id, info.project_id, info.id)
            key = f"{prefix}/lighthouse/{page_id}.json.gz"
            try:
                data = gzip.compress(json.dumps(result.raw).encode())
                await deps.storage.put(key, data, "application/json", "gzip")
            except Exception:
                logger.warning("could not store Lighthouse report", exc_info=True)
                key = None
        await _save_lighthouse(
            deps,
            info,
            {
                **row,
                "url": url,
                "performance": result.performance,
                "seo": result.seo,
                "accessibility": result.accessibility,
                "best_practices": result.best_practices,
                "cost_usd": result.cost_usd,
                "data_s3_key": key,
            },
        )


async def _save_lighthouse(deps: AuditDeps, info: AuditInfo, row: dict[str, Any]) -> None:
    async with deps.sessionmaker() as session:
        await session.execute(
            insert(AuditLighthouse)
            .values(id=uuid.uuid4(), **row)
            .on_conflict_do_nothing(index_elements=["audit_id", "page_id"])
        )
        if row.get("cost_usd"):
            await session.execute(
                update(Audit)
                .where(Audit.id == info.id)
                .values(cost_usd=Audit.cost_usd + row["cost_usd"])
            )
        await session.commit()


# ---------- issues, score, finish ----------


async def _finish(deps: AuditDeps, info: AuditInfo, crawl: Crawl) -> bool:
    """Compute issues and the score from what was saved. True if the audit is now done."""
    async with deps.sessionmaker() as session:
        rows = (
            await session.scalars(
                select(AuditPage).where(
                    AuditPage.org_id == info.org_id, AuditPage.audit_id == info.id
                )
            )
        ).all()
        links = (
            await session.execute(
                select(
                    AuditLink.from_page_id,
                    AuditLink.to_url,
                    AuditLink.is_internal,
                    AuditLink.status_code,
                    AuditLink.check_error,
                ).where(AuditLink.org_id == info.org_id, AuditLink.audit_id == info.id)
            )
        ).all()

        by_url = {r.url: r for r in rows}
        url_of = {r.id: r.url for r in rows}
        inbound: dict[str, set[uuid.UUID]] = {}
        broken: list[BrokenLink] = []
        for from_id, to_url, internal, status, error in links:
            if internal:
                if url_of.get(from_id) != to_url:
                    inbound.setdefault(to_url, set()).add(from_id)
                target = by_url.get(to_url)
                if target is not None and target.final_url in by_url and target.redirects:
                    target = by_url[target.final_url]
                if target is not None and target.status_code is not None:
                    if target.status_code == 0 or target.status_code >= 400:
                        broken.append(BrokenLink(from_id, to_url, True, target.status_code))
            elif external_broken(status, error):
                broken.append(BrokenLink(from_id, to_url, False, status, error))

        records = [_page_record(r, len(inbound.get(r.url, ()))) for r in rows]
        start = normalize_url(info.start_url) or info.start_url
        complete = not crawl.hit_page_limit and not crawl.site_blocked
        issues: list[Issue] = [i for record in records for i in page_issues(record)]
        issues += duplicate_issues(records)
        issues += orphan_issues(records, complete, start)
        issues += link_issues(broken)
        if crawl.site_blocked:
            issues.append(Issue("crawler_blocked", None, {"after_pages": crawl.saved_pages}))

        await session.execute(delete(AuditIssue).where(AuditIssue.audit_id == info.id))
        issue_rows = [
            {
                "id": uuid.uuid4(),
                "org_id": info.org_id,
                "audit_id": info.id,
                "page_id": i.page_id,
                "code": i.code,
                "severity": i.severity,
                "detail": i.detail,
            }
            for i in issues
        ]
        for begin in range(0, len(issue_rows), 1000):
            await session.execute(insert(AuditIssue).values(issue_rows[begin : begin + 1000]))
        counts = [r for r in records if r.id is not None and not r.blocked_by_robots]
        updates = [
            {"id": r.id, "inbound_links": r.inbound_links} for r in records if r.inbound_links
        ]
        if updates:
            await session.execute(update(AuditPage), updates)
        pages_crawled = len(counts)
        result = await session.execute(
            update(Audit)
            .where(Audit.id == info.id, Audit.status == AuditStatus.running)
            .values(
                status=AuditStatus.done,
                progress=100,
                pages_crawled=pages_crawled,
                hit_page_limit=crawl.hit_page_limit,
                score=audit_score(issues, pages_crawled),
                errors=sum(1 for i in issues if i.severity == "error"),
                warnings=sum(1 for i in issues if i.severity == "warning"),
                notices=sum(1 for i in issues if i.severity == "notice"),
                error=(
                    "The site started refusing our requests, so the crawl stopped early."
                    if crawl.site_blocked
                    else None
                ),
                finished_at=_now(),
                last_progress_at=_now(),
            )
        )
        await session.commit()
    return bool(result.rowcount)  # type: ignore[attr-defined]


def _page_record(row: AuditPage, inbound: int) -> PageRecord:
    return PageRecord(
        id=row.id,
        url=row.url,
        status_code=row.status_code,
        error=row.fetch_error,
        redirects=list(row.redirects or []),
        final_url=row.final_url,
        is_html=row.is_html,
        title=row.title,
        meta_description=row.meta_description,
        h1_count=row.h1_count,
        canonical=row.canonical,
        noindex=row.noindex,
        word_count=row.word_count,
        images_missing_alt=row.images_missing_alt,
        response_ms=row.response_ms,
        size_bytes=row.size_bytes,
        mixed_content=row.mixed_content,
        javascript_shell=row.javascript_shell,
        blocked_by_robots=row.blocked_by_robots,
        in_sitemap=row.in_sitemap,
        inbound_links=inbound,
        depth=row.depth,
    )


async def _email_done(deps: AuditDeps, info: AuditInfo) -> None:
    """Tell the person who started the audit. A failed email never fails the audit."""
    if info.created_by is None:
        return
    try:
        async with deps.sessionmaker() as session:
            email = await session.scalar(select(Profile.email).where(Profile.id == info.created_by))
            audit = await session.get(Audit, info.id)
        if not email or audit is None:
            return
        url = (
            f"{deps.settings.app_base_url}/app/{info.org_id}/projects/{info.project_id}"
            f"/audits/{info.id}"
        )
        subject = f"Site audit finished: {info.domain} scored {audit.score}"
        text = (
            f"The site audit of {info.domain} has finished.\n\n"
            f"Score: {audit.score} out of 100\n"
            f"Pages crawled: {audit.pages_crawled}\n"
            f"Errors: {audit.errors}, warnings: {audit.warnings}, notices: {audit.notices}\n\n"
            f"See the issues: {url}\n"
        )
        html_body = "".join(
            f"<p>{line}</p>"
            for line in text.replace("&", "&amp;").replace("<", "&lt;").split("\n\n")
        ).replace("\n", "<br>")
        await send_email(
            EmailMessage(to=email, subject=subject, html=html_body, text=text), deps.settings
        )
    except Exception:
        logger.warning("audit finished email failed for %s", info.id, exc_info=True)
