# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: D100, D101, D102 - pydocstyle is not enforced
# ruff: noqa: PLR2004 - magic numbers are readable here
# ruff: noqa: S101 - asserts are standard in tests/experiments
import base64
import hashlib
import os
import unittest
from unittest.mock import patch

from source.core.memory import StudioMemory
from source.integrations.obs_bridge import OBSBridge, compute_obs_auth
from source.integrations.vision_bridge import VisionBridge
from source.integrations.voice_bridge import VoiceBridge


class TestStudioMemory(unittest.TestCase):
    def test_facts_crud_and_context(self) -> None:
        with StudioMemory(db_path=":memory:", enabled=True) as mem:
            assert mem.remember_fact("theme", "dracula", category="ui")
            assert mem.remember_fact("sprint:demo", "abc1234 - demo app", category="sprint")
            facts = mem.recall_facts(limit=10)
            assert len(facts) == 2
            assert mem.recall_facts(category="ui") == [{"key": "theme", "value": "dracula", "category": "ui"}]
            assert "theme: dracula" in mem.build_context_snippet()
            assert mem.delete_fact("theme")
            assert not mem.delete_fact("missing")

    def test_messages_chronological_order(self) -> None:
        with StudioMemory(db_path=":memory:", enabled=True) as mem:
            mem.log_message("lounge", "@PM", "first")
            mem.log_message("pair", "@Coder", "other")
            mem.log_message("lounge", "@Intern", "second")
            lounge = mem.recent_messages(channel="lounge", limit=10)
            assert [m["text"] for m in lounge] == ["first", "second"]

    def test_disabled_memory_is_noop(self) -> None:
        with StudioMemory(db_path=":memory:", enabled=False) as mem:
            assert not mem.remember_fact("k", "v")
            assert mem.recall_facts() == []
            assert not mem.log_message("lounge", "@PM", "hi")
            assert mem.recent_messages() == []
            assert mem.build_context_snippet() == ""


class TestVoiceVisionOBS(unittest.TestCase):
    def test_voice_bridge_inactive_without_env(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            bridge = VoiceBridge()
            assert not bridge.can_speak
            assert not bridge.can_listen
            assert not bridge.speak_async("hello")
            assert bridge.poll_messages() == []

    def test_vision_bridge_inactive_and_clamps_interval(self) -> None:
        with patch.dict(os.environ, {"VISION_POLL_INTERVAL_SEC": "2"}, clear=True):
            bridge = VisionBridge()
            assert not bridge.is_active
            assert bridge.poll_interval_sec == 15.0
            assert bridge.poll_messages() == []

    def test_obs_auth_sha256_vector(self) -> None:
        password, salt, challenge = "secret", "salty", "chall"
        secret = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode("ascii")
        expected = base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode("ascii")
        assert compute_obs_auth(password, salt, challenge) == expected

    def test_obs_bridge_scene_map_and_inactive_without_ws(self) -> None:
        env = {"OBS_WS_URL": "ws://127.0.0.1:4455", "OBS_SCENE_MAP": '{"writing": "Coding"}'}
        with (
            patch.dict(os.environ, env, clear=True),
            patch("source.integrations.obs_bridge.websockets", new=None),
        ):
            bridge = OBSBridge()
            assert not bridge.is_configured
            assert bridge.scene_map == {"WRITING": "Coding"}
            assert not bridge.trigger_state("WRITING")

        with (
            patch.dict(os.environ, env, clear=True),
            patch("source.integrations.obs_bridge.websockets", new=object()),
        ):
            bridge = OBSBridge()
            assert bridge.is_configured
            assert bridge.trigger_state("writing")
            assert not bridge.trigger_state("UNKNOWN")


if __name__ == "__main__":
    unittest.main()
