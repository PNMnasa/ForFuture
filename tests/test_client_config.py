import importlib
import sys
from pathlib import Path
from unittest.mock import patch

from dova import config


def test_frozen_build_resolves_project_root_from_executable() -> None:
    try:
        with patch.object(sys, "frozen", True, create=True):
            importlib.reload(config)
            assert Path(sys.executable).resolve().parent == config.PROJECT_ROOT
            assert config.STATE_DIR == config.PROJECT_ROOT / ".keysound"
            assert config.MODELS_DIR == config.PROJECT_ROOT / "models"
    finally:
        # The patch is removed by now, so this reload restores the checkout root.
        importlib.reload(config)
    assert Path(__file__).resolve().parent.parent == config.PROJECT_ROOT


def test_asset_and_model_paths_follow_project_root() -> None:
    assert config.ASSETS_DIR == config.PROJECT_ROOT / "assets"
    assert config.KEYBOARD_CONFIG_PATH == config.KEYBOARD_DIR / "config.json"
    assert config.KEYBOARD_WAV_PATH == config.KEYBOARD_DIR / "concatenated_audio.wav"
    assert config.CODE_MODEL_PATH == config.MODELS_DIR / ("qwen2.5-coder-1.5b-instruct-q4_k_m.gguf")
    assert config.CHAT_MODEL_PATH == config.MODELS_DIR / "qwen2.5-0.5b-instruct-q4_k_m.gguf"
    assert config.RAIN_WAV_PATH == config.RAIN_DIR / "WE Heavy Inside Rain 1.wav"
