"""Small cross-process runtime settings shared by the home screen and control."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time


CONTROL_MUTEX_NAME = "Local\\Gou2HeadDemoSingleInstance"


def is_camera_control_running() -> bool:
    """Return whether the shared camera/controller mutex currently exists."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenMutexW.argtypes = [
            ctypes.c_uint32,
            ctypes.c_bool,
            ctypes.c_wchar_p,
        ]
        kernel32.OpenMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool
        handle = kernel32.OpenMutexW(0x00100000, False, CONTROL_MUTEX_NAME)
        if not handle:
            return False
        kernel32.CloseHandle(handle)
        return True
    except (AttributeError, OSError):
        return False


def runtime_mode_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir())
    return base / "HandsFreeControl" / "click-mode.txt"


def write_game_click_mode(enabled: bool, path: Path | None = None) -> bool:
    target = Path(path or runtime_mode_path())
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".tmp")
        temporary.write_text("game" if enabled else "standard", encoding="ascii")
        temporary.replace(target)
        return True
    except OSError:
        return False


def read_game_click_mode(default: bool = False, path: Path | None = None) -> bool:
    try:
        value = Path(path or runtime_mode_path()).read_text(encoding="ascii").strip()
    except OSError:
        return bool(default)
    if value == "game":
        return True
    if value == "standard":
        return False
    return bool(default)


class RuntimeModeReader:
    """Rate-limit filesystem polling while still reacting promptly to the UI."""

    def __init__(
        self,
        *,
        interval_seconds: float = 0.15,
        path: Path | None = None,
    ) -> None:
        self.interval_seconds = max(0.05, float(interval_seconds))
        self.path = Path(path) if path is not None else runtime_mode_path()
        self._next_poll_at = 0.0
        self._game_click = read_game_click_mode(False, self.path)

    @property
    def game_click(self) -> bool:
        return self._game_click

    def update(self, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else float(now)
        if current >= self._next_poll_at:
            self._game_click = read_game_click_mode(self._game_click, self.path)
            self._next_poll_at = current + self.interval_seconds
        return self._game_click
