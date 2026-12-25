from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from source.integrations.discord_bridge import DiscordBridge, _parse_messages
from source.integrations.github_bridge import GitHubBridge
from source.integrations.stream_chat import StreamChatReader
from source.integrations.x_bridge import XBridge


class TestIntegrations(unittest.TestCase):
    def test_stream_chat_inactive_without_env(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            reader = StreamChatReader()
            self.assertEqual(reader.active_platforms(), [])
            self.assertEqual(reader.poll_messages(), [])

    def test_stream_chat_detects_configured_platforms(self) -> None:
        env = {"TWITCH_CHANNEL": "#MyChannel", "KICK_CHANNEL": "KickUser"}
        with (
            patch.dict(os.environ, env, clear=True),
            patch("source.integrations.stream_chat.websockets", new=object()),
        ):
            reader = StreamChatReader()
            self.assertEqual(reader.twitch_channel, "mychannel")
            self.assertEqual(reader.kick_channel, "kickuser")
            self.assertEqual(reader.active_platforms(), ["twitch", "kick"])

    def test_stream_chat_skips_websocket_platforms_when_websockets_missing(self) -> None:
        env = {
            "TWITCH_CHANNEL": "mychannel",
            "KICK_CHANNEL": "kickuser",
            "YOUTUBE_API_KEY": "key",
            "YOUTUBE_LIVE_CHAT_ID": "chat-id",
        }
        with (
            patch.dict(os.environ, env, clear=True),
            patch("source.integrations.stream_chat.websockets", new=None),
        ):
            reader = StreamChatReader()
            self.assertEqual(reader.active_platforms(), ["youtube"])

    def test_x_bridge_inactive_and_clamps_interval(self) -> None:
        with patch.dict(os.environ, {"X_POLL_INTERVAL_SEC": "1"}, clear=True):
            bridge = XBridge()
            self.assertFalse(bridge.can_read)
            self.assertFalse(bridge.can_post)
            self.assertEqual(bridge.poll_interval_sec, 15.0)
            self.assertEqual(bridge.poll_messages(), [])

    def test_github_bridge_inactive_and_clamps_interval(self) -> None:
        with patch.dict(os.environ, {"GITHUB_POLL_INTERVAL_SEC": "3"}, clear=True):
            bridge = GitHubBridge()
            self.assertFalse(bridge.can_read)
            self.assertFalse(bridge.can_post)
            self.assertEqual(bridge.poll_interval_sec, 15.0)
            self.assertEqual(bridge.poll_messages(), [])

    def test_discord_bridge_inactive_and_clamps_interval(self) -> None:
        with patch.dict(os.environ, {"DISCORD_POLL_INTERVAL_SEC": "1"}, clear=True):
            bridge = DiscordBridge()
            self.assertFalse(bridge.can_read)
            self.assertFalse(bridge.can_post)
            self.assertEqual(bridge.poll_interval_sec, 5.0)
            self.assertEqual(bridge.poll_messages(), [])

    def test_discord_bridge_capabilities(self) -> None:
        with patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/tok"}, clear=True):
            bridge = DiscordBridge()
            self.assertFalse(bridge.can_read)
            self.assertTrue(bridge.can_post)

        with patch.dict(os.environ, {"DISCORD_BOT_TOKEN": "tok", "DISCORD_CHANNEL_ID": "123"}, clear=True):
            bridge = DiscordBridge()
            self.assertTrue(bridge.can_read)
            self.assertTrue(bridge.can_post)

    def test_discord_parse_messages_skips_bots_and_deduplicates(self) -> None:
        raw = [
            {"id": "20", "content": "second", "author": {"username": "bob", "global_name": "Bob"}},
            {"id": "15", "content": "bot noise", "author": {"username": "mybot", "bot": True}},
            {"id": "10", "content": "first", "author": {"username": "alice"}},
        ]
        seen: set[str] = set()
        msgs, newest = _parse_messages(raw, seen)
        self.assertEqual(newest, "20")
        self.assertEqual([(m.platform, m.author, m.text) for m in msgs], [
            ("discord", "alice", "first"),
            ("discord", "Bob", "second"),
        ])
        msgs_again, _ = _parse_messages(raw, seen)
        self.assertEqual(msgs_again, [])


if __name__ == "__main__":
    unittest.main()
