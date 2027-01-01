"""Tests for the global medium-speed pointer mapping."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.control.cursor import PrecisionCursorConfig, PrecisionCursorController  # noqa: E402
from app.control.medium_speed_cursor import (  # noqa: E402
    MediumSpeedCursorConfig,
    MediumSpeedCursor,
)


def test_medium_speed_mapping_preserves_position_when_entering() -> None:
    controller = MediumSpeedCursor()
    controller.enter(0.2, -0.1, 600.0, 400.0)
    assert controller.update(0.2, -0.1) == (600.0, 400.0)


def test_medium_speed_mapping_uses_its_own_gain() -> None:
    controller = MediumSpeedCursor()
    controller.enter(0.0, 0.0, 600.0, 400.0)
    x, y = controller.update(0.032, 0.024)
    # Fixed gains keep medium speed independent of any window geometry.
    assert 667.0 <= x <= 677.0
    assert 440.0 <= y <= 450.0


def test_medium_speed_gain_does_not_change_with_screen_aspect_ratio() -> None:
    first = MediumSpeedCursor(
        MediumSpeedCursorConfig(median_window=1, stick_radius_px=0.0)
    )
    second = MediumSpeedCursor(
        MediumSpeedCursorConfig(median_window=1, stick_radius_px=0.0)
    )
    first.enter(0.0, 0.0, 600.0, 400.0)
    second.enter(0.0, 0.0, 600.0, 400.0)
    assert first.update(0.03, 0.03, screen_bounds=(0, 0, 1100, 600)) == second.update(
        0.03, 0.03, screen_bounds=(0, 0, 1900, 500)
    )


def test_medium_speed_mapping_has_a_small_stationary_radius() -> None:
    controller = MediumSpeedCursor()
    controller.enter(0.0, 0.0, 600.0, 400.0)
    assert controller.update(0.0005, 0.0005) == (600.0, 400.0)


def test_medium_speed_can_reach_the_screen_edge() -> None:
    controller = MediumSpeedCursor(
        MediumSpeedCursorConfig(median_window=1, stick_radius_px=0.0)
    )
    controller.enter(0.0, 0.0, 500.0, 400.0)
    x, y = controller.update(
        1.0,
        1.0,
        screen_bounds=(0, 0, 1919, 1079),
    )
    assert (x, y) == (1919.0, 1079.0)


def test_global_cursor_resumes_from_medium_speed_without_immediate_jump() -> None:
    cursor = PrecisionCursorController(
        PrecisionCursorConfig(resume_seconds=0.35),
        screen_w=1920,
        screen_h=1080,
    )
    cursor.calibrate(0.0, 0.0, x=960.0, y=540.0, now=0.0)
    cursor.resume_from_external_mode(0.08, 0.04, 700.0, 800.0, now=1.0)
    assert cursor.update(0.08, 0.04, now=1.0) == (700.0, 800.0)
    # It must remain there after the old interpolation window, not drift back
    # toward the full-screen mapping that existed before medium-speed control.
    assert cursor.update(0.08, 0.04, now=2.0) == (700.0, 800.0)


if __name__ == "__main__":
    for name, function in sorted(globals().items()):
        if name.startswith("test_") and callable(function):
            function()
            print("ok", name)
