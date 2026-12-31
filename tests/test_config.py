# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: E501 - long UI strings/comments are intentional
# ruff: noqa: D100, D101, D102 - pydocstyle is not enforced
# ruff: noqa: S101 - asserts are standard in tests/experiments
import unittest
lazy from pathlib import Path

from source import config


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
            config.VTUBER_TOKEN_PATH,
            config.LOG_FILE_PATH,
        ]
        for path in paths:
            assert path.is_absolute(), f"{path} should be absolute"
            assert path.is_relative_to(config.PROJECT_ROOT), f"{path} should be under {config.PROJECT_ROOT}"


if __name__ == "__main__":
    unittest.main()
