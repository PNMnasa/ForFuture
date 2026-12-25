from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from source.core.fake_gh_cli import FakeGHCLI
from source.integrations.account_manager import (
    SUPPORTED_PLATFORMS,
    AccountManager,
    AccountSession,
    SessionStore,
    generate_pkce_pair,
    load_oauth_app_config,
)
from source.integrations.browser_lookup import (
    BrowserLookup,
    BrowserLookupResult,
    build_site_search_url,
)
from source.integrations.vision_bridge import VisionBridge
from source.integrations.voice_bridge import VoiceBridge


class TestFakeGHCLI(unittest.TestCase):
    def test_repo_issue_lifecycle_persists_locally(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "fake_gh_state.json"
            cli = FakeGHCLI(state_path=state_file, owner="vtuber-ai")

            code, out = cli.execute("gh --help")
            self.assertEqual(code, 0)
            self.assertIn("repo:", out)
            self.assertIn("issue:", out)

            code, out = cli.execute('gh repo create demo-app -d "Sample app" --public')
            self.assertEqual(code, 0)
            self.assertIn("vtuber-ai/demo-app", out)

            code, out = cli.execute('gh issue create -t "Add parser" -b "Parse inputs" -l feat')
            self.assertEqual(code, 0)
            self.assertIn("#1", out)

            code, out = cli.execute("gh issue list --state open")
            self.assertEqual(code, 0)
            self.assertIn("Add parser", out)

            code, out = cli.execute("gh issue view 1")
            self.assertEqual(code, 0)
            self.assertIn("Parse inputs", out)
            self.assertIn("OPEN", out)

            code, out = cli.execute("gh issue close 1")
            self.assertEqual(code, 0)
            self.assertIn("Closed issue #1", out)

            # Reload from persisted JSON in a brand new instance
            reloaded = FakeGHCLI(state_path=state_file, owner="vtuber-ai")
            code, out = reloaded.execute("gh issue list --state closed")
            self.assertEqual(code, 0)
            self.assertIn("Add parser", out)
            self.assertTrue(state_file.is_file())


class TestFirefoxReadOnlySearch(unittest.TestCase):
    def test_site_search_urls_for_all_three_sources(self) -> None:
        self.assertEqual(
            build_site_search_url("stackoverflow", "python asyncio"),
            "https://stackoverflow.com/search?q=python+asyncio",
        )
        self.assertEqual(
            build_site_search_url("python_docs", "pathlib"),
            "https://docs.python.org/3/search.html?q=pathlib",
        )
        self.assertEqual(
            build_site_search_url("github", "tkinter"),
            "https://github.com/search?q=tkinter",
        )

    def test_open_in_firefox_is_headed_never_headless(self) -> None:
        lookup = BrowserLookup()
        with (
            patch("source.integrations.browser_lookup.find_firefox_binary", return_value="/usr/bin/firefox"),
            patch("source.integrations.browser_lookup.subprocess.Popen") as mock_popen,
        ):
            self.assertTrue(lookup.open_in_firefox("https://docs.python.org/3/search.html?q=dict"))
            args = mock_popen.call_args.args[0]
            self.assertEqual(args[0], "/usr/bin/firefox")
            self.assertNotIn("--headless", args)
            self.assertNotIn("-headless", args)

    def test_search_dev_sources_covers_all_three_sites(self) -> None:
        sample = [BrowserLookupResult(title="Result", url="https://example.com", snippet="Info")]
        with (
            patch.dict(os.environ, {"BROWSER_LOOKUP_ENABLED": "1"}, clear=True),
            patch.object(BrowserLookup, "search", return_value=sample) as mock_search,
            patch.object(BrowserLookup, "open_in_firefox", return_value=True) as mock_ff,
        ):
            lookup = BrowserLookup()
            results = lookup.search_dev_sources("asyncio", open_firefox=True)
            self.assertEqual(set(results.keys()), {"stackoverflow", "python_docs", "github"})
            self.assertEqual(mock_search.call_count, 3)
            self.assertEqual(mock_ff.call_count, 3)


class TestStrictlyLocalVoiceAndVision(unittest.TestCase):
    def test_voice_rejects_cloud_backends_and_missing_local_stt(self) -> None:
        env = {"TTS_ENABLED": "1", "TTS_BACKEND": "openai", "STT_ENABLED": "1", "STT_BACKEND": "google"}
        with patch.dict(os.environ, env, clear=True):
            vb = VoiceBridge()
            with self.assertRaises(RuntimeError):
                vb.speak("hello")
            with self.assertRaises(RuntimeError):
                vb.start()

        with (
            patch.dict(os.environ, {"STT_ENABLED": "1", "STT_BACKEND": "faster_whisper"}, clear=True),
            patch("source.integrations.voice_bridge.WhisperModel", new=None),
        ):
            vb2 = VoiceBridge()
            with self.assertRaises(RuntimeError):
                vb2.start()

    def test_voice_has_no_external_http_imports(self) -> None:
        text = Path("source/integrations/voice_bridge.py").read_text(encoding="utf-8")
        self.assertNotIn("urllib", text)
        self.assertNotIn("OPENAI_API_KEY", text)
        self.assertNotIn("recognize_google", text)

    def test_vision_fails_loudly_without_local_model_and_has_no_cloud_api(self) -> None:
        text = Path("source/integrations/vision_bridge.py").read_text(encoding="utf-8")
        self.assertNotIn("urllib", text)
        self.assertNotIn("VISION_API_KEY", text)
        self.assertNotIn("OPENAI_API_KEY", text)

        with tempfile.TemporaryDirectory() as tmp:
            missing_model = Path(tmp) / "missing-vision.gguf"
            with patch.dict(
                os.environ,
                {"VISION_ENABLED": "1", "VISION_MODEL_PATH": str(missing_model)},
                clear=True,
            ):
                vb = VisionBridge()
                with self.assertRaises(FileNotFoundError):
                    vb.describe_image("aGVsbG8=")


class TestSpecMarkdownPlainLanguage(unittest.TestCase):
    def test_spec_md_has_no_code_blocks(self) -> None:
        spec_path = Path("spec.md")
        self.assertTrue(spec_path.is_file())
        content = spec_path.read_text(encoding="utf-8")
        self.assertNotIn("```", content)
        self.assertNotIn("~~~", content)


class TestManagerOAuthIsolation(unittest.TestCase):
    def test_supported_platforms_and_pkce(self) -> None:
        self.assertEqual(SUPPORTED_PLATFORMS, ("youtube", "twitch", "x", "kick", "github"))
        verifier, challenge = generate_pkce_pair()
        self.assertGreater(len(verifier), 32)
        self.assertNotEqual(verifier, challenge)
        self.assertNotIn("=", challenge)

    def test_load_oauth_config_from_env_and_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "manager_oauth_apps.json"
            cfg.write_text(
                json.dumps({"twitch": {"client_id": "file-id", "client_secret": "file-secret"}}),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"TWITCH_CLIENT_ID": "env-id"}, clear=True):
                loaded = load_oauth_app_config("twitch", config_path=cfg)
                self.assertEqual(loaded["client_id"], "env-id")
                self.assertEqual(loaded["client_secret"], "file-secret")

    def test_session_store_persists_and_auto_refreshes_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "manager_sessions.json"
            with patch("source.integrations.account_manager._try_import_keyring", return_value=None):
                store = SessionStore(fallback_path=store_path)
                manager = AccountManager(store=store, config_path=None)

                expired: AccountSession = {
                    "platform": "twitch",
                    "account_label": "Streamer",
                    "access_token": "old-tok",
                    "refresh_token": "ref-tok",
                    "expires_at": time.time() - 10,
                    "scopes": ["chat:read"],
                    "auth_method": "device_flow",
                }
                store.save(expired)
                self.assertEqual(manager.status("twitch"), "connected")

                refreshed: AccountSession = {
                    **expired,
                    "access_token": "new-tok",
                    "expires_at": time.time() + 3600,
                }
                with patch.object(manager, "_refresh_session", return_value=refreshed) as mock_refresh:
                    token = manager.get_valid_access_token("twitch")
                    self.assertEqual(token, "new-tok")
                    mock_refresh.assert_called_once()

                manager.disconnect("twitch")
                self.assertEqual(manager.status("twitch"), "disconnected")

    def test_account_manager_never_imports_fake_gh_cli(self) -> None:
        text = Path("source/integrations/account_manager.py").read_text(encoding="utf-8")
        self.assertNotIn("from source.core.fake_gh_cli", text)
        self.assertNotIn("import fake_gh_cli", text)
