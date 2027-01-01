"""Replay expression sequences through the real controller without camera or OS input."""

from __future__ import annotations

import io
import sys
from collections import defaultdict
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.control.tutorial_runtime import TUTORIAL_POLICIES
from app.control.windows_mouse import (
    MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTDOWN,
    MOUSEEVENTF_RIGHTUP, WindowsMouse,
)
from app.vision.head import HeadPose
from tools import head_demo as demo


DOWN = (MOUSEEVENTF_LEFTDOWN,)
UP = (MOUSEEVENTF_LEFTUP,)
CLICK = DOWN + UP
RIGHT = (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)


class RecordingMouse(WindowsMouse):
    """Keep the production button state and double-click timer, replace Win32."""

    def __init__(self):
        self._left_held = False
        self._second_click_due = None
        self.events = []
        self.point = (640, 360)

    def position(self):
        return self.point

    def move_to(self, x, y):
        self.point = (int(x), int(y))
        return True

    def _send_buttons(self, *flags):
        self.events.append(flags)
        return True


def face(expression):
    if expression == "lost":
        return SimpleNamespace(
            face_landmarks=[], face_blendshapes=[], facial_transformation_matrixes=[]
        )
    wide = expression == "wide"
    whistle = expression == "whistle"
    smile = expression == "smile"
    width = 0.16 if whistle else 0.24
    gap = 0.10 if wide else 0.02 if whistle else 0.005
    points = [SimpleNamespace(x=0.5, y=0.5, z=0.0) for _ in range(478)]
    points[234].x, points[454].x = 0.20, 0.80
    points[61].x, points[291].x = 0.5 - width / 2, 0.5 + width / 2
    points[13].y, points[14].y = 0.5 - gap / 2, 0.5 + gap / 2
    scores = dict(
        jawOpen=0.85 if wide else 0.35 if whistle else 0.01,
        mouthPucker=0.98 if whistle else 0.0,
        mouthFunnel=0.25 if whistle else 0.0,
        mouthSmileLeft=0.9 if smile else 0.0,
        mouthSmileRight=0.9 if smile else 0.0,
    )
    return SimpleNamespace(
        face_landmarks=[points],
        face_blendshapes=[[SimpleNamespace(category_name=k, score=v) for k, v in scores.items()]],
        facial_transformation_matrixes=[],
    )


def replay(*segments, lesson=None, on_target=True, game=False, hit_zone=None, startup_loss=0):
    # Each sample is 50 ms. Include real startup calibration and arming.
    frames = ["lost"] * startup_loss + ["neutral"] * 60
    for expression, count in segments:
        frames.extend([expression] * count)
    index = -1
    image = np.zeros((128, 192, 3), dtype=np.uint8)
    mouse = RecordingMouse()
    history = []
    results = []
    mover, overlay, skin, chrome = Mock(), Mock(), Mock(), Mock()
    mover.position.side_effect = mover.freeze.side_effect = mouse.position
    mover.diagnostics.side_effect = lambda: defaultdict(int)
    overlay.drain_diagnostic_transitions.return_value = []
    chrome.close_requested = False
    skin.output_size.return_value = (192, 128)
    skin.compose.return_value = image
    reader = Mock(lesson=lesson, stop_requested=False, game_click_mode=game)
    reader.policy = TUTORIAL_POLICIES.get(lesson)
    reader.point_is_target.return_value = on_target
    reader.point_is_control.return_value = False
    mode = Mock(game_click=game)
    mode.update.return_value = game
    tracker = Mock()
    tracker.update.side_effect = lambda points: HeadPose(0, 0, 0, 0.6, bool(points))
    camera, detector = Mock(), Mock()
    camera.read.return_value = (True, image)

    def now():
        return 10.0 + index * 0.05

    def packet(previous):
        nonlocal index
        index += 1
        if frames[index] == "gap":
            return None
        return index * 50, face(frames[index]), image, now(), 5.0

    def record(state, **values):
        history.append(dict(state=state, held=mouse.left_held, **values))

    overlay.show.side_effect = record
    detector.take_latest.side_effect = packet
    argv = ["head_demo", "--video", "synthetic", "--control", "--camera-debug"]
    if lesson:
        argv.extend(["--tutorial", lesson, "--tutorial-session", "mock", "--tutorial-result", "mock"])
    window = SimpleNamespace(**vars(demo.cv2))
    window.getWindowProperty = Mock(return_value=1)
    window.waitKey = lambda _: ord("q") if index == len(frames) - 1 else -1
    for name in ("namedWindow", "resizeWindow", "setMouseCallback", "moveWindow", "imshow", "destroyAllWindows"):
        setattr(window, name, Mock())
    with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()), patch.multiple(
        demo, cv2=window, time=Mock(monotonic=now, perf_counter=now),
        sys=SimpleNamespace(platform="test", stderr=sys.stderr),
        acquire_single_instance=lambda: True, set_above_normal_process_priority=lambda: 0,
        screen_size=lambda: (1280, 720), open_video=lambda _: camera,
        AsyncFaceLandmarker=lambda: detector, HeadTracker=lambda **kw: tracker,
        WindowsMouse=lambda: mouse, SmoothMouseMover=lambda _: mover,
        PrecisionMagnifier=Mock(), NativeStatusOverlay=lambda *_: overlay,
        CameraSkin=lambda _: skin, PreviewChromeInteraction=lambda _: chrome,
        RuntimeModeReader=lambda: mode, TutorialSessionReader=lambda _: reader,
        write_tutorial_result=lambda path, **event: results.append(event),
        set_unicode_window_title=lambda: False, make_preview_tool_window=Mock(),
        preview_window_hit_zone=lambda _: hit_zone, preview_window_rect=lambda: (0, 0, 100, 100),
        move_preview_from_pointer=Mock(), _PREVIEW_SKIN=None, _PREVIEW_IMAGE_SIZE=(192, 128),
    ):
        assert demo.main() == 0
    assert not mouse.left_held
    mover.close.assert_called_once()
    detector.close.assert_called_once()
    return mouse.events, history, results


