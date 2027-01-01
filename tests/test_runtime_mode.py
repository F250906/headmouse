"""Cross-process click-mode persistence tests."""

from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.control.runtime_mode import (  # noqa: E402
    RuntimeModeReader,
    read_game_click_mode,
    write_game_click_mode,
)


def test_runtime_click_mode_round_trip_and_live_reader() -> None:
    path = ROOT / "tests" / ".runtime-mode-test.txt"
    try:
        path.unlink(missing_ok=True)
        assert read_game_click_mode(False, path) is False
        assert write_game_click_mode(True, path)
        assert read_game_click_mode(False, path) is True

        reader = RuntimeModeReader(interval_seconds=0.05, path=path)
        assert reader.game_click is True
        assert write_game_click_mode(False, path)
        assert reader.update(1.0) is False
    finally:
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    test_runtime_click_mode_round_trip_and_live_reader()
    print("ok test_runtime_click_mode_round_trip_and_live_reader")
