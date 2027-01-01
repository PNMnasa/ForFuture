"""Optional stdlib-only browser lookup bridge for @Coder.

Searches Stack Overflow, Python documentation, and GitHub read-only, and can
show those searches in visible (headed) Mozilla Firefox windows.

Configured through environment variables:
- BROWSER_LOOKUP_ENABLED      Set to 0/false/no to disable web lookups (default: 1)
- BROWSER_LOOKUP_OPEN         Set to 0/false/no to skip opening the search/result
                              URLs in headed Mozilla Firefox (default: 1)
- BROWSER_LOOKUP_TIMEOUT_SEC  HTTP timeout in seconds (default: 8, minimum: 2)
- BROWSER_LOOKUP_MAX_CHARS    Maximum reference text length returned (default: 1000)
"""

import logging
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Protocol, Self, override

logger = logging.getLogger(__name__)


class _HTTPResponse(Protocol):
    """Protocol for http.client.HTTPResponse-like objects."""

    def read(self) -> bytes: ...
    def decode(self, encoding: str = "utf-8", errors: str = "strict") -> str: ...
    def __enter__(self) -> Self: ...
    def __exit__(self, *args: object) -> None: ...


def _safe_urlopen(req: urllib.request.Request, timeout: float) -> _HTTPResponse:
    """Open URL only for http/https schemes (mitigates B310)."""
    full_url = req.full_url if hasattr(req, "full_url") else req.get_full_url()
    parsed = urllib.parse.urlparse(full_url)
    if parsed.scheme not in ("http", "https"):
        msg = f"Unsafe URL scheme: {parsed.scheme}"
        raise ValueError(msg)
    return urllib.request.urlopen(req, timeout=timeout)  # nosec: B310 - validated http/https scheme above  # type: ignore[no-any-return]  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener


_SEARCH_BASE_URL = "https://html.duckduckgo.com/html/"
_USER_AGENT = "AI-Coding-ASMR-Studio/1.0"
_TRUTHY = {"1", "true", "yes", "on"}
_SKIP_TAGS = {"script", "style", "noscript"}

READ_ONLY_SITES: dict[str, tuple[str, str]] = {
    "stackoverflow": ("stackoverflow.com", "https://stackoverflow.com/search?q="),
    "python_docs": ("docs.python.org/3", "https://docs.python.org/3/search.html?q="),
    "github": ("github.com", "https://github.com/search?q="),
}

_FIREFOX_CANDIDATES = (
    r"C:\Program Files\Mozilla Firefox\firefox.exe",
    r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
    "/Applications/Firefox.app/Contents/MacOS/firefox",
    "/usr/bin/firefox",
    "/usr/local/bin/firefox",
)


