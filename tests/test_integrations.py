# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>


# pyright: reportPrivateUsage=false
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
            assert reader.active_platforms() == []
            assert reader.poll_messages() == []

    def test_stream_chat_detects_configured_platforms(self) -> None:
        env = {"TWITCH_CHANNEL": "#MyChannel", "KICK_CHANNEL": "KickUser"}
        with (
            patch.dict(os.environ, env, clear=True),
            patch("source.integrations.stream_chat.websockets", new=object()),
        ):
            reader = StreamChatReader()
            assert reader.twitch_channel == "mychannel"
            assert reader.kick_channel == "kickuser"
            assert reader.active_platforms() == ["twitch", "kick"]

    def test_stream_chat_skips_websocket_platforms_when_websockets_missing(
        self,
    ) -> None:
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
            assert reader.active_platforms() == ["youtube"]

    def test_x_bridge_inactive_and_clamps_interval(self) -> None:
        with patch.dict(os.environ, {"X_POLL_INTERVAL_SEC": "1"}, clear=True):
            bridge = XBridge()
            assert not bridge.can_read
            assert not bridge.can_post
            assert bridge.poll_interval_sec == 15.0
            assert bridge.poll_messages() == []

    def test_github_bridge_inactive_and_clamps_interval(self) -> None:
        with patch.dict(os.environ, {"GITHUB_POLL_INTERVAL_SEC": "3"}, clear=True):
            bridge = GitHubBridge()
            assert not bridge.can_read
            assert not bridge.can_post
            assert bridge.poll_interval_sec == 15.0
            assert bridge.poll_messages() == []

    def test_discord_bridge_inactive_and_clamps_interval(self) -> None:
        with patch.dict(os.environ, {"DISCORD_POLL_INTERVAL_SEC": "1"}, clear=True):
            bridge = DiscordBridge()
            assert not bridge.can_read
            assert not bridge.can_post
            assert bridge.poll_interval_sec == 5.0
            assert bridge.poll_messages() == []

    def test_discord_bridge_capabilities(self) -> None:
        with patch.dict(
            os.environ,
            {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/tok"},
            clear=True,
        ):
            bridge = DiscordBridge()
            assert not bridge.can_read
            assert bridge.can_post

        with patch.dict(
            os.environ,
            {"DISCORD_BOT_TOKEN": "tok", "DISCORD_CHANNEL_ID": "123"},
            clear=True,
        ):
            bridge = DiscordBridge()
            assert bridge.can_read
            assert bridge.can_post

    def test_discord_parse_messages_skips_bots_and_deduplicates(self) -> None:
        raw = [
            {
                "id": "20",
                "content": "second",
                "author": {"username": "bob", "global_name": "Bob"},
            },
            {
                "id": "15",
                "content": "bot noise",
                "author": {"username": "mybot", "bot": True},
            },
            {"id": "10", "content": "first", "author": {"username": "alice"}},
        ]
        seen: set[str] = set()
        msgs, newest = _parse_messages(raw, seen)  # type: ignore[arg-type]
        assert newest == "20"
        assert [(m.platform, m.author, m.text) for m in msgs] == [
            ("discord", "alice", "first"),
            ("discord", "Bob", "second"),
        ]
        msgs_again, _ = _parse_messages(raw, seen)  # type: ignore[arg-type]
        assert msgs_again == []


if __name__ == "__main__":
    unittest.main()
