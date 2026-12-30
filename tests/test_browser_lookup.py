from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from source.integrations.browser_lookup import (
    BrowserLookup,
    BrowserLookupResult,
    build_search_url,
    extract_text_from_html,
    format_lookup_results,
    parse_search_results,
)

_SAMPLE_DDG_HTML = """
<html>
  <body>
    <div class="result">
      <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2Flibrary%2Fasyncio.html">
        asyncio — Asynchronous I/O
      </a>
      <a class="result__snippet">
        asyncio is a library to write <b>concurrent</b> code using async/await.
      </a>
    </div>
    <div class="result">
      <a class="result__a" href="https://fastapi.tiangolo.com/tutorial/">
        FastAPI Tutorial
      </a>
      <div class="result__snippet">Build APIs with Python type hints.</div>
    </div>
  </body>
</html>
"""


class TestBrowserLookup(unittest.TestCase):
    def test_enabled_by_default_and_can_be_disabled(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            lookup = BrowserLookup()
            self.assertTrue(lookup.is_enabled)
            self.assertTrue(lookup.open_in_browser)

        with patch.dict(os.environ, {"BROWSER_LOOKUP_ENABLED": "0"}, clear=True):
            disabled = BrowserLookup()
            self.assertFalse(disabled.is_enabled)
            self.assertEqual(disabled.search("python asyncio"), [])
            self.assertEqual(disabled.lookup("python asyncio"), "")
            self.assertEqual(disabled.fetch_page("https://example.com"), "")

    def test_clamps_timeout_and_max_chars(self) -> None:
        env = {
            "BROWSER_LOOKUP_ENABLED": "1",
            "BROWSER_LOOKUP_OPEN": "true",
            "BROWSER_LOOKUP_TIMEOUT_SEC": "0.5",
            "BROWSER_LOOKUP_MAX_CHARS": "50",
        }
        with patch.dict(os.environ, env, clear=True):
            lookup = BrowserLookup()
            self.assertTrue(lookup.is_enabled)
            self.assertTrue(lookup.open_in_browser)
            self.assertEqual(lookup.timeout_sec, 2.0)
            self.assertEqual(lookup.max_chars, 200)

    def test_build_search_url(self) -> None:
        url = build_search_url("  python   asyncio queue ")
        self.assertEqual(url, "https://html.duckduckgo.com/html/?q=python+asyncio+queue")

    def test_extract_text_from_html_skips_scripts_and_styles(self) -> None:
        html = (
            "<html><head><style>body{color:red;}</style>"
            "<script>console.log('secret');</script></head>"
            "<body><h1>Docs</h1><p>Hello <b>world</b>!</p></body></html>"
        )
        self.assertEqual(extract_text_from_html(html), "Docs Hello world!")
        self.assertEqual(extract_text_from_html(html, max_chars=10), "Docs Hello")

    def test_parse_search_results_unwraps_ddg_redirect(self) -> None:
        results = parse_search_results(_SAMPLE_DDG_HTML, max_results=2)
        self.assertEqual(
            results,
            [
                BrowserLookupResult(
                    title="asyncio — Asynchronous I/O",
                    url="https://docs.python.org/3/library/asyncio.html",
                    snippet="asyncio is a library to write concurrent code using async/await.",
                ),
                BrowserLookupResult(
                    title="FastAPI Tutorial",
                    url="https://fastapi.tiangolo.com/tutorial/",
                    snippet="Build APIs with Python type hints.",
                ),
            ],
        )

    def test_lookup_returns_formatted_results_and_opens_firefox_searches(self) -> None:
        env = {"BROWSER_LOOKUP_ENABLED": "1", "BROWSER_LOOKUP_OPEN": "1"}
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(BrowserLookup, "_fetch_html", return_value=_SAMPLE_DDG_HTML),
            patch.object(BrowserLookup, "open_in_firefox", return_value=True) as mock_ff,
            patch("source.integrations.browser_lookup.launch_firefox_url") as mock_conv,
        ):
            lookup = BrowserLookup()
            text = lookup.lookup("python asyncio")
            self.assertIn("asyncio — Asynchronous I/O", text)
            self.assertIn("https://docs.python.org/3/library/asyncio.html", text)
            opened = [call.args[0] for call in mock_ff.call_args_list]
            self.assertEqual(
                opened,
                [
                    "https://stackoverflow.com/search?q=python+asyncio",
                    "https://docs.python.org/3/search.html?q=python+asyncio",
                    "https://github.com/search?q=python+asyncio",
                ],
            )
            mock_conv.assert_not_called()

    def test_lookup_handles_network_failure_gracefully(self) -> None:
        env = {"BROWSER_LOOKUP_ENABLED": "1", "BROWSER_LOOKUP_OPEN": "0"}
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(BrowserLookup, "_fetch_html", side_effect=OSError("offline")),
        ):
            lookup = BrowserLookup()
            self.assertEqual(lookup.lookup("python asyncio"), "")

    def test_open_url_rejects_non_http_schemes(self) -> None:
        lookup = BrowserLookup()
        with patch("source.integrations.browser_lookup.launch_firefox_url") as mock_launch:
            self.assertFalse(lookup.open_url("file:///etc/passwd"))
            self.assertFalse(lookup.open_url("javascript:alert(1)"))
            mock_launch.assert_not_called()

    def test_firefox_not_found_returns_false_without_fallback_browser(self) -> None:
        from source.integrations.browser_lookup import launch_firefox_url

        with (
            patch("source.integrations.browser_lookup.find_firefox_binary", return_value=None),
            patch("source.integrations.browser_lookup.webbrowser", create=True) as mock_wb,
        ):
            self.assertFalse(launch_firefox_url("https://example.com"))
            mock_wb.open.assert_not_called()

    def test_format_lookup_results_respects_max_chars(self) -> None:
        results = [
            BrowserLookupResult(title="Title", url="https://example.com", snippet="x" * 500)
        ]
        formatted = format_lookup_results(results, max_chars=80)
        self.assertEqual(len(formatted), 80)
