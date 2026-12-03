"""The issue catalog (docs/07), the rules that find issues, and the audit score.

Codes are stable: the web app, filters and saved data use them.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

Severity = Literal["error", "warning", "notice"]

# code -> (severity, short explanation shown in the app, how to fix it)
# fmt: off
CATALOG: dict[str, tuple[Severity, str, str]] = {
    "page_4xx": ("error", "Page returns a client error (4xx)", "Fix or remove links to it, or redirect it to a live page."),  # noqa: E501
    "page_5xx": ("error", "Page returns a server error (5xx)", "Check the server logs for this URL."),  # noqa: E501
    "page_unreachable": ("error", "Page did not answer", "The request timed out or failed; check the server."),  # noqa: E501
    "redirect_chain": ("warning", "More than 2 redirects in a row", "Link and redirect straight to the final URL."),  # noqa: E501
    "redirect_loop": ("error", "Redirects go round in a loop", "Fix the redirect rules for this URL."),  # noqa: E501
    "missing_title": ("warning", "No title tag", "Add a unique, descriptive <title>."),
    "duplicate_title": ("warning", "Same title as other pages", "Give each page its own title."),
    "title_too_long": ("warning", "Title over 60 characters", "Shorten it; Google cuts long titles."),  # noqa: E501
    "title_too_short": ("warning", "Title under 10 characters", "Describe the page in the title."),
    "missing_meta_description": ("warning", "No meta description", "Add a meta description of about 150 characters."),  # noqa: E501
    "duplicate_meta_description": ("warning", "Same meta description as other pages", "Write a description for each page."),  # noqa: E501
    "missing_h1": ("warning", "No H1 heading", "Add one H1 that says what the page is about."),
    "multiple_h1": ("warning", "More than one H1 heading", "Keep one H1; use H2 and below for sections."),  # noqa: E501
    "missing_canonical": ("notice", "No canonical link", "Add <link rel=\"canonical\"> pointing to the preferred URL."),  # noqa: E501
    "canonical_mismatch": ("notice", "Canonical points to a different URL", "Check that this page should defer to that URL."),  # noqa: E501
    "noindex_page": ("notice", "Page asks not to be indexed", "Remove noindex if this page should appear in Google."),  # noqa: E501
    "thin_content": ("notice", "Under 200 words", "Add useful content, or noindex the page."),
    "image_missing_alt": ("notice", "Images without alt text", "Describe each image in an alt attribute."),  # noqa: E501
    "broken_internal_link": ("error", "Links to a broken page on this site", "Update or remove the link."),  # noqa: E501
    "broken_external_link": ("warning", "Links to a broken page on another site", "Update or remove the link."),  # noqa: E501
    "slow_response": ("warning", "Server took over 1.5 seconds", "Check hosting, caching and page weight."),  # noqa: E501
    "large_page": ("notice", "HTML over 2 MB", "Reduce inline code and data in the page."),
    "not_https": ("error", "Page is served over http", "Serve every page over https and redirect http to it."),  # noqa: E501
    "mixed_content": ("error", "https page loads http resources", "Load every image, script and style over https."),  # noqa: E501
    "orphan_page": ("notice", "In the sitemap but no page links to it", "Link to it from a related page."),  # noqa: E501
    "robots_blocked": ("notice", "Blocked by robots.txt", "Allow it in robots.txt if Google should crawl it."),  # noqa: E501
    "javascript_rendering_suspected": ("notice", "Little text without JavaScript", "Content may only appear after JavaScript runs; we did not run it."),  # noqa: E501
    "crawler_blocked": ("error", "The site blocks crawlers", "The server refused us (403, 429 or a bot check). Allow DhronaSEOBot or try again later."),  # noqa: E501
}
# fmt: on

TITLE_MAX = 60
TITLE_MIN = 10
THIN_WORDS = 200
SLOW_MS = 1500
LARGE_BYTES = 2 * 1024 * 1024
MAX_REDIRECT_HOPS = 2  # more than this is a chain

SEVERITY_POINTS: dict[str, float] = {"error": 3, "warning": 1, "notice": 0.2}
POINTS_PER_PAGE_TO_SCORE = 10  # see audit_score


@dataclass
class PageRecord:
    """What the rules need to know about one crawled URL."""

    id: Any
    url: str
    status_code: int | None  # None: not fetched (robots) ; 0: no answer
    error: str | None = None
    redirects: list[str] = field(default_factory=list)  # URLs that answered with a redirect
    final_url: str | None = None
    is_html: bool = False
    title: str | None = None
    meta_description: str | None = None
    h1_count: int = 0
    canonical: str | None = None
    noindex: bool = False
    word_count: int = 0
    images_missing_alt: int = 0
    response_ms: int = 0
    size_bytes: int = 0
    mixed_content: int = 0
    javascript_shell: bool = False
    blocked_by_robots: bool = False
    in_sitemap: bool = False
    inbound_links: int = 0  # from other crawled pages on the site
    depth: int = 0


@dataclass
class Issue:
    code: str
    page_id: Any | None
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def severity(self) -> Severity:
        return CATALOG[self.code][0]


def page_issues(page: PageRecord) -> list[Issue]:
    """Issues visible from one page alone."""
    out: list[Issue] = []

    def add(code: str, **detail: Any) -> None:
        out.append(Issue(code, page.id, detail))

    if page.blocked_by_robots:
        add("robots_blocked")
        return out
    if page.error == "redirect loop":
        add("redirect_loop", hops=page.redirects)
        return out
    if len(page.redirects) > MAX_REDIRECT_HOPS:
        add("redirect_chain", hops=page.redirects, final_url=page.final_url)
    if page.status_code is None or page.status_code == 0:
        add("page_unreachable", error=page.error)
        return out
    if page.status_code >= 500:
        add("page_5xx", status_code=page.status_code)
        return out
    if page.status_code >= 400:
        add("page_4xx", status_code=page.status_code)
        return out
    if page.status_code >= 300:
        return out  # a redirect that was not followed (e.g. off-site)

    if page.response_ms > SLOW_MS:
        add("slow_response", response_ms=page.response_ms)
    if (page.final_url or page.url).startswith("http://"):
        add("not_https")
    if not page.is_html:
        return out
    if page.size_bytes > LARGE_BYTES:
        add("large_page", size_bytes=page.size_bytes)
    if page.mixed_content:
        add("mixed_content", count=page.mixed_content)
    if page.noindex:
        add("noindex_page")
    if page.canonical is None:
        add("missing_canonical")
    elif page.canonical != (page.final_url or page.url):
        add("canonical_mismatch", canonical=page.canonical)
    if page.javascript_shell:
        # Without rendering we cannot judge headings or word count fairly.
        add("javascript_rendering_suspected", word_count=page.word_count)
        return out

    if not page.title:
        add("missing_title")
    elif len(page.title) > TITLE_MAX:
        add("title_too_long", length=len(page.title), title=page.title[:100])
    elif len(page.title) < TITLE_MIN:
        add("title_too_short", length=len(page.title), title=page.title)
    if not page.meta_description:
        add("missing_meta_description")
    if page.h1_count == 0:
        add("missing_h1")
    elif page.h1_count > 1:
        add("multiple_h1", h1_count=page.h1_count)
    if not page.noindex and page.word_count < THIN_WORDS:
        add("thin_content", word_count=page.word_count)
    if page.images_missing_alt:
        add("image_missing_alt", count=page.images_missing_alt)
    return out


def _is_ok_indexable(page: PageRecord) -> bool:
    return (
        page.status_code is not None
        and 200 <= page.status_code < 300
        and page.is_html
        and not page.noindex
        and not page.javascript_shell
        and (page.canonical is None or page.canonical == (page.final_url or page.url))
    )


def duplicate_issues(pages: Sequence[PageRecord]) -> list[Issue]:
    """Same title or meta description on more than one indexable page."""
    out: list[Issue] = []
    for code, attribute in (
        ("duplicate_title", "title"),
        ("duplicate_meta_description", "meta_description"),
    ):
        groups: dict[str, list[PageRecord]] = defaultdict(list)
        for page in pages:
            value: str | None = getattr(page, attribute)
            if value and _is_ok_indexable(page):
                groups[value.strip().lower()].append(page)
        for group in groups.values():
            if len(group) < 2:
                continue
            for page in group:
                others = [p.url for p in group if p is not page][:3]
                out.append(Issue(code, page.id, {"count": len(group), "other_urls": others}))
    return out


def orphan_issues(pages: Sequence[PageRecord], crawl_complete: bool, start_url: str) -> list[Issue]:
    """In the sitemap but no crawled page links to it. Only when the crawl finished:
    a crawl cut off at the page limit has not seen every link."""
    if not crawl_complete:
        return []
    return [
        Issue("orphan_page", p.id)
        for p in pages
        if p.in_sitemap
        and p.inbound_links == 0
        and p.url != start_url
        and p.status_code is not None
        and 200 <= p.status_code < 300
    ]


@dataclass
class BrokenLink:
    from_page_id: Any
    to_url: str
    internal: bool
    status_code: int | None
    error: str | None = None


def link_issues(broken: Iterable[BrokenLink]) -> list[Issue]:
    return [
        Issue(
            "broken_internal_link" if b.internal else "broken_external_link",
            b.from_page_id,
            {"to_url": b.to_url, "status_code": b.status_code, "error": b.error},
        )
        for b in broken
    ]


def audit_score(issues: Iterable[Issue], pages_crawled: int) -> float:
    """Health score from 0 to 100.

    points = 3 per error + 1 per warning + 0.2 per notice (docs/07)
    score  = 100 - 10 * points / pages_crawled, never below 0, one decimal.

    So one error on every page gives 70, one warning on every page 90, and one
    notice on every page 98. Site-wide issues (no page) count like page issues.
    """
    if pages_crawled <= 0:
        return 0.0
    points = sum(SEVERITY_POINTS[i.severity] for i in issues)
    return round(max(0.0, 100 - POINTS_PER_PAGE_TO_SCORE * points / pages_crawled), 1)
