"""Tutorial policy and safe-target bridge tests."""

from __future__ import annotations

import sys
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.control.tutorial_runtime import (  # noqa: E402
    TUTORIAL_POLICIES,
    TutorialSessionReader,
    write_tutorial_result,
    write_tutorial_session,
)


def test_lesson_policies_only_enable_previously_taught_actions() -> None:
    assert not TUTORIAL_POLICIES["movement"].allow_wide
    assert not TUTORIAL_POLICIES["movement"].allow_smile
    assert TUTORIAL_POLICIES["speed"].allow_smile
    assert not TUTORIAL_POLICIES["speed"].allow_wide
    assert TUTORIAL_POLICIES["click"].allow_smile
    assert TUTORIAL_POLICIES["click"].allow_wide
    assert TUTORIAL_POLICIES["click"].allow_system_click
    assert TUTORIAL_POLICIES["drag"].allow_wide
    assert TUTORIAL_POLICIES["drag"].allow_smile
    assert TUTORIAL_POLICIES["drag"].allow_system_click
    assert TUTORIAL_POLICIES["right"].allow_whistle
    assert TUTORIAL_POLICIES["right"].allow_system_click
    assert TUTORIAL_POLICIES["game"].allow_wide
    assert TUTORIAL_POLICIES["game"].allow_smile
    assert TUTORIAL_POLICIES["game"].allow_whistle
    assert TUTORIAL_POLICIES["game"].allow_system_click
    assert all(
        not policy.allow_whistle
        for name, policy in TUTORIAL_POLICIES.items()
        if name not in {"right", "game"}
    )


def test_tutorial_click_is_only_safe_inside_the_live_target() -> None:
    path = ROOT / "tests" / ".tutorial-session-test.json"
    try:
        assert write_tutorial_session(
            path,
            lesson="click",
            target_rect=(100, 200, 300, 400),
            control_rects=[(500, 20, 700, 80)],
        )
        reader = TutorialSessionReader(path)
        assert reader.point_is_target((250, 350))
        assert not reader.point_is_target((600, 50))
        assert reader.point_is_control((600, 50))
        assert reader.point_is_safe((100, 200))
        assert reader.point_is_safe((250, 350))
        assert reader.point_is_safe((600, 50))
        assert not reader.point_is_safe((99, 350))
        assert not reader.point_is_safe(None)
        reader.last_ui_update_at -= 1.0
        assert not reader.point_is_safe((250, 350))
        assert not reader.point_is_safe((600, 50))
    finally:
        path.unlink(missing_ok=True)


def test_tutorial_result_can_report_real_drag_state() -> None:
    path = ROOT / "tests" / ".tutorial-result-test.json"
    try:
        assert write_tutorial_result(
            path,
            event="mode",
            mode="precision",
            dragging=True,
        )
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["event"] == "mode"
        assert payload["mode"] == "precision"
        assert payload["dragging"] is True
    finally:
        path.unlink(missing_ok=True)


def test_tutorial_session_can_switch_game_click_mode_live() -> None:
    path = ROOT / "tests" / ".tutorial-game-mode-test.json"
    try:
        assert write_tutorial_session(
            path,
            lesson="game",
            game_click_mode=True,
        )
        reader = TutorialSessionReader(path)
        assert reader.lesson == "game"
        assert reader.game_click_mode is True
        assert write_tutorial_session(
            path,
            lesson="game",
            game_click_mode=False,
        )
        reader.update(force=True)
        assert reader.game_click_mode is False
    finally:
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
