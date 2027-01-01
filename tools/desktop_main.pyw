"""Normal-desktop launcher for the graphical hands-free home screen."""

from __future__ import annotations

import ctypes
import os
import sys
import traceback
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "logs"
LOG_FILE = LOG_DIR / "desktop-ui.log"


def _show_error(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, message, "头控鼠标", 0x00000010)


def run() -> int:
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        from app.ui.main_window import run_main_window

        return int(run_main_window())
    except BaseException:
        with LOG_FILE.open("w", encoding="utf-8") as log:
            traceback.print_exc(file=log)
        _show_error(f"主界面启动失败。\n\n详细日志：\n{LOG_FILE}")
        return 1


if __name__ == "__main__":
    raise SystemExit(run())

