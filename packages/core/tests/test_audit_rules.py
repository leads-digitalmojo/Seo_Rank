"""URL helpers, robots/sitemaps, the page analyser, issue rules and the score."""

import gzip

import pytest

from core.audit.analyzer import analyze
from core.audit.discovery import Robots, _maybe_gunzip, parse_sitemap
from core.audit.issues import (
    CATALOG,
    BrokenLink,
    Issue,
    PageRecord,
    audit_score,
    duplicate_issues,
    link_issues,
    orphan_issues,
    page_issues,
)
from core.audit.urls import bare_host, is_internal, looks_like_page, normalize_url

# ---------- URLs ----------


@pytest.mark.parametrize(
    ("href", "base", "expected"),
    [
        ("/a#top", "https://Example.com/x", "https://example.com/a"),
        ("b?q=1", "https://example.com/x/", "https://example.com/x/b?q=1"),
        ("HTTPS://EXAMPLE.COM:443", None, "https://example.com/"),
        ("http://example.com:8080/a", None, "http://example.com:8080/a"),
        ("//cdn.example.com/a", "https://example.com/", "https://cdn.example.com/a"),
        ("mailto:a@example.com", "https://example.com/", None),
        ("javascript:void(0)", "https://example.com/", None),
        ("tel:+911234", "https://example.com/", None),
        ("#section", "https://example.com/", None),
        ("ftp://example.com/f", None, None),
        ("http://[::1", None, None),
    ],
)
def test_normalize_url(href, base, expected) -> None:
    assert normalize_url(href, base) == expected


def test_same_site_rules() -> None:
    assert bare_host("https://WWW.Example.com/x") == "example.com"
    assert is_internal("https://www.example.com/a", "example.com")
    assert is_internal("https://example.com/a", "www.example.com")
    assert not is_internal("https://blog.example.com/a", "example.com")
    assert is_internal("https://blog.example.com/a", "example.com", include_subdomains=True)
    assert not is_internal("https://example.com.evil.test/", "example.com")
    assert looks_like_page("https://example.com/about")
    assert not looks_like_page("https://example.com/logo.PNG")


# ---------- robots and sitemaps ----------


def test_robots_rules_for_our_bot() -> None:
    robots = Robots(
        "User-agent: *\nDisallow: /private\n\n"
        "User-agent: DhronaSEOBot\nDisallow: /no-bots*\nCrawl-delay: 3\n"
        "Sitemap: https://example.com/sm.xml\n",
        "DhronaSEOBot",
    )
    assert robots.allowed("https://example.com/private")  # our group replaces *
    assert not robots.allowed("https://example.com/no-bots-here")
    assert robots.crawl_delay == 3
    assert robots.sitemaps == ["https://example.com/sm.xml"]
    assert Robots(None, "DhronaSEOBot").allowed("https://example.com/anything")


def test_parse_sitemap_and_index() -> None:
    urlset = b"""<?xml version="1.0"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://example.com/a</loc></url>
      <url><loc> /b </loc></url>
      <url><loc>mailto:x@example.com</loc></url>
    </urlset>"""
    assert parse_sitemap(urlset, "https://example.com/sitemap.xml") == (
        ["https://example.com/a", "https://example.com/b"],
        [],
    )
    index = b"""<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <sitemap><loc>https://example.com/s1.xml</loc></sitemap></sitemapindex>"""
    assert parse_sitemap(index, "https://example.com/") == ([], ["https://example.com/s1.xml"])
    assert parse_sitemap(b"<html>not xml", "https://example.com/") == ([], [])


def test_sitemap_xml_bombs_are_refused() -> None:
    bomb = b"""<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">
    <!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]><urlset><url><loc>&b;</loc></url></urlset>"""
    assert parse_sitemap(bomb, "https://example.com/") == ([], [])


def test_gzipped_sitemaps_are_unpacked_with_a_cap() -> None:
    assert _maybe_gunzip(gzip.compress(b"<urlset/>")) == b"<urlset/>"
    assert _maybe_gunzip(b"<urlset/>") == b"<urlset/>"
    assert _maybe_gunzip(gzip.compress(b"0" * (11 * 1024 * 1024))) is None


# ---------- page analyser ----------

PAGE = """<!doctype html><html><head>
<title>  Running   shoes for trails </title>
<meta name="description" content="Light shoes.">
<meta name="robots" content="index, follow">
<link rel="canonical" href="/shoes">
<link rel="stylesheet" href="http://cdn.example.com/a.css">
</head><body>
<h1>Shoes</h1><h1>Again</h1>
<p>One two three four five.</p>
<script>var hidden = "not words at all"</script>
<img src="a.png" alt="A"><img src="b.png"><img src="http://example.com/c.png" alt="">
<a href="/about">About</a><a href="/about#team">Team</a>
<a href="https://www.example.com/contact" rel="nofollow">Contact</a>
<a href="https://other.test/">Other</a><a href="mailto:x@example.com">Mail</a>
</body></html>"""


def test_analyze_reads_the_page() -> None:
    facts = analyze(PAGE, "https://example.com/shoes", "example.com")
    assert facts.title == "Running shoes for trails"
    assert facts.meta_description == "Light shoes."
    assert facts.h1_count == 2
    assert facts.canonical == "https://example.com/shoes"
    assert not facts.noindex
    assert (facts.images_total, facts.images_missing_alt) == (3, 1)
    assert [(link.url, link.internal, link.nofollow) for link in facts.links] == [
        ("https://example.com/about", True, False),
        ("https://www.example.com/contact", True, True),
        ("https://other.test/", False, False),
    ]
    assert facts.mixed_content == ["http://example.com/c.png", "http://cdn.example.com/a.css"]
    # Shoes Again One two three four five About Team Contact Other Mail (no script text)
    assert facts.word_count == 12
    assert facts.content_hash and not facts.javascript_shell


