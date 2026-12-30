from __future__ import annotations

import ctypes
import os


class WindowsMCIPlayer:
    """Trình phát âm thanh nhẹ trên Windows dùng winmm MCI (không cần thư viện ngoài)."""

    def __init__(self, file_path: str, volume_percent: int = 50):
        self.file_path = os.path.abspath(file_path)
        self.volume = max(0, min(100, volume_percent)) * 10
        self._alias = f"mci_audio_{id(self)}"
        self._opened = False
        self._playing = False

    def _mci(self, cmd: str) -> int:
        if os.name != "nt":
            return -1
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return -1
        return int(windll.winmm.mciSendStringW(cmd, None, 0, None))

    def _ensure_opened(self) -> bool:
        if self._opened:
            return True
        if not os.path.exists(self.file_path):
            return False

        ext = os.path.splitext(self.file_path)[1].lower()
        mci_type = "waveaudio" if ext in (".wav", ".wave") else "mpegvideo"
        if self._mci(f'open "{self.file_path}" type {mci_type} alias {self._alias}') != 0:
            return False

        self._mci(f"setaudio {self._alias} volume to {self.volume}")
        self._opened = True
        return True

    def play_loop(self) -> bool:
        """Phát âm thanh lặp lại liên tục (dùng cho nhạc nền, tiếng mưa)."""
        if self._playing:
            return True
        if not self._ensure_opened():
            return False

        if self._mci(f"play {self._alias} repeat") != 0:
            self.close()
            return False

        self._playing = True
        return True

    def play_once(self) -> bool:
        """Phát âm thanh một lần từ đầu (dùng cho hiệu ứng thông báo)."""
        if not self._ensure_opened():
            return False

        if self._mci(f"play {self._alias} from 0") != 0:
            self.close()
            return False

        self._playing = True
        return True

    def set_volume(self, volume_percent: int) -> None:
        """Cập nhật âm lượng (0 - 100%) ngay cả khi đang phát."""
        self.volume = max(0, min(100, volume_percent)) * 10
        if self._opened:
            self._mci(f"setaudio {self._alias} volume to {self.volume}")

    def stop(self) -> None:
        """Tạm dừng phát nhưng vẫn giữ file mở sẵn trong bộ nhớ."""
        if self._playing:
            self._mci(f"stop {self._alias}")
            self._playing = False

    def close(self) -> None:
        """Dừng phát và giải phóng hoàn toàn tài nguyên MCI."""
        if self._opened:
            self._mci(f"stop {self._alias}")
            self._mci(f"close {self._alias}")
            self._opened = False
            self._playing = False

    @property
    def is_playing(self) -> bool:
        return self._playing

    def __enter__(self) -> WindowsMCIPlayer:  # noqa: PYI034 - explicit concrete return type for __enter__
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()
