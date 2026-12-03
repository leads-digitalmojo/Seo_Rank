"""Facts about one HTML page, read once with selectolax. No network, no database."""

import hashlib
import re
from dataclasses import dataclass, field

from selectolax.lexbor import LexborHTMLParser

from core.audit.urls import is_internal, normalize_url

_SPACES = re.compile(r"\s+")
_WORD = re.compile(r"\w+", re.UNICODE)
# Elements whose text is not page content.
_NOT_CONTENT = "script, style, noscript, template, svg, iframe"
# Where single-page apps (React, Vue, Next, Nuxt, Angular) mount their content.
_APP_ROOTS = "#root, #app, #__next, #__nuxt, [data-reactroot], app-root"
# Sub-resources that must not load over http on an https page.
_RESOURCES = (
    ("img", "src"),
    ("script", "src"),
    ("iframe", "src"),
    ("source", "src"),
    ("video", "src"),
    ("audio", "src"),
    ("link[rel~=stylesheet]", "href"),
)


@dataclass
class Link:
    url: str
    internal: bool
    nofollow: bool


@dataclass
class PageFacts:
    title: str | None = None
    meta_description: str | None = None
    h1_count: int = 0
    canonical: str | None = None
    noindex: bool = False
    word_count: int = 0
    images_total: int = 0
    images_missing_alt: int = 0
    links: list[Link] = field(default_factory=list)
    mixed_content: list[str] = field(default_factory=list)
    content_hash: str | None = None
    javascript_shell: bool = False


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    text = _SPACES.sub(" ", text).strip()
    return text or None


def _has_noindex(value: str | None) -> bool:
    tokens = {t.strip().lower() for t in (value or "").split(",")}
    return "noindex" in tokens or "none" in tokens


def analyze(html: str, url: str, site_host: str, x_robots_tag: str | None = None) -> PageFacts:
    tree = LexborHTMLParser(html)
    facts = PageFacts()

    base = url
    base_node = tree.css_first("base[href]")
    if base_node is not None:
        base = normalize_url(base_node.attributes.get("href") or "", url) or url

    title = tree.css_first("title")
    facts.title = _clean(title.text()) if title is not None else None
    for meta in tree.css("meta[name]"):
        name = (meta.attributes.get("name") or "").lower()
        content = meta.attributes.get("content")
        if name == "description" and facts.meta_description is None:
            facts.meta_description = _clean(content)
        elif name in ("robots", "googlebot") and _has_noindex(content):
            facts.noindex = True
    if x_robots_tag and any(_has_noindex(part.split(":")[-1]) for part in x_robots_tag.split(";")):
        facts.noindex = True

    facts.h1_count = len(tree.css("h1"))
    canonical = tree.css_first("link[rel~=canonical][href]")
    if canonical is not None:
        facts.canonical = normalize_url(canonical.attributes.get("href") or "", base)

    images = tree.css("img")
    facts.images_total = len(images)
    facts.images_missing_alt = sum(1 for img in images if "alt" not in img.attributes)

    seen: set[str] = set()
    for anchor in tree.css("a[href]"):
        target = normalize_url(anchor.attributes.get("href") or "", base)
        if target is None or target in seen:
            continue
        seen.add(target)
        rel = (anchor.attributes.get("rel") or "").lower().split()
        facts.links.append(Link(target, is_internal(target, site_host), "nofollow" in rel))

    if url.startswith("https://"):
        for selector, attribute in _RESOURCES:
            for node in tree.css(selector):
                value = (node.attributes.get(attribute) or "").strip()
                if value.lower().startswith("http://"):
                    facts.mixed_content.append(value)

    app_root = tree.css_first(_APP_ROOTS) is not None
    noscript = " ".join(n.text() for n in tree.css("noscript")).lower()
    needs_js = app_root or "javascript" in noscript
    for node in tree.css(_NOT_CONTENT):
        node.decompose()
    text = _clean(tree.body.text(separator=" ")) if tree.body is not None else None
    facts.word_count = len(_WORD.findall(text or ""))
    if text:
        facts.content_hash = hashlib.sha1(text.lower().encode(), usedforsecurity=False).hexdigest()
    # Almost no text and the marks of a JavaScript app: we did not see its content.
    facts.javascript_shell = facts.word_count < 20 and needs_js
    return facts