def test_analyze_noindex_base_and_javascript_shell() -> None:
    html = """<html><head><meta name="ROBOTS" content="NOINDEX"><base href="https://example.com/dir/">
    </head><body><div id="root"></div><script src="/app.js"></script>
    <a href="x">x</a></body></html>"""
    facts = analyze(html, "https://example.com/", "example.com")
    assert facts.noindex and facts.javascript_shell
    assert facts.links[0].url == "https://example.com/dir/x"
    header = analyze("<p>hi</p>", "https://example.com/", "example.com", "googlebot: noindex")
    assert header.noindex
    assert analyze("<p>hi</p>", "http://example.com/", "example.com").mixed_content == []


# ---------- issue rules ----------


def ok_page(**overrides) -> PageRecord:
    page = PageRecord(
        id="p1",
        url="https://example.com/a",
        status_code=200,
        is_html=True,
        title="A good page title here",
        meta_description="Describes the page well.",
        h1_count=1,
        canonical="https://example.com/a",
        word_count=500,
        response_ms=200,
        size_bytes=50_000,
    )
    for key, value in overrides.items():
        setattr(page, key, value)
    return page


def codes(page: PageRecord) -> set[str]:
    return {i.code for i in page_issues(page)}


def test_a_healthy_page_has_no_issues() -> None:
    assert codes(ok_page()) == set()


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"status_code": 404}, {"page_4xx"}),
        ({"status_code": 503}, {"page_5xx"}),
        ({"status_code": 0, "error": "timeout"}, {"page_unreachable"}),
        ({"redirects": ["a", "b", "c"]}, {"redirect_chain"}),
        ({"redirects": ["a", "b"]}, set()),
        ({"error": "redirect loop", "redirects": ["a", "b"]}, {"redirect_loop"}),
        ({"title": None}, {"missing_title"}),
        ({"title": "x" * 61}, {"title_too_long"}),
        ({"title": "Short"}, {"title_too_short"}),
        ({"meta_description": None}, {"missing_meta_description"}),
        ({"h1_count": 0}, {"missing_h1"}),
        ({"h1_count": 3}, {"multiple_h1"}),
        ({"canonical": None}, {"missing_canonical"}),
        ({"canonical": "https://example.com/other"}, {"canonical_mismatch"}),
        ({"noindex": True, "word_count": 10}, {"noindex_page"}),  # no thin_content then
        ({"word_count": 199}, {"thin_content"}),
        ({"images_missing_alt": 2}, {"image_missing_alt"}),
        ({"response_ms": 1501}, {"slow_response"}),
        ({"size_bytes": 3 * 1024 * 1024}, {"large_page"}),
        ({"url": "http://example.com/a", "canonical": "http://example.com/a"}, {"not_https"}),
        ({"mixed_content": 1}, {"mixed_content"}),
        ({"blocked_by_robots": True, "status_code": None}, {"robots_blocked"}),
        (
            {"javascript_shell": True, "word_count": 3, "h1_count": 0},
            {"javascript_rendering_suspected"},
        ),
        ({"is_html": False, "title": None, "h1_count": 0}, set()),  # a PDF has no title
    ],
)
def test_page_rules(overrides, expected) -> None:
    assert codes(ok_page(**overrides)) == expected


def test_every_code_is_in_the_catalog() -> None:
    assert {"page_4xx", "orphan_page", "broken_internal_link", "crawler_blocked"} <= set(CATALOG)
    assert all(sev in ("error", "warning", "notice") for sev, _, _ in CATALOG.values())


def test_duplicates_skip_noindex_and_canonicalised_pages() -> None:
    pages = [
        ok_page(id=1, url="https://example.com/1", canonical=None, title="Same"),
        ok_page(id=2, url="https://example.com/2", canonical=None, title="same "),
        ok_page(id=3, url="https://example.com/3", canonical=None, title="Same", noindex=True),
        ok_page(id=4, url="https://example.com/4", canonical="https://example.com/1", title="Same"),
    ]
    found = duplicate_issues(pages)
    assert sorted((i.code, i.page_id) for i in found if i.code == "duplicate_title") == [
        ("duplicate_title", 1),
        ("duplicate_title", 2),
    ]
    assert {i.code for i in found} == {"duplicate_title", "duplicate_meta_description"}


def test_orphans_only_when_the_crawl_finished() -> None:
    pages = [
        ok_page(id=1, url="https://example.com/", in_sitemap=True),
        ok_page(id=2, url="https://example.com/lonely", in_sitemap=True),
        ok_page(id=3, url="https://example.com/linked", in_sitemap=True, inbound_links=2),
    ]
    assert [i.page_id for i in orphan_issues(pages, True, "https://example.com/")] == [2]
    assert orphan_issues(pages, False, "https://example.com/") == []


def test_broken_links() -> None:
    found = link_issues(
        [
            BrokenLink(1, "https://example.com/gone", True, 404),
            BrokenLink(1, "https://other.test/x", False, None, "could not resolve"),
        ]
    )
    assert [(i.code, i.severity) for i in found] == [
        ("broken_internal_link", "error"),
        ("broken_external_link", "warning"),
    ]


def test_score_formula() -> None:
    def many(code: str, n: int) -> list[Issue]:
        return [Issue(code, None) for _ in range(n)]

    assert audit_score([], 10) == 100
    assert audit_score(many("page_4xx", 10), 10) == 70  # one error per page
    assert audit_score(many("missing_h1", 10), 10) == 90  # one warning per page
    assert audit_score(many("thin_content", 10), 10) == 98  # one notice per page
    assert audit_score(many("page_5xx", 100), 10) == 0  # never below 0
    assert audit_score(many("page_4xx", 1), 0) == 0
