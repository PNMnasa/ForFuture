import os
import unittest
from unittest.mock import patch

from dova.integrations.browser_lookup import (
    BrowserLookup,
    BrowserLookupResult,
    build_search_url,
    extract_text_from_html,
    format_lookup_results,
    parse_search_results,
)

_SAMPLE_DDG_HTML = (
    "\n"
    "<html>\n"
    "  <body>\n"
    '    <div class="result">\n'
    '      <a class="result__a" '
    'href="//duckduckgo.com/l/?uddg='
    'https%3A%2F%2Fdocs.python.org%2F3%2Flibrary%2Fasyncio.html">\n'
    "        asyncio - Asynchronous I/O\n"
    "      </a>\n"
    '      <a class="result__snippet">\n'
    "        asyncio is a library to write <b>concurrent</b> code using async/await.\n"
    "      </a>\n"
    "    </div>\n"
    '    <div class="result">\n'
    '      <a class="result__a" href="https://fastapi.tiangolo.com/tutorial/">\n'
    "        FastAPI Tutorial\n"
    "      </a>\n"
    '      <div class="result__snippet">Build APIs with Python type hints.</div>\n'
    "    </div>\n"
    "  </body>\n"
    "</html>\n"
)


class TestBrowserLookup(unittest.TestCase):
    def test_enabled_by_default_and_can_be_disabled(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            lookup = BrowserLookup()
            assert lookup.is_enabled
            assert lookup.open_in_browser

        with patch.dict(os.environ, {"BROWSER_LOOKUP_ENABLED": "0"}, clear=True):
            disabled = BrowserLookup()
            assert not disabled.is_enabled
            assert disabled.search("python asyncio") == []
            assert disabled.lookup("python asyncio") == ""
            assert disabled.fetch_page("https://example.com") == ""

    def test_clamps_timeout_and_max_chars(self) -> None:
        env = {
            "BROWSER_LOOKUP_ENABLED": "1",
            "BROWSER_LOOKUP_OPEN": "true",
            "BROWSER_LOOKUP_TIMEOUT_SEC": "0.5",
            "BROWSER_LOOKUP_MAX_CHARS": "50",
        }
        with patch.dict(os.environ, env, clear=True):
            lookup = BrowserLookup()
            assert lookup.is_enabled
            assert lookup.open_in_browser
            assert lookup.timeout_sec == 2.0
            assert lookup.max_chars == 200

    def test_build_search_url(self) -> None:
        url = build_search_url("  python   asyncio queue ")
        assert url == "https://html.duckduckgo.com/html/?q=python+asyncio+queue"

    def test_extract_text_from_html_skips_scripts_and_styles(self) -> None:
        html = (
            "<html><head><style>body{color:red;}</style>"
            "<script>console.log('secret');</script></head>"
            "<body><h1>Docs</h1><p>Hello <b>world</b>!</p></body></html>"
        )
        assert extract_text_from_html(html) == "Docs Hello world!"
        assert extract_text_from_html(html, max_chars=10) == "Docs Hello"

    def test_parse_search_results_unwraps_ddg_redirect(self) -> None:
        results = parse_search_results(_SAMPLE_DDG_HTML, max_results=2)
        assert results == [
            BrowserLookupResult(
                title="asyncio - Asynchronous I/O",
                url="https://docs.python.org/3/library/asyncio.html",
                snippet="asyncio is a library to write concurrent code using async/await.",
            ),
            BrowserLookupResult(
                title="FastAPI Tutorial",
                url="https://fastapi.tiangolo.com/tutorial/",
                snippet="Build APIs with Python type hints.",
            ),
        ]

    def test_lookup_returns_formatted_results_and_opens_firefox_searches(self) -> None:
        env = {"BROWSER_LOOKUP_ENABLED": "1", "BROWSER_LOOKUP_OPEN": "1"}
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(BrowserLookup, "_fetch_html", return_value=_SAMPLE_DDG_HTML),
            patch.object(
                BrowserLookup,
                "open_in_firefox",
                return_value=True,
            ) as mock_ff,
            patch("dova.integrations.browser_lookup.launch_firefox_url") as mock_conv,
        ):
            lookup = BrowserLookup()
            text = lookup.lookup("python asyncio")
            assert "asyncio - Asynchronous I/O" in text
            assert "https://docs.python.org/3/library/asyncio.html" in text
            opened = [call.args[0] for call in mock_ff.call_args_list]
            assert opened == [
                "https://stackoverflow.com/search?q=python+asyncio",
                "https://docs.python.org/3/search.html?q=python+asyncio",
                "https://github.com/search?q=python+asyncio",
            ]
            mock_conv.assert_not_called()

    def test_lookup_handles_network_failure_gracefully(self) -> None:
        env = {"BROWSER_LOOKUP_ENABLED": "1", "BROWSER_LOOKUP_OPEN": "0"}
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(BrowserLookup, "_fetch_html", side_effect=OSError("offline")),
        ):
            lookup = BrowserLookup()
            assert lookup.lookup("python asyncio") == ""

    def test_open_url_rejects_non_http_schemes(self) -> None:
        lookup = BrowserLookup()
        with patch(
            "dova.integrations.browser_lookup.launch_firefox_url",
        ) as mock_launch:
            assert not lookup.open_url("file:///etc/passwd")
            assert not lookup.open_url("javascript:alert(1)")
            mock_launch.assert_not_called()

    def test_firefox_not_found_returns_false_without_fallback_browser(self) -> None:
        from dova.integrations.browser_lookup import launch_firefox_url

        with (
            patch(
                "dova.integrations.browser_lookup.find_firefox_binary",
                return_value=None,
            ),
            patch(
                "dova.integrations.browser_lookup.webbrowser",
                create=True,
            ) as mock_wb,
        ):
            assert not launch_firefox_url("https://example.com")
            mock_wb.open.assert_not_called()

    def test_format_lookup_results_respects_max_chars(self) -> None:
        results = [
            BrowserLookupResult(
                title="Title",
                url="https://example.com",
                snippet="x" * 500,
            ),
        ]
        formatted = format_lookup_results(results, max_chars=80)
        assert len(formatted) == 80