def find_firefox_binary() -> str | None:
    """Locate a local Mozilla Firefox executable for visible (headed) browsing."""
    on_path = shutil.which("firefox")
    if on_path:
        return on_path
    for candidate in _FIREFOX_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def launch_firefox_url(url: str) -> bool:
    """Launch a visible (headed, never headless) Firefox tab for read-only viewing."""
    if not url.startswith(("http://", "https://")):
        return False
    firefox_bin = find_firefox_binary()
    if not firefox_bin:
        logger.debug("[browser_lookup] Firefox executable not found on this machine.")
        return False
    try:
        subprocess.Popen(  # noqa: S603 - subprocess args are validated and constructed in-repo
            [firefox_bin, "--new-tab", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True  # noqa: TRY300 - return inside try is intentional; else-clause split would reduce clarity
    except OSError as e:
        logger.debug("[browser_lookup] failed to launch Firefox: %s", e)
        return False


def build_site_search_url(site: str, query: str) -> str:
    """Build a read-only search URL for Stack Overflow, Python docs, or GitHub."""
    key = site.strip().lower()
    if key not in READ_ONLY_SITES:
        allowed = ", ".join(sorted(READ_ONLY_SITES))
        msg = f"unsupported search site {site!r} (expected one of: {allowed})"
        raise ValueError(msg)
    _, base_url = READ_ONLY_SITES[key]
    encoded = urllib.parse.quote_plus(_normalize_whitespace(query))
    return f"{base_url}{encoded}"


def _env_flag(name: str, default: bool = False) -> bool:  # noqa: FBT001, FBT002 - boolean positional parameter kept for call-site compatibility; boolean positional parameter kept for call-site compatibility
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in _TRUTHY


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _unwrap_ddg_redirect(href: str) -> str:
    """Unwrap DuckDuckGo HTML redirect URLs (/l/?uddg=...) to their target URL."""
    href = href.strip()
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    if "uddg" in parsed.query:
        params = urllib.parse.parse_qs(parsed.query)
        target = params.get("uddg", [""])[0]
        if target.startswith(("http://", "https://")):
            return target
    return href if href.startswith(("http://", "https://")) else ""


def build_search_url(query: str) -> str:
    """Build a DuckDuckGo HTML search URL for the given query."""
    cleaned = _normalize_whitespace(query)
    return f"{_SEARCH_BASE_URL}?q={urllib.parse.quote_plus(cleaned)}"


@dataclass(frozen=True)
class BrowserLookupResult:
    """Normalized search result returned by a browser lookup."""

    title: str
    url: str
    snippet: str


class _TextExtractor(HTMLParser):
    """Minimal HTML-to-text extractor skipping script/style/noscript blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    @override
    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        if tag.lower() in _SKIP_TAGS:
            self._skip_depth += 1

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    @override
    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            stripped = data.strip()
            if stripped:
                self._parts.append(stripped)

    def get_text(self) -> str:
        text = _normalize_whitespace(" ".join(self._parts))
        return re.sub(r"\s+([.,!?;:)\]])", r"\1", text)


class _DDGResultParser(HTMLParser):
    """Parse DuckDuckGo HTML search result links and snippets."""

    def __init__(self, max_results: int = 3) -> None:
        super().__init__(convert_charrefs=True)
        self.max_results = max(1, max_results)
        self.results: list[BrowserLookupResult] = []

        self._in_link = False
        self._in_snippet = False
        self._current_url = ""
        self._current_title: list[str] = []
        self._current_snippet: list[str] = []

    def _has_class(self, attrs: list[tuple[str, str | None]], target: str) -> bool:
        for key, value in attrs:
            if key == "class" and value is not None and target in value.split():
                return True
        return False

    def _flush_current(self) -> None:
        if not self._current_url or len(self.results) >= self.max_results:
            return
        title = _normalize_whitespace("".join(self._current_title))
        snippet = _normalize_whitespace("".join(self._current_snippet))
        if title:
            self.results.append(
                BrowserLookupResult(
                    title=title,
                    url=self._current_url,
                    snippet=snippet,
                ),
            )
        self._current_url = ""
        self._current_title = []
        self._current_snippet = []

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if len(self.results) >= self.max_results:
            return
        tag_lower = tag.lower()
        if tag_lower == "a" and self._has_class(attrs, "result__a"):
            self._flush_current()
            href = dict(attrs).get("href") or ""
            self._current_url = _unwrap_ddg_redirect(href)
            self._current_title = []
            self._current_snippet = []
            self._in_link = True
        elif tag_lower in ("a", "div", "span") and self._has_class(
            attrs,
            "result__snippet",
        ):
            self._in_snippet = True

    @override
    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower == "a" and self._in_link:
            self._in_link = False
        elif tag_lower in ("a", "div", "span") and self._in_snippet:
            self._in_snippet = False
            self._flush_current()

    @override
    def handle_data(self, data: str) -> None:
        if self._in_link:
            self._current_title.append(data)
        elif self._in_snippet:
            self._current_snippet.append(data)

    def finalize(self) -> list[BrowserLookupResult]:
        self._flush_current()
        return self.results


def extract_text_from_html(html: str, max_chars: int = 1000) -> str:
    """Extract clean readable text from an HTML document, capped at max_chars."""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    text = parser.get_text()
    return text[:max_chars] if max_chars > 0 else text


def parse_search_results(html: str, max_results: int = 3) -> list[BrowserLookupResult]:
    """Parse DuckDuckGo HTML search results into BrowserLookupResult entries."""
    parser = _DDGResultParser(max_results=max_results)
    parser.feed(html)
    parser.close()
    return parser.finalize()


def format_lookup_results(
    results: list[BrowserLookupResult],
    max_chars: int = 1000,
) -> str:
    """Format lookup results into concise reference notes suitable for @Coder prompts."""
    lines: list[str] = []
    for item in results:
        entry = f"- {item.title}"
        if item.snippet:
            entry += f": {item.snippet}"
        entry += f" ({item.url})"
        lines.append(entry)
    return "\n".join(lines)[:max_chars]


class BrowserLookup:
    """Performs optional web searches and page fetches for @Coder."""

    def __init__(self) -> None:
        """Initialize the browser lookup."""
        self.enabled = _env_flag("BROWSER_LOOKUP_ENABLED", default=True)
        self.open_in_browser = _env_flag("BROWSER_LOOKUP_OPEN", default=True)

        raw_timeout = os.getenv("BROWSER_LOOKUP_TIMEOUT_SEC", "8").strip()
        try:
            self.timeout_sec = max(2.0, float(raw_timeout))
        except ValueError:
            self.timeout_sec = 8.0

        raw_max_chars = os.getenv("BROWSER_LOOKUP_MAX_CHARS", "1000").strip()
        try:
            self.max_chars = max(200, int(raw_max_chars))
        except ValueError:
            self.max_chars = 1000

    @property
    def is_enabled(self) -> bool:
        """Is enabled."""
        return self.enabled

    def _fetch_html(self, url: str) -> str:
        req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})  # noqa: S310 - URL schemes are validated upstream; only vetted schemes reach the opener
        with _safe_urlopen(req, self.timeout_sec) as resp:
            raw = resp.read()
        return str(raw.decode("utf-8", errors="replace"))

    def search(self, query: str, max_results: int = 3) -> list[BrowserLookupResult]:
        """Search the web for query and return normalized results, or [] on error."""
        cleaned = _normalize_whitespace(query)
        if not self.enabled or not cleaned:
            return []
        try:
            html = self._fetch_html(build_search_url(cleaned))
            return parse_search_results(html, max_results=max_results)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            logger.debug("[browser_lookup] search failed: %s", e)
            return []

    def fetch_page(self, url: str, max_chars: int | None = None) -> str:
        """Fetch an http/https page and extract readable plain text, or '' on error."""
        if not self.enabled or not url.startswith(("http://", "https://")):
            return ""
        limit = self.max_chars if max_chars is None else max_chars
        try:
            html = self._fetch_html(url)
            return extract_text_from_html(html, max_chars=limit)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            logger.debug("[browser_lookup] fetch_page failed: %s", e)
            return ""

    def open_url(self, url: str) -> bool:
        """Open an http/https URL in a visible (headed) Mozilla Firefox window."""
        if not url.startswith(("http://", "https://")):
            return False
        return self.open_in_firefox(url)

    def open_in_firefox(self, url: str) -> bool:
        """Launch a visible (headed, never headless) Firefox tab for read-only viewing."""
        return launch_firefox_url(url)

    def search_site(
        self,
        site: str,
        query: str,
        *,
        max_results: int = 3,
        open_firefox: bool = False,
    ) -> list[BrowserLookupResult]:
        """Run a read-only search scoped to Stack Overflow, Python docs, or GitHub."""
        cleaned = _normalize_whitespace(query)
        if not self.enabled or not cleaned:
            return []
        key = site.strip().lower()
        site_url = build_site_search_url(key, cleaned)
        if open_firefox:
            self.open_in_firefox(site_url)
        domain, _ = READ_ONLY_SITES[key]
        return self.search(f"site:{domain} {cleaned}", max_results=max_results)

    def search_dev_sources(
        self,
        query: str,
        *,
        max_results_per_site: int = 2,
        open_firefox: bool = False,
    ) -> dict[str, list[BrowserLookupResult]]:
        """Run read-only searches across Stack Overflow, Python docs, and GitHub."""
        return {
            site: self.search_site(
                site,
                query,
                max_results=max_results_per_site,
                open_firefox=open_firefox,
            )
            for site in READ_ONLY_SITES
        }

    def lookup(
        self,
        query: str,
        *,
        max_results: int = 3,
        open_browser: bool | None = None,
    ) -> str:
        """Search the three read-only dev sources and return formatted reference text.

        When ``open_browser`` (or ``BROWSER_LOOKUP_OPEN``) is enabled, each scoped
        site search URL is opened in visible (headed) Mozilla Firefox.
        """
        cleaned = _normalize_whitespace(query)
        if not self.enabled or not cleaned:
            return ""

        should_open = self.open_in_browser if open_browser is None else open_browser
        results_by_site = self.search_dev_sources(
            cleaned,
            max_results_per_site=max_results,
            open_firefox=should_open,
        )
        results = [item for site in READ_ONLY_SITES for item in results_by_site.get(site, [])]
        if not results:
            return ""
        return format_lookup_results(results, max_chars=self.max_chars)
