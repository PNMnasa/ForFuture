import unittest
lazy from pathlib import Path

from dova import config


class TestConfigPaths(unittest.TestCase):
    def test_project_root_exists_and_is_absolute(self) -> None:
        assert config.PROJECT_ROOT.is_absolute()
        assert config.PROJECT_ROOT.is_dir()

    def test_all_configured_paths_are_under_project_root(self) -> None:
        paths: list[Path] = [
            config.ASSETS_DIR,
            config.KEYBOARD_DIR,
            config.RAIN_DIR,
            config.MODELS_DIR,
            config.KEYBOARD_CONFIG_PATH,
            config.KEYBOARD_WAV_PATH,
            config.RAIN_WAV_PATH,
            config.CODE_MODEL_PATH,
            config.CHAT_MODEL_PATH,
            config.STATE_DIR,
            config.VTUBER_TOKEN_PATH,
            config.LOG_FILE_PATH,
            config.MEMORY_DB_PATH,
            config.FAKE_GH_STATE_PATH,
            config.MANAGER_OAUTH_CONFIG_PATH,
            config.MANAGER_SESSIONS_PATH,
            config.LOCAL_VISION_MODEL_PATH,
        ]
        for path in paths:
            assert path.is_absolute(), f"{path} should be absolute"
            assert path.is_relative_to(config.PROJECT_ROOT), (
                f"{path} should be under {config.PROJECT_ROOT}"
            )

    def test_runtime_state_paths_live_in_state_dir(self) -> None:
        state_paths: list[Path] = [
            config.VTUBER_TOKEN_PATH,
            config.LOG_FILE_PATH,
            config.MEMORY_DB_PATH,
            config.FAKE_GH_STATE_PATH,
            config.MANAGER_OAUTH_CONFIG_PATH,
            config.MANAGER_SESSIONS_PATH,
        ]
        for path in state_paths:
            assert path.parent == config.STATE_DIR, f"{path} should live under {config.STATE_DIR}"


if __name__ == "__main__":
    unittest.main()
