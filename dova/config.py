"""Centralized, absolute paths shared by the whole application.

Derived from this file's location so the app can be launched from any cwd.
"""

import sys
from pathlib import Path

# Frozen (PyInstaller onedir) builds keep assets/, models/ and writable files
# next to the executable; source checkouts derive the root from this file.
PROJECT_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent.parent
)

ASSETS_DIR = PROJECT_ROOT / "assets"
KEYBOARD_DIR = ASSETS_DIR / "keyboard"
RAIN_DIR = ASSETS_DIR / "rain"
MODELS_DIR = PROJECT_ROOT / "models"
# Gitignored runtime state (logs, memory DB, OAuth sessions, simulated gh state).
STATE_DIR = PROJECT_ROOT / ".keysound"

KEYBOARD_CONFIG_PATH = KEYBOARD_DIR / "config.json"
KEYBOARD_WAV_PATH = KEYBOARD_DIR / "concatenated_audio.wav"
RAIN_WAV_PATH = RAIN_DIR / "WE Heavy Inside Rain 1.wav"

CODE_MODEL_PATH = MODELS_DIR / "qwen2.5-coder-1.5b-instruct-q4_k_m.gguf"
CHAT_MODEL_PATH = MODELS_DIR / "qwen2.5-0.5b-instruct-q4_k_m.gguf"

LOG_FILE_PATH = STATE_DIR / "keysound.log"

VTUBER_TOKEN_PATH = STATE_DIR / "vts_token.txt"
MEMORY_DB_PATH = STATE_DIR / "memory.db"
FAKE_GH_STATE_PATH = STATE_DIR / "fake_gh_state.json"
MANAGER_OAUTH_CONFIG_PATH = STATE_DIR / "manager_oauth_apps.json"
MANAGER_SESSIONS_PATH = STATE_DIR / "manager_sessions.json"
LOCAL_VISION_MODEL_PATH = MODELS_DIR / "vision-model.gguf"