def test_no_face_at_startup_then_calibrate_and_click():
    events, hud, _ = replay(("wide", 18), ("neutral", 10), startup_loss=12)
    assert events == [CLICK]
    assert all(frame["state"] == "CALIBRATING - LOOK FORWARD" for frame in hud[:12])


def test_drag_survives_speed_switch_reanchor_and_brief_face_loss():
    events, hud, results = replay(
        ("wide", 57), ("neutral", 12), ("smile", 22), ("neutral", 22),
        ("lost", 2), ("neutral", 18), ("wide", 18), ("neutral", 12), lesson="drag",
    )
    assert events == [DOWN, UP], events
    assert [r["event"] for r in results] == ["ready", "drag_start", "mode", "drag_stop"], results
    assert results[2]["dragging"] and results[2]["mode"] == "keyboard"
    waiting = [i for i, item in enumerate(hud) if item["state"].startswith("RETURN FORWARD")]
    assert waiting and all(hud[i]["held"] and not hud[i]["dragging"] for i in waiting)
    assert any(item["dragging"] for item in hud[waiting[-1] + 1:])


def test_smile_cycles_through_all_speeds_with_matching_ring_labels():
    events, hud, results = replay(
        *([("smile", 22), ("neutral", 22)] * 3), lesson="speed"
    )
    assert events == []
    assert [r["mode"] for r in results if r["event"] == "mode"] == [
        "keyboard", "precision", "desktop",
    ]
    # The first frame of each new smile reflects the speed already selected.
    for start, current, target, rings in (
        (60, "快速", "中速", 0), (104, "中速", "慢速", 1), (148, "慢速", "快速", 2)
    ):
        moving = [f for f in hud[start:start + 22] if f["mode_progress"]]
        assert moving[0]["mode_action_label"] == f"松嘴保持{current}"
        assert moving[0]["mode_label"] == target
        assert moving[0]["mode_completed_rings"] == rings
        assert moving[-1]["mode_action_label"] == f"松嘴切换到{target}"


def test_sustained_face_loss_and_sensor_gap_release_drag_once():
    for signal in ("lost", "gap"):
        events, hud, results = replay(("wide", 56), ("neutral", 8), (signal, 12), ("neutral", 15), lesson="drag")
        assert events == [DOWN, UP]
        assert [r["event"] for r in results] == ["ready", "drag_start", "drag_cancelled"]
        assert not hud[-1]["dragging"]


def test_whistle_then_wide_click_has_no_cross_trigger():
    events, hud, _ = replay(("whistle", 18), ("neutral", 10), ("wide", 18), ("neutral", 10))
    assert events == [RIGHT, CLICK], events
    assert any(frame["whistle_progress"] == 1 for frame in hud)
    assert not any(frame["click_progress"] for frame in hud[:88])


def test_unready_whistle_can_yield_to_wide_open_but_ready_whistle_cannot():
    # Same transition, different outcome depending on whether right-click is ready.
    events, hud, _ = replay(("whistle", 4), ("wide", 18), ("neutral", 10))
    assert events == [CLICK]
    assert any(frame["click_progress"] == 1 for frame in hud)
    events, hud, _ = replay(("whistle", 18), ("wide", 4), ("neutral", 10))
    assert events == [RIGHT]
    assert not any(frame["click_progress"] for frame in hud)


def test_double_then_single_starts_with_empty_outer_rings():
    events, hud, results = replay(
        ("wide", 36), ("neutral", 15), ("wide", 18), ("neutral", 10), lesson="click",
    )
    assert events == [CLICK, CLICK, CLICK]
    assert [r["event"] for r in results] == ["ready", "double_click", "click"], results
    assert any(frame["double_progress"] == 1 for frame in hud[:111])
    assert not any(frame["double_progress"] or frame["drag_progress"] for frame in hud[111:124])
    assert hud[-1]["click_progress"] == hud[-1]["double_progress"] == 0


def test_game_long_open_only_clicks_once_and_whistle_still_works():
    events, hud, _ = replay(("wide", 60), ("neutral", 10), ("whistle", 18), ("neutral", 10), game=True)
    assert events == [CLICK, RIGHT]
    assert not any(frame["click_progress"] or frame["dragging"] for frame in hud)


def test_lesson_rejects_wrong_gesture_and_missed_target():
    for lesson, on_target in (("speed", True), ("click", False)):
        events, _, _ = replay(("wide", 18), ("neutral", 10), lesson=lesson, on_target=on_target)
        assert events == []


def test_camera_caption_drag_never_presses_system_button():
    events, hud, _ = replay(
        ("wide", 57), ("neutral", 12), ("wide", 18), ("neutral", 12), hit_zone="caption",
    )
    assert not events
    assert any(frame["dragging"] for frame in hud)
    assert not hud[-1]["dragging"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
