"""URL helpers for the crawler: one spelling per page, and "is this the same site"."""

from urllib.parse import urljoin, urlsplit, urlunsplit

SKIPPED_SCHEMES = ("mailto:", "tel:", "javascript:", "data:", "sms:", "ftp:", "#")
# Files that are not web pages: linked to, but not crawled as pages.
NON_PAGE_EXTENSIONS = (
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".bmp", ".avif",
    ".pdf", ".zip", ".gz", ".rar", ".7z", ".tar", ".dmg", ".exe", ".apk",
    ".mp3", ".mp4", ".mov", ".avi", ".webm", ".wav", ".ogg",
    ".css", ".js", ".json", ".xml", ".txt", ".woff", ".woff2", ".ttf", ".eot",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv",
)  # fmt: skip


def normalize_url(href: str, base: str | None = None) -> str | None:
    """Absolute http(s) URL without the #fragment and default port, host lowercased.

    None for links that are not web addresses (mailto:, javascript:, ...).
    """
    href = href.strip()
    if not href or href.lower().startswith(SKIPPED_SCHEMES):
        return None
    try:
        absolute = urljoin(base, href) if base else href
        parts = urlsplit(absolute)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname.rstrip(".").lower()
    if ":" in host:
        host = f"[{host}]"
    default = 443 if parts.scheme == "https" else 80
    netloc = host if port in (None, default) else f"{host}:{port}"
    path = parts.path or "/"
    return urlunsplit((parts.scheme, netloc, path, parts.query, ""))


def bare_host(url_or_host: str) -> str:
    """'https://WWW.Example.com/x' -> 'example.com'."""
    host = urlsplit(url_or_host).hostname if "//" in url_or_host else url_or_host
    host = (host or "").rstrip(".").lower()
    return host[4:] if host.startswith("www.") else host


def is_internal(url: str, site_host: str, include_subdomains: bool = False) -> bool:
    """Same site as `site_host`; www. and no www. count as the same site."""
    host, site = bare_host(url), bare_host(site_host)
    return host == site or (include_subdomains and host.endswith("." + site))


def looks_like_page(url: str) -> bool:
    return not urlsplit(url).path.lower().endswith(NON_PAGE_EXTENSIONS)
