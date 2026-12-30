from __future__ import annotations

import unittest
from unittest.mock import patch

from source.environment.fake_env import FakeGitRepo, VirtualWeather


class TestFakeGitRepo(unittest.TestCase):
    def test_commit_branch_recent_logs_and_reset(self) -> None:
        repo = FakeGitRepo()
        self.assertEqual(repo.branch, "main")

        repo.checkout_branch("feat/ui")
        self.assertEqual(repo.branch, "feat/ui")

        c1 = repo.commit("a.py", "first", "01:15")
        c2 = repo.commit("b.py", "second", "01:16", is_merge=True)
        self.assertEqual(len(c1["hash"]), 7)
        self.assertTrue(c2["is_merge"])

        logs = repo.recent_logs(limit=2)
        self.assertEqual([c["file"] for c in logs], ["b.py", "a.py"])

        repo.reset()
        self.assertEqual(repo.branch, "main")
        self.assertEqual(repo.commits, [])


class TestVirtualWeather(unittest.TestCase):
    def test_cycle_weather_and_volume_clamping(self) -> None:
        with patch("source.environment.fake_env.create_audio_player") as mock_player_cls:
            weather = VirtualWeather("rain.wav", volume_percent=20, change_interval_sec=600.0)
            mock_player = mock_player_cls.return_value

            self.assertIn("°C", weather.badge_text())
            self.assertEqual(weather.set_rain_volume(-5), 0)
            self.assertEqual(weather.set_rain_volume(150), 100)

            weather.set_rain_enabled(False)
            mock_player.stop.assert_called()

            first_name = weather.state.name
            nxt = weather.cycle_weather()
            self.assertNotEqual(nxt["name"], first_name)

            weather.stop_audio()
            mock_player.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
