# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>


import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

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
            assert code == 0
            assert "repo:" in out
            assert "issue:" in out

            code, out = cli.execute('gh repo create demo-app -d "Sample app" --public')
            assert code == 0
            assert "vtuber-ai/demo-app" in out

            code, out = cli.execute(
                'gh issue create -t "Add parser" -b "Parse inputs" -l feat',
            )
            assert code == 0
            assert "#1" in out

            code, out = cli.execute("gh issue list --state open")
            assert code == 0
            assert "Add parser" in out

            code, out = cli.execute("gh issue view 1")
            assert code == 0
            assert "Parse inputs" in out
            assert "OPEN" in out

            code, out = cli.execute("gh issue close 1")
            assert code == 0
            assert "Closed issue #1" in out

            # Reload from persisted JSON in a brand new instance
            reloaded = FakeGHCLI(state_path=state_file, owner="vtuber-ai")
            code, out = reloaded.execute("gh issue list --state closed")
            assert code == 0
            assert "Add parser" in out
            assert state_file.is_file()


class TestFirefoxReadOnlySearch(unittest.TestCase):
    def test_site_search_urls_for_all_three_sources(self) -> None:
        assert (
            build_site_search_url("stackoverflow", "python asyncio")
            == "https://stackoverflow.com/search?q=python+asyncio"
        )
        assert (
            build_site_search_url("python_docs", "pathlib")
            == "https://docs.python.org/3/search.html?q=pathlib"
        )
        assert build_site_search_url("github", "tkinter") == "https://github.com/search?q=tkinter"

    def test_open_in_firefox_is_headed_never_headless(self) -> None:
        lookup = BrowserLookup()
        with (
            patch(
                "source.integrations.browser_lookup.find_firefox_binary",
                return_value="/usr/bin/firefox",
            ),
            patch("source.integrations.browser_lookup.subprocess.Popen") as mock_popen,
        ):
            assert lookup.open_in_firefox(
                "https://docs.python.org/3/search.html?q=dict",
            )
            args = mock_popen.call_args.args[0]
            assert args[0] == "/usr/bin/firefox"
            assert "--headless" not in args
            assert "-headless" not in args

    def test_search_dev_sources_covers_all_three_sites(self) -> None:
        sample = [
            BrowserLookupResult(
                title="Result",
                url="https://example.com",
                snippet="Info",
            ),
        ]
        with (
            patch.dict(os.environ, {"BROWSER_LOOKUP_ENABLED": "1"}, clear=True),
            patch.object(BrowserLookup, "search", return_value=sample) as mock_search,
            patch.object(
                BrowserLookup,
                "open_in_firefox",
                return_value=True,
            ) as mock_ff,
        ):
            lookup = BrowserLookup()
            results = lookup.search_dev_sources("asyncio", open_firefox=True)
            assert set(results.keys()) == {"stackoverflow", "python_docs", "github"}
            assert mock_search.call_count == 3
            assert mock_ff.call_count == 3


class TestStrictlyLocalVoiceAndVision(unittest.TestCase):
    def test_voice_rejects_cloud_backends_and_missing_local_stt(self) -> None:
        env = {
            "TTS_ENABLED": "1",
            "TTS_BACKEND": "openai",
            "STT_ENABLED": "1",
            "STT_BACKEND": "google",
        }
        with patch.dict(os.environ, env, clear=True):
            vb = VoiceBridge()
            with pytest.raises(RuntimeError):
                vb.speak("hello")
            with pytest.raises(RuntimeError):
                vb.start()

        with (
            patch.dict(
                os.environ,
                {"STT_ENABLED": "1", "STT_BACKEND": "faster_whisper"},
                clear=True,
            ),
            patch("source.integrations.voice_bridge.WhisperModel", new=None),
        ):
            vb2 = VoiceBridge()
            with pytest.raises(RuntimeError):
                vb2.start()

    def test_voice_has_no_external_http_imports(self) -> None:
        text = Path("source/integrations/voice_bridge.py").read_text(encoding="utf-8")
        assert "urllib" not in text
        assert "OPENAI_API_KEY" not in text
        assert "recognize_google" not in text

    def test_vision_fails_loudly_without_local_model_and_has_no_cloud_api(self) -> None:
        text = Path("source/integrations/vision_bridge.py").read_text(encoding="utf-8")
        assert "urllib" not in text
        assert "VISION_API_KEY" not in text
        assert "OPENAI_API_KEY" not in text

        with tempfile.TemporaryDirectory() as tmp:
            missing_model = Path(tmp) / "missing-vision.gguf"
            with patch.dict(
                os.environ,
                {"VISION_ENABLED": "1", "VISION_MODEL_PATH": str(missing_model)},
                clear=True,
            ):
                vb = VisionBridge()
                with pytest.raises(FileNotFoundError):
                    vb.describe_image("aGVsbG8=")


class TestSpecMarkdownPlainLanguage(unittest.TestCase):
    def test_spec_md_has_no_code_blocks(self) -> None:
        spec_path = Path("spec.md")
        assert spec_path.is_file()
        content = spec_path.read_text(encoding="utf-8")
        assert "```" not in content
        assert "~~~" not in content


class TestManagerOAuthIsolation(unittest.TestCase):
    def test_supported_platforms_and_pkce(self) -> None:
        assert SUPPORTED_PLATFORMS == ("youtube", "twitch", "x", "kick", "github")
        verifier, challenge = generate_pkce_pair()
        assert len(verifier) > 32
        assert verifier != challenge
        assert "=" not in challenge

    def test_load_oauth_config_from_env_and_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "manager_oauth_apps.json"
            cfg.write_text(
                json.dumps(
                    {"twitch": {"client_id": "file-id", "client_secret": "file-secret"}},
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"TWITCH_CLIENT_ID": "env-id"}, clear=True):
                loaded = load_oauth_app_config("twitch", config_path=cfg)
                assert loaded["client_id"] == "env-id"
                assert loaded["client_secret"] == "file-secret"

    def test_session_store_persists_and_auto_refreshes_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "manager_sessions.json"
            with patch(
                "source.integrations.account_manager._try_import_keyring",
                return_value=None,
            ):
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
                assert manager.status("twitch") == "connected"

                refreshed: AccountSession = {
                    **expired,
                    "access_token": "new-tok",
                    "expires_at": time.time() + 3600,
                }
                with patch.object(
                    manager,
                    "_refresh_session",
                    return_value=refreshed,
                ) as mock_refresh:
                    token = manager.get_valid_access_token("twitch")
                    assert token == "new-tok"
                    mock_refresh.assert_called_once()

                manager.disconnect("twitch")
                assert manager.status("twitch") == "disconnected"

    def test_account_manager_never_imports_fake_gh_cli(self) -> None:
        text = Path("source/integrations/account_manager.py").read_text(
            encoding="utf-8",
        )
        assert "from source.core.fake_gh_cli" not in text
        assert "import fake_gh_cli" not in text
