"""GUI entry point for launching the camera demo outside terminal sandboxes."""

from __future__ import annotations

import ctypes
import os
import sys
import traceback
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "logs"
LOG_FILE = LOG_DIR / "desktop-head-demo.log"
PREVIOUS_LOG_FILE = LOG_DIR / "desktop-head-demo.previous.log"


def show_error(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(
        None,
        message,
        "头控鼠标",
        0x00000010,  # MB_ICONERROR
    )


def run() -> int:
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # Preserve the immediately preceding run. This is especially useful when
    # comparing gesture behavior with a later Windows-input failure; opening a
    # second session must not erase the first session's evidence.
    if LOG_FILE.exists():
        try:
            PREVIOUS_LOG_FILE.unlink(missing_ok=True)
            LOG_FILE.replace(PREVIOUS_LOG_FILE)
        except OSError:
            pass

    with LOG_FILE.open("w", encoding="utf-8", buffering=1) as log:
        old_stdout, old_stderr = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = log
        try:
            from tools.head_demo import main

            code = int(main())
            if code != 0:
                show_error(
                    f"头控演示启动失败（退出码 {code}）。\n\n"
                    f"详细日志：\n{LOG_FILE}"
                )
            return code
        except BaseException:
            traceback.print_exc(file=log)
            show_error(f"头控演示发生异常。\n\n详细日志：\n{LOG_FILE}")
            return 1
        finally:
            sys.stdout, sys.stderr = old_stdout, old_stderr


if __name__ == "__main__":
    raise SystemExit(run())
