"""无摄像头的单元测试：合成关键点，验证姿态估计与光标映射。"""

from __future__ import annotations

import sys
from dataclasses import dataclass
import math
import multiprocessing
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.control.cursor import (  # noqa: E402
    CursorConfig,
    CursorController,
    PrecisionCursorConfig,
    PrecisionCursorController,
    StablePoseWindow,
    SoftCursorLeash,
    pose_near_reference,
    reanchor_notice_state,
    stable_pose_center,
)
from app.control.smooth_mouse import PositionInterpolator, SmoothMouseMover  # noqa: E402
from app.vision.camera import _LatestFrameReader  # noqa: E402
from app.control.native_status_overlay import (  # noqa: E402
    NativeStatusOverlay,
    _read_latest_snapshot,
    _visible_arc_extent,
    _write_latest_snapshot,
    active_progress,
    notice_label_for_state,
    overlay_width_for_text,
    overlay_position,
    ring_presentation,
)
from app.control.windows_mouse import WindowsMouse, absolute_mouse_coordinate  # noqa: E402
from app.vision.head import (  # noqa: E402
    HeadTracker,
    HeadPose,
    HeadPoseContinuityGate,
    MatrixHeadTracker,
    UPPER_FACE_RIGID_LANDMARKS,
    UpperFacePoseBridge,
    UpperFaceRigidTracker,
    face_resume_delay,
)


@dataclass
class P:
    x: float
    y: float


@dataclass
class P3:
    x: float
    y: float
    z: float = 0.0


def make_upper_face() -> list[P3]:
    pts = [P3(0.5, 0.5, 0.0) for _ in range(468)]
    coordinates = {
        10: (0.50, 0.25, -0.02),
        151: (0.50, 0.29, -0.03),
        67: (0.39, 0.30, 0.00),
        103: (0.34, 0.34, 0.01),
        109: (0.44, 0.28, -0.02),
        297: (0.61, 0.30, 0.00),
        332: (0.66, 0.34, 0.01),
        338: (0.56, 0.28, -0.02),
        127: (0.28, 0.43, 0.02),
        356: (0.72, 0.43, 0.02),
        70: (0.37, 0.36, -0.01),
        105: (0.44, 0.35, -0.03),
        334: (0.56, 0.35, -0.03),
        300: (0.63, 0.36, -0.01),
        33: (0.36, 0.43, -0.01),
        133: (0.46, 0.43, -0.05),
        362: (0.54, 0.43, -0.05),
        263: (0.64, 0.43, -0.01),
        168: (0.50, 0.43, -0.08),
        6: (0.50, 0.51, -0.11),
        197: (0.50, 0.47, -0.10),
    }
    for index, coordinate in coordinates.items():
        pts[index] = P3(*coordinate)
    return pts


def test_face_resume_delay_ignores_brief_detection_drop() -> None:
    assert face_resume_delay(1.0 / 30.0) == 0.0
    assert face_resume_delay(0.14) == 0.0
    assert face_resume_delay(0.15) == 0.25


def test_pose_continuity_gate_rejects_tracking_jump_then_accepts_stable_turn() -> None:
    gate = HeadPoseContinuityGate(reacquire_seconds=0.18)
    base = HeadPose(0.02, -0.03, 0.0, 0.30, True)
    assert gate.update(base, 1.00).valid

    bad = HeadPose(-0.35, 0.42, 0.0, 0.30, True)
    assert not gate.update(bad, 1.02).valid
    recovered = gate.update(HeadPose(0.03, -0.02, 0.0, 0.30, True), 1.04)
    assert recovered.valid
    assert recovered.yaw == 0.03

    turned = HeadPose(0.30, -0.02, 0.0, 0.30, True)
    assert not gate.update(turned, 2.00).valid
    assert not gate.update(HeadPose(0.31, -0.01, 0.0, 0.30, True), 2.10).valid
    assert gate.update(HeadPose(0.30, -0.01, 0.0, 0.30, True), 2.20).valid


def test_completed_gesture_states_have_explicit_chinese_feedback() -> None:
    assert notice_label_for_state("CLICK") == "已单击"
    assert notice_label_for_state("DOUBLE CLICK") == "已双击"
    assert notice_label_for_state("RIGHT CLICK") == "已右键"
    assert notice_label_for_state("FAST MODE") == "已切换到快速"
    assert notice_label_for_state("MEDIUM MODE") == "已切换到中速"
    assert notice_label_for_state("SLOW MODE") == "已切换到慢速"
    assert notice_label_for_state("GAME MODE") == "游戏快速点击"
    assert notice_label_for_state("STANDARD MODE") == "日常操作"
    assert notice_label_for_state("GAME CLICK") == "已快速点击"


def make_face(nose_x: float = 0.5, nose_y: float = 0.5) -> list[P]:
    """构造 468 个点，只填充用到的关键点。"""
    pts = [P(0.5, 0.5) for _ in range(468)]
    pts[1] = P(nose_x, nose_y)          # 鼻尖
    pts[33] = P(0.42, 0.42)             # 左眼
    pts[263] = P(0.58, 0.42)            # 右眼
    pts[234] = P(0.30, 0.50)            # 左脸缘
    pts[454] = P(0.70, 0.50)            # 右脸缘
    pts[10] = P(0.50, 0.28)             # 额头
    pts[152] = P(0.50, 0.78)            # 下巴
    return pts


def test_head_center() -> None:
    tr = HeadTracker(smoothing=1.0)
    pose = tr.update(make_face(0.5, 0.5))
    assert pose.valid
    assert abs(pose.yaw) < 1e-6
    # 鼻尖在中点时 pitch 约等于 (0.5 - 0.53)/0.5
    assert -0.1 < pose.pitch < 0.1


def test_head_right() -> None:
    tr = HeadTracker(smoothing=1.0)
    pose = tr.update(make_face(0.54, 0.5))
    assert pose.yaw > 0.05, pose.yaw


def test_head_up_down() -> None:
    tr = HeadTracker(smoothing=1.0)
    up = tr.update(make_face(0.5, 0.46))
    down = tr.update(make_face(0.5, 0.56))
    assert down.pitch > up.pitch


def test_invalid_when_too_far() -> None:
    tr = HeadTracker()
    pts = make_face()
    for i in (234, 454):
        pts[i] = P(0.49, 0.5) if i == 234 else P(0.51, 0.5)
    pose = tr.update(pts)
    assert not pose.valid


def test_upper_face_pose_ignores_lower_face_expression() -> None:
    tracker = UpperFaceRigidTracker()
    neutral = make_upper_face()
    assert tracker.calibrate(neutral)
    tracker.update(neutral, now=1.0)

    expression = [P3(point.x, point.y, point.z) for point in neutral]
    # Simulate an extreme mouth/chin deformation. None of these landmarks is
    # allowed into the upper-face rigid fit.
    expression[13] = P3(0.50, 0.54, -0.08)
    expression[14] = P3(0.50, 0.70, -0.02)
    expression[61] = P3(0.38, 0.62, -0.01)
    expression[291] = P3(0.62, 0.62, -0.01)
    expression[152] = P3(0.50, 0.88, 0.03)
    pose = tracker.update(expression, now=1.04)

    assert pose.valid
    assert abs(pose.yaw) < 1e-8
    assert abs(pose.pitch) < 1e-8
    assert abs(pose.roll) < 1e-8


def test_upper_face_pose_responds_to_rigid_turn() -> None:
    tracker = UpperFaceRigidTracker()
    neutral = make_upper_face()
    assert tracker.calibrate(neutral)
    tracker.update(neutral, now=1.0)

    angle = 0.16
    cosine, sine = math.cos(angle), math.sin(angle)
    turned = [P3(point.x, point.y, point.z) for point in neutral]
    for index in UPPER_FACE_RIGID_LANDMARKS:
        point = neutral[index]
        x = point.x - 0.5
        z = point.z
        turned[index] = P3(
            0.5 + cosine * x + sine * z,
            point.y,
            -sine * x + cosine * z,
        )
    pose = tracker.update(turned, now=1.04)

    assert pose.valid
    # The One-Euro filter deliberately damps the first changed frame, but a
    # real rigid turn must still be clearly distinguishable from expression.
    assert abs(pose.yaw) > 0.05
    assert abs(pose.pitch) < 0.03


def test_upper_face_pose_bridge_uses_expression_relative_motion() -> None:
    bridge = UpperFacePoseBridge(enter_seconds=0.05, exit_seconds=0.10)
    neutral = HeadPose(0.10, -0.04, 0.0, 0.3, True)
    upper_neutral = HeadPose(0.02, 0.01, 0.0, 0.3, True)
    start = bridge.update(
        neutral,
        upper_neutral,
        expression_active=True,
        now=1.0,
    )
    assert abs(start.yaw - neutral.yaw) < 1e-9
    assert abs(start.pitch - neutral.pitch) < 1e-9

    # Whole-face pitch drifts strongly with expression, while the upper face
    # changes only slightly. Once handed over, the output follows the latter.
    matrix_drift = HeadPose(0.10, 0.08, 0.0, 0.3, True)
    upper_small_move = HeadPose(0.03, 0.03, 0.0, 0.3, True)
    protected = bridge.update(
        matrix_drift,
        upper_small_move,
        expression_active=True,
        now=1.06,
    )
    assert abs(protected.yaw - 0.09) < 1e-6
    assert abs(protected.pitch - -0.02) < 1e-6


def test_upper_face_pose_bridge_returns_without_release_jump() -> None:
    bridge = UpperFacePoseBridge(enter_seconds=0.0, exit_seconds=0.10)
    base = HeadPose(0.0, 0.0, 0.0, 0.3, True)
    upper = HeadPose(0.0, 0.0, 0.0, 0.3, True)
    bridge.update(base, upper, expression_active=True, now=2.0)
    held = bridge.update(
        HeadPose(0.0, 0.10, 0.0, 0.3, True),
        HeadPose(0.0, 0.02, 0.0, 0.3, True),
        expression_active=True,
        now=2.04,
    )
    released = bridge.update(
        HeadPose(0.0, 0.10, 0.0, 0.3, True),
        upper,
        expression_active=False,
        now=2.08,
    )
    assert abs(released.pitch - held.pitch) < 1e-9
    settled = bridge.update(
        HeadPose(0.0, 0.10, 0.0, 0.3, True),
        upper,
        expression_active=False,
        now=2.20,
    )
    assert abs(settled.pitch - 0.10) < 1e-9


def test_cursor_maps_center() -> None:
    c = CursorController(
        CursorConfig(gain=4.0, output_smoothing=1.0, fast_smoothing=1.0),
        screen_w=1000,
        screen_h=1000,
    )
    c.calibrate(0.0, 0.0)
    x, y = c.update(0.0, 0.0)
    assert (x, y) == (500.0, 500.0)


def test_cursor_moves_right_and_clamps() -> None:
    c = CursorController(
        CursorConfig(
            gain=4.0,
            max_offset=0.08,
            output_smoothing=1.0,
            fast_smoothing=1.0,
            stick_radius_px=0.0,
        ),
        screen_w=1000,
        screen_h=1000,
    )
    c.calibrate(0.0, 0.0)
    x, _ = c.update(0.05, 0.0)
    assert x == 700.0  # 500 + 0.05*4*1000
    x2, _ = c.update(0.02, 0.0)
    assert 500 < x2 < 999


def test_default_mapping_reaches_both_screen_edges() -> None:
    config = CursorConfig(
        output_smoothing=1.0,
        fast_smoothing=1.0,
        stick_radius_px=0.0,
    )
    c = CursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0)
    left, _ = c.update(-config.max_offset, 0.0)
    c.calibrate(0.0, 0.0)
    right, _ = c.update(config.max_offset, 0.0)
    assert left == 0.0
    assert right == 999


def test_small_output_jitter_is_absorbed() -> None:
    c = CursorController(
        CursorConfig(deadzone=0.0, stick_radius_px=10.0),
        screen_w=1000,
        screen_h=1000,
    )
    c.calibrate(0.0, 0.0)
    assert c.update(0.0005, 0.0) == (500.0, 500.0)


def test_pitch_does_not_change_when_mouth_moves_chin() -> None:
    tr = HeadTracker(smoothing=1.0)
    points = make_face(0.5, 0.5)
    before = tr.update(points)
    points[152] = P(0.5, 0.95)
    after = tr.update(points)
    assert abs(after.pitch - before.pitch) < 1e-9


def test_precision_cursor_reaches_edges_from_any_origin() -> None:
    config = PrecisionCursorConfig(stick_radius_px=0.0, median_window=1)
    c = PrecisionCursorController(config, screen_w=1000, screen_h=800)
    c.calibrate(0.0, 0.0, x=350, y=300)
    left, top = c.update(-config.max_yaw, -config.max_pitch)
    assert (left, top) == (0.0, 0.0)
    right, bottom = c.update(config.max_yaw, config.max_pitch)
    assert (right, bottom) == (999, 799)


def test_precision_cursor_has_no_horizontal_edge_jump() -> None:
    config = PrecisionCursorConfig(stick_radius_px=0.0, median_window=1)
    c = PrecisionCursorController(config, screen_w=1000, screen_h=800)
    c.calibrate(0.0, 0.0, x=500, y=400)
    first, _ = c.update(-config.max_yaw * 0.90, 0.0)
    second, _ = c.update(-config.max_yaw * 0.91, 0.0)
    assert 0.0 < second < first


def test_horizontal_mapping_decelerates_near_edge() -> None:
    config = PrecisionCursorConfig(stick_radius_px=0.0, median_window=1)
    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    x1 = c.update(config.max_yaw * 0.75, 0.0)[0]
    x2 = c.update(config.max_yaw * 0.85, 0.0)[0]
    x3 = c.update(config.max_yaw * 0.95, 0.0)[0]
    assert x3 - x2 < x2 - x1


def test_horizontal_edge_responds_immediately_when_turning_back() -> None:
    config = PrecisionCursorConfig(
        stick_radius_px=0.0,
        median_window=1,
        edge_slope=0.18,
    )
    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    assert c.update(-config.max_yaw, 0.0)[0] == 0.0
    moved, _ = c.update(-config.max_yaw * 0.99, 0.0)
    assert moved >= 0.5


def test_default_stabilizer_reaches_and_escapes_screen_edge() -> None:
    config = PrecisionCursorConfig(median_window=1)
    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    assert c.update(-config.max_yaw, 0.0)[0] == 0.0
    moved, _ = c.update(-config.max_yaw * 0.99, 0.0)
    assert moved > 0.0


def test_coarse_stick_radius_shrinks_smoothly_near_edges() -> None:
    config = PrecisionCursorConfig(
        stick_radius_px=4.0,
        edge_escape_stick_radius_px=0.25,
        edge_response_zone_ratio=0.10,
        median_window=1,
    )
    c = PrecisionCursorController(config, screen_w=1000, screen_h=800)
    center = c._edge_adjusted_stick_radius(4.0, 500.0, 400.0)
    near = c._edge_adjusted_stick_radius(4.0, 50.0, 400.0)
    edge = c._edge_adjusted_stick_radius(4.0, 0.0, 400.0)
    assert center == 4.0
    assert edge == 0.25
    assert edge < near < center


def test_precision_cursor_uses_shorter_downward_range() -> None:
    config = PrecisionCursorConfig(stick_radius_px=0.0, median_window=1)
    down = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    down.calibrate(0.0, 0.0, x=500, y=500)
    assert down.update(0.0, config.max_pitch_down)[1] == 999

    up = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    up.calibrate(0.0, 0.0, x=500, y=500)
    _, y = up.update(0.0, -config.max_pitch_down)
    assert y > 0.0  # the same angle must not yet reach the top


def test_vertical_mapping_decelerates_near_bottom() -> None:
    config = PrecisionCursorConfig(stick_radius_px=0.0, median_window=1)
    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    y1 = c.update(0.0, config.max_pitch_down * 0.75)[1]
    y2 = c.update(0.0, config.max_pitch_down * 0.85)[1]
    y3 = c.update(0.0, config.max_pitch_down * 0.95)[1]
    assert y3 - y2 < y2 - y1


def test_vertical_edge_responds_immediately_when_moving_back() -> None:
    config = PrecisionCursorConfig(
        stick_radius_px=0.0,
        median_window=1,
        edge_slope=0.18,
    )
    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    assert c.update(0.0, -config.max_pitch)[1] == 0.0
    _, moved = c.update(0.0, -config.max_pitch * 0.99)
    assert moved >= 0.5


def test_vertical_mapping_responds_gently_near_center() -> None:
    config = PrecisionCursorConfig(stick_radius_px=0.0, median_window=1)
    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    _, y = c.update(0.0, config.max_pitch_down * 0.10)
    assert 500 < y < 550


def test_precision_cursor_is_less_sensitive_near_center() -> None:
    config = PrecisionCursorConfig(stick_radius_px=0.0, median_window=1, curve=1.5)
    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    x, _ = c.update(config.max_yaw / 4, 0.0)
    assert 500 < x < 600  # linear mapping would reach about 625


def test_precision_cursor_has_no_coasting() -> None:
    config = PrecisionCursorConfig(stick_radius_px=0.0, median_window=1)
    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    first = c.update(0.04, 0.0)
    assert c.update(0.04, 0.0) == first
    assert c.update(0.04, 0.0) == first


def test_coarse_soft_stabilizer_moves_only_beyond_adaptive_radius() -> None:
    raw_config = PrecisionCursorConfig(stick_radius_px=0.0, median_window=1)
    raw = PrecisionCursorController(raw_config, screen_w=1000, screen_h=1000)
    raw.calibrate(0.0, 0.0, x=500, y=500)
    raw_x, _ = raw.update(0.04, 0.0)

    stable_config = PrecisionCursorConfig(
        stick_radius_px=8.0,
        moving_stick_radius_px=2.0,
        adaptive_radius_distance_px=60.0,
        median_window=1,
    )
    stable = PrecisionCursorController(stable_config, screen_w=1000, screen_h=1000)
    stable.calibrate(0.0, 0.0, x=500, y=500)
    stable_x, _ = stable.update(0.04, 0.0)
    assert 500.0 < stable_x < raw_x
    assert stable.update(0.04, 0.0)[0] == stable_x


def test_coarse_stabilizer_holds_small_stationary_jitter() -> None:
    config = PrecisionCursorConfig(
        stick_radius_px=8.0,
        moving_stick_radius_px=2.0,
        median_window=1,
    )
    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    assert c.update(0.005, 0.0) == (500.0, 500.0)


def test_matrix_head_tracker_extracts_rotation() -> None:
    import numpy as np

    yaw = 0.20
    pitch = -0.10
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    matrix = np.array([
        [cy, sy * sp, sy * cp, 0.0],
        [0.0, cp, -sp, 0.0],
        [-sy, cy * sp, cy * cp, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ])
    pose = MatrixHeadTracker().update(matrix, face_w=0.2, now=1.0)
    assert pose.valid
    assert abs(pose.yaw - yaw) < 1e-6
    assert abs(pose.pitch - pitch) < 1e-6


def test_stable_pose_center_uses_median_of_quiet_window() -> None:
    center = stable_pose_center(
        [0.10, 0.11, 0.09, 0.10, 0.105],
        [-0.02, -0.01, -0.02, -0.03, -0.02],
    )
    assert center == (0.10, -0.02)


def test_stable_pose_center_rejects_moving_window() -> None:
    assert stable_pose_center(
        [0.00, 0.02, 0.05],
        [0.00, 0.01, 0.02],
    ) is None


def test_stable_pose_window_waits_and_uses_multi_frame_median() -> None:
    window = StablePoseWindow(hold_seconds=0.20, max_spread=0.03, min_samples=4)
    assert window.update(0.10, -0.02, 1.00) is None
    assert window.update(0.11, -0.01, 1.08) is None
    assert window.update(0.09, -0.02, 1.16) is None
    center = window.update(0.10, -0.03, 1.21)
    assert center is not None
    assert abs(center[0] - 0.10) < 1e-9
    assert abs(center[1] + 0.02) < 1e-9


def test_stable_pose_window_restarts_after_unstable_release() -> None:
    window = StablePoseWindow(hold_seconds=0.20, max_spread=0.02, min_samples=3)
    assert window.update(0.00, 0.00, 1.00) is None
    assert window.update(0.08, 0.00, 1.10) is None
    assert window.update(0.00, 0.00, 1.21) is None
    assert window.update(0.001, 0.001, 1.31) is None
    center = window.update(0.002, 0.002, 1.42)
    assert center is not None
    assert abs(center[0] - 0.001) < 1e-9
    assert abs(center[1] - 0.001) < 1e-9


def test_soft_cursor_leash_limits_drift_without_a_hard_freeze() -> None:
    leash = SoftCursorLeash()
    leash.begin(500.0, 400.0, 0.0, 0.0)
    x, y = leash.apply(
        600.0,
        400.0,
        0.005,
        0.0,
        0.05,
        outer_radius_px=18.0,
        evidence=1.0,
    )
    assert 502.0 < x < 512.0
    assert y == 400.0
    assert leash.active and not leash.bypassed


def test_soft_cursor_leash_allows_small_aiming_motion() -> None:
    leash = SoftCursorLeash(free_radius_px=2.0)
    leash.begin(100.0, 100.0, 0.0, 0.0)
    assert leash.apply(
        101.5,
        99.0,
        0.0,
        0.0,
        0.05,
        outer_radius_px=12.0,
        evidence=0.8,
    ) == (101.5, 99.0)


def test_soft_cursor_leash_releases_for_sustained_real_head_motion() -> None:
    leash = SoftCursorLeash(
        escape_pose_distance=0.025,
        escape_hold_seconds=0.16,
    )
    leash.begin(300.0, 300.0, 0.0, 0.0)
    limited = leash.apply(
        500.0,
        300.0,
        0.03,
        0.0,
        1.00,
        outer_radius_px=18.0,
        evidence=0.4,
    )
    assert limited[0] < 320.0
    released = leash.apply(
        520.0,
        300.0,
        0.04,
        0.0,
        1.17,
        outer_radius_px=18.0,
        evidence=0.4,
    )
    assert released == (520.0, 300.0)
    assert leash.bypassed


def test_soft_cursor_leash_does_not_escape_on_strong_expression_evidence() -> None:
    leash = SoftCursorLeash(
        escape_pose_distance=0.02,
        escape_hold_seconds=0.10,
    )
    leash.begin(500.0, 400.0, 0.0, 0.0)
    first = leash.apply(
        700.0,
        400.0,
        0.06,
        0.0,
        1.00,
        outer_radius_px=12.0,
        evidence=0.80,
        escape_allowed=False,
    )
    later = leash.apply(
        700.0,
        400.0,
        0.06,
        0.0,
        1.30,
        outer_radius_px=12.0,
        evidence=0.80,
        escape_allowed=False,
    )
    assert not leash.bypassed
    assert first[0] < 512.0
    assert later[0] < 512.0


def test_mode_reanchor_requires_a_stable_pose_near_calibrated_forward() -> None:
    assert pose_near_reference(0.05, -0.11, 0.04, -0.10)
    assert not pose_near_reference(-0.50, -0.04, 0.04, -0.10)
    assert not pose_near_reference(0.04, 0.05, 0.04, -0.10)


def test_reanchor_notice_points_back_toward_calibrated_pose() -> None:
    assert reanchor_notice_state(0.20, 0.0, 0.0, 0.0).endswith("LEFT")
    assert reanchor_notice_state(-0.20, 0.0, 0.0, 0.0).endswith("RIGHT")
    assert reanchor_notice_state(0.0, 0.16, 0.0, 0.0).endswith("UP")
    assert reanchor_notice_state(0.0, -0.16, 0.0, 0.0).endswith("DOWN")
    assert reanchor_notice_state(0.01, 0.01, 0.0, 0.0).endswith("HOLD")


def test_status_overlay_expands_to_keep_full_label_visible() -> None:
    assert overlay_width_for_text(20) == 176
    assert overlay_width_for_text(120) == 234
    assert overlay_width_for_text(999) == 360


def test_native_status_overlay_uses_same_command_priority() -> None:
    progress, _, label = active_progress(1.0, 1.0, 0.4, 1.0, False)
    assert label == "松嘴双击"
    assert 0.0 < progress < 0.4
    progress, _, label = active_progress(0.0, 0.0, 0.0, 0.0, False)
    assert (progress, label) == (0.0, "就绪")


def test_native_status_overlay_uses_one_right_click_ring() -> None:
    progress, _, label = active_progress(
        0.0, 0.0, 0.0, 0.25, False
    )
    assert (progress, label) == (0.25, "松嘴取消")
    assert ring_presentation(0.25, 0.0, 0) == ("single", 0)


def test_native_status_overlay_ring_family_matches_winning_gesture() -> None:
    progress, _, label = active_progress(
        0.4, 0.0, 0.0, 0.8, False, 0.6, "中速"
    )
    assert (progress, label) == (0.4, "松嘴取消")
    assert ring_presentation(
        0.8,
        0.6,
        1,
        click=0.4,
    ) == ("wide", 0)

    progress, _, label = active_progress(
        0.0, 0.0, 0.0, 0.8, False, 0.6, "中速"
    )
    assert (progress, label) == (0.8, "松嘴取消")
    assert ring_presentation(
        0.8, 0.6, 1
    ) == ("single", 0)


def test_native_status_overlay_allows_mode_progress_while_dragging() -> None:
    progress, _, label = active_progress(
        0.0, 0.0, 0.0, 0.0, True, 0.4, "中速"
    )
    assert (progress, label) == (0.4, "中速")
    assert ring_presentation(
        0.0, 0.4, 1, dragging=True
    ) == ("mode", 1)

    progress, _, label = active_progress(
        0.0, 0.0, 0.3, 0.0, True
    )
    assert (progress, label) == (0.3, "松嘴取消")
    assert ring_presentation(
        0.0, 0.0, 0, drag=0.3, dragging=True
    ) == ("single", 0)


def test_native_status_overlay_hides_tiny_next_ring_boundary_progress() -> None:
    progress, _, label = active_progress(1.0, 0.0, 0.0, 0.0, False)
    assert (progress, label) == (1.0, "松嘴单击")
    progress, _, label = active_progress(1.0, 0.05, 0.0, 0.0, False)
    assert (progress, label) == (1.0, "松嘴单击")
    assert ring_presentation(0.0, 0.0, 0, 1.0, 0.05) == ("wide", 0)

    progress, _, label = active_progress(1.0, 0.5, 0.0, 0.0, False)
    assert label == "松嘴单击"
    assert 0.0 < progress < 0.5
    assert ring_presentation(0.0, 0.0, 0, 1.0, 0.5) == ("wide", 1)

    progress, _, label = active_progress(1.0, 1.0, 0.0, 0.0, False)
    assert (progress, label) == (1.0, "松嘴双击")
    assert ring_presentation(0.0, 0.0, 0, 1.0, 0.0) == ("wide", 0)
    assert ring_presentation(0.0, 0.0, 0, 1.0, 1.0) == ("wide", 1)

    progress, _, label = active_progress(1.0, 1.0, 0.05, 0.0, False)
    assert (progress, label) == (1.0, "松嘴双击")
    assert ring_presentation(0.0, 0.0, 0, 1.0, 1.0, 0.05) == ("wide", 1)

    progress, _, label = active_progress(1.0, 1.0, 1.0, 0.0, False)
    assert (progress, label) == (1.0, "松嘴长按")


def test_native_status_overlay_keeps_exact_full_circle_visible() -> None:
    assert _visible_arc_extent(0.0) == 0.0
    assert _visible_arc_extent(0.5) == -180.0
    assert _visible_arc_extent(1.0) == -359.9


def test_native_status_overlay_explains_intentional_freezes() -> None:
    assert notice_label_for_state("OPENING - HOLD FOR CLICK") == "动作锁定"
    assert notice_label_for_state("RETURN FORWARD - STABILIZING") == "请回正"
    assert notice_label_for_state("RETURN FORWARD - LEFT") == "向左回正"
    assert notice_label_for_state("RETURN FORWARD - UP") == "稍微抬头"
    assert notice_label_for_state("RETURN FORWARD - HOLD") == "请保持"
    assert notice_label_for_state("PAUSED - NO FACE") == "未识别人脸"
    assert notice_label_for_state("CAMERA WAIT") == "等待画面"
    assert notice_label_for_state("CONTROL") == ""


def test_native_status_overlay_colours_three_mode_targets() -> None:
    for label in ("DESKTOP", "PRECISION", "KEYBOARD", "快速", "中速", "慢速"):
        progress, color, actual = active_progress(
            0.0, 0.0, 0.0, 0.0, False, 0.5, label
        )
        assert progress == 0.5
        assert actual == label
        assert color.startswith("#")


def test_native_status_overlay_changes_right_click_label_after_full_ring() -> None:
    progress, _, label = active_progress(
        0.0, 0.0, 0.0, 0.40, False
    )
    assert (progress, label) == (0.40, "松嘴取消")
    progress, _, label = active_progress(
        0.0, 0.0, 0.0, 1.0, False
    )
    assert (progress, label) == (1.0, "松嘴右键")

    progress, _, label = active_progress(
        0.0,
        0.0,
        0.0,
        0.0,
        False,
        0.65,
        "慢速",
        "松嘴切换到中速",
    )
    assert (progress, label) == (0.65, "松嘴切换到中速")


def test_whistle_uses_one_fresh_ring_per_gesture() -> None:
    assert ring_presentation(0.4, 0.0, 2) == ("single", 0)
    assert ring_presentation(0.2, 0.0, 2) == ("single", 0)


def test_mode_rings_keep_the_current_persistent_level() -> None:
    assert ring_presentation(0.0, 0.5, 0) == ("mode", 0)
    assert ring_presentation(0.0, 0.5, 2) == ("mode", 2)


def test_wide_mouth_rings_stack_without_boundary_residue() -> None:
    assert ring_presentation(0.0, 0.0, 0, 0.4) == ("wide", 0)
    assert ring_presentation(0.0, 0.0, 0, 1.0) == ("wide", 0)
    assert ring_presentation(0.0, 0.0, 0, 1.0, 0.4) == ("wide", 1)
    assert ring_presentation(0.0, 0.0, 0, 1.0, 1.0) == ("wide", 1)
    assert ring_presentation(0.0, 0.0, 0, 1.0, 1.0, 0.1) == ("wide", 1)
    assert ring_presentation(0.0, 0.0, 0, 1.0, 1.0, 0.4) == ("wide", 2)


def test_native_status_overlay_process_starts_and_stops_hidden() -> None:
    overlay = NativeStatusOverlay(1000, 800)
    try:
        time.sleep(0.25)
        assert overlay.healthy
    finally:
        overlay.close()


def test_native_status_overlay_draws_mode_and_whistle_ring_stacks() -> None:
    overlay = NativeStatusOverlay(1000, 800)
    try:
        time.sleep(0.20)
        overlay.show(
            "MODE STACK",
            mode_progress=0.5,
            mode_label="DESKTOP",
            mode_completed_rings=2,
            cursor_x=500,
            cursor_y=300,
        )
        deadline = time.monotonic() + 1.0
        while (
            overlay.applied_revision != overlay.snapshot_revision
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        assert overlay.applied_revision == overlay.snapshot_revision
        assert overlay.healthy
        overlay.show(
            "LIP STACK",
            whistle_progress=0.5,
            cursor_x=500,
            cursor_y=300,
        )
        deadline = time.monotonic() + 1.0
        while (
            overlay.applied_revision != overlay.snapshot_revision
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        assert overlay.applied_revision == overlay.snapshot_revision
        assert overlay.healthy
    finally:
        overlay.close()


def test_native_status_overlay_follows_cursor_and_flips_above_bottom_edge() -> None:
    assert overlay_position(500, 300, 1000, 800) == (412, 330)
    bottom_x, bottom_y = overlay_position(990, 790, 1000, 800)
    assert bottom_x == 814
    assert bottom_y < 790


def test_status_overlay_progress_buckets_are_sparse() -> None:
    bucket = lambda value: int(max(0.0, min(1.0, value)) * 16.0 + 1e-9)
    assert bucket(0.01) == bucket(0.06) == 0
    assert bucket(0.07) == 1
    assert bucket(1.0) == 16


def test_deferred_double_click_does_not_sleep_in_control_loop() -> None:
    mouse = WindowsMouse.__new__(WindowsMouse)
    mouse._second_click_due = None
    calls: list[float] = []
    mouse.left_click = lambda: calls.append(time.monotonic()) is None
    started = time.perf_counter()
    assert mouse.begin_double_click(10.0, interval=0.06)
    assert time.perf_counter() - started < 0.02
    assert len(calls) == 1
    assert mouse.pump_double_click(10.05) is None
    assert mouse.double_click_pending
    assert mouse.pump_double_click(10.06) is True
    assert len(calls) == 2
    assert not mouse.double_click_pending


def _snapshot_test_state():
    context = multiprocessing.get_context("spawn")
    return (
        context.RawArray("B", 8192),
        context.RawArray("I", 2),
        context.RawValue("I", 0),
    )


def test_status_overlay_snapshot_has_no_stale_message_backlog() -> None:
    buffer, lengths, revision = _snapshot_test_state()
    assert _write_latest_snapshot(
        buffer, lengths, revision, ("show", "old-double")
    )
    assert _write_latest_snapshot(buffer, lengths, revision, ("hide",))
    assert _write_latest_snapshot(
        buffer, lengths, revision, ("show", "new-click")
    )
    latest = _read_latest_snapshot(buffer, lengths, revision, 0)
    assert latest == (3, ("show", "new-click"))
    assert _read_latest_snapshot(buffer, lengths, revision, 3) is None


def test_status_overlay_snapshot_clears_every_gesture_family() -> None:
    buffer, lengths, revision = _snapshot_test_state()
    states = (
        ("show", "wide"),
        ("show", "lip"),
        ("show", "mode"),
        ("show", "notice"),
        ("hide",),
    )
    for state in states:
        assert _write_latest_snapshot(buffer, lengths, revision, state)
    latest = _read_latest_snapshot(buffer, lengths, revision, 0)
    assert latest == (len(states), ("hide",))


def test_precision_cursor_accepts_small_adjustments() -> None:
    config = PrecisionCursorConfig(
        stick_radius_px=3.0,
        median_window=1,
    )
    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    x, _ = c.update(0.01, 0.0)
    assert 500 < x < 510


def test_fine_mode_reduces_gain_away_from_center() -> None:
    config = PrecisionCursorConfig(stick_radius_px=0.0, fine_stick_radius_px=0.0, median_window=1)
    coarse = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    coarse.calibrate(0.0, 0.0, x=500, y=500)
    coarse_x, _ = coarse.update(0.20, 0.0)

    fine = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    fine.calibrate(0.0, 0.0, x=500, y=500)
    fine.enter_fine(0.0, 0.0)
    fine_x, _ = fine.update(0.20, 0.0)
    assert 500 < fine_x < coarse_x


def test_exiting_fine_mode_does_not_jump() -> None:
    config = PrecisionCursorConfig(stick_radius_px=0.0, fine_stick_radius_px=0.0, median_window=1)
    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    c.enter_fine(0.0, 0.0)
    refined = c.update(0.10, 0.0)
    c.exit_fine(0.10, 0.0, now=1.0)
    assert not c.fine_active
    assert c.update(0.10, 0.0, now=1.0) == refined


def test_exiting_fine_restores_original_coarse_mapping() -> None:
    config = PrecisionCursorConfig(
        stick_radius_px=0.0,
        fine_stick_radius_px=0.0,
        median_window=1,
        resume_seconds=0.35,
    )
    reference = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    reference.calibrate(0.0, 0.0, x=500, y=500)
    expected = reference.update(0.10, 0.05)

    c = PrecisionCursorController(config, screen_w=1000, screen_h=1000)
    c.calibrate(0.0, 0.0, x=500, y=500)
    c.enter_fine(0.0, 0.0)
    c.update(0.10, 0.05)
    c.exit_fine(0.10, 0.05, now=1.0)
    restored = c.update(0.10, 0.05, now=1.40)
    assert restored == expected


def test_reanchoring_fine_after_smile_release_prevents_drift() -> None:
    config = PrecisionCursorConfig(
        stick_radius_px=0.0,
        fine_stick_radius_px=0.0,
        median_window=1,
    )
    c = PrecisionCursorController(config, screen_w=1000, screen_h=800)
    c.calibrate(0.0, 0.0, x=500, y=400)
    c.enter_fine(0.15, -0.04)
    c.reanchor_fine(0.12, -0.02, x=500, y=400)
    assert c.update(0.12, -0.02) == (500.0, 400.0)


def test_closing_precision_preserves_full_downward_range() -> None:
    config = PrecisionCursorConfig(
        stick_radius_px=0.0,
        fine_stick_radius_px=0.0,
        median_window=1,
        resume_seconds=0.35,
    )
    c = PrecisionCursorController(config, screen_w=1000, screen_h=800)
    c.calibrate(0.0, 0.0, x=500, y=400)
    c.enter_fine(0.0, 0.08)
    c.exit_fine(0.0, 0.08, now=1.0)
    _, bottom = c.update(0.0, config.max_pitch_down, now=1.40)
    assert bottom == 799


def test_position_interpolator_is_smooth_and_bounded() -> None:
    p = PositionInterpolator(0.0, 0.0, time_constant=0.012)
    p.step(0.0)
    p.set_target(100.0, 50.0)
    middle = p.step(0.008)
    assert 0.0 < middle[0] < 100.0
    assert 0.0 < middle[1] < 50.0
    previous = middle
    for index in range(2, 20):
        current = p.step(index * 0.008)
        assert previous[0] <= current[0] <= 100.0
        assert previous[1] <= current[1] <= 50.0
        previous = current


def test_position_interpolator_freeze_never_coasts() -> None:
    p = PositionInterpolator(0.0, 0.0)
    p.step(0.0)
    p.set_target(100.0, 0.0)
    moving = p.step(0.008)
    frozen = p.freeze()
    assert frozen == moving
    assert p.step(0.050) == frozen


def test_absolute_mouse_coordinate_covers_virtual_desktop() -> None:
    assert absolute_mouse_coordinate(-1920, -1920, 3840) == 0
    assert absolute_mouse_coordinate(1919, -1920, 3840) == 65535
    middle = absolute_mouse_coordinate(0, -1920, 3840)
    assert 32760 <= middle <= 32780


def test_windows_mouse_recovers_when_set_cursor_pos_is_rejected() -> None:
    class FakeUser32:
        def __init__(self) -> None:
            self.set_calls = 0
            self.send_calls = 0
            self.x = 10
            self.y = 20

        def SetCursorPos(self, x: int, y: int) -> int:
            self.set_calls += 1
            if self.set_calls == 1:
                return 0
            self.x, self.y = int(x), int(y)
            return 1

        def GetCursorPos(self, point) -> int:
            point._obj.x = self.x
            point._obj.y = self.y
            return 1

        def GetCursorInfo(self, info) -> int:
            info._obj.flags = 1
            info._obj.hCursor = 123
            return 1

        def GetSystemMetrics(self, metric: int) -> int:
            return {76: 0, 77: 0, 78: 2880, 79: 1920}[metric]

        def SendInput(self, count, inputs, size) -> int:
            del inputs, size
            self.send_calls += 1
            return count

    fake = FakeUser32()
    mouse = WindowsMouse.__new__(WindowsMouse)
    mouse.available = True
    mouse._user32 = fake
    mouse._cursor_restore_attempts = 0
    mouse._clip_release_attempts = 0
    mouse._last_move_error = 0
    mouse._left_held = False
    mouse._second_click_due = None

    assert mouse.move_to(800, 600)
    assert fake.set_calls == 2
    assert fake.send_calls == 1
    assert mouse.position() == (800, 600)
    assert mouse.cursor_restore_attempts == 1


def test_windows_mouse_releases_clip_that_excludes_target() -> None:
    class FakeUser32:
        def __init__(self) -> None:
            self.clipped = True
            self.x, self.y = 900, 10

        def SetCursorPos(self, x: int, y: int) -> int:
            if self.clipped:
                self.x, self.y = 900, 10
            else:
                self.x, self.y = int(x), int(y)
            return 1

        def GetCursorPos(self, point) -> int:
            point._obj.x, point._obj.y = self.x, self.y
            return 1

        def GetCursorInfo(self, info) -> int:
            info._obj.flags, info._obj.hCursor = 1, 123
            return 1

        def GetClipCursor(self, rect) -> int:
            if self.clipped:
                rect._obj.left, rect._obj.top = 900, 10
                rect._obj.right, rect._obj.bottom = 901, 11
            else:
                rect._obj.left, rect._obj.top = 0, 0
                rect._obj.right, rect._obj.bottom = 1920, 1080
            return 1

        def ClipCursor(self, _rect) -> int:
            self.clipped = False
            return 1

        def GetSystemMetrics(self, metric: int) -> int:
            return {76: 0, 77: 0, 78: 1920, 79: 1080}[metric]

        def SendInput(self, count, inputs, size) -> int:
            del inputs, size
            return count

    mouse = WindowsMouse.__new__(WindowsMouse)
    mouse.available = True
    mouse._user32 = FakeUser32()
    mouse._cursor_restore_attempts = 0
    mouse._clip_release_attempts = 0
    mouse._last_move_error = 0
    mouse._left_held = False
    mouse._second_click_due = None

    assert mouse.move_to(300, 400)
    assert mouse.position() == (300, 400)
    assert mouse.clip_release_attempts == 1


def test_windows_mouse_recovers_touch_promoted_pointer_mode() -> None:
    class FakeUser32:
        def __init__(self) -> None:
            self.pinned = True
            self.x, self.y = 900, 10

        def SetCursorPos(self, x: int, y: int) -> int:
            if not self.pinned:
                self.x, self.y = int(x), int(y)
            return 1

        def GetCursorPos(self, point) -> int:
            point._obj.x, point._obj.y = self.x, self.y
            return 1

        def GetCursorInfo(self, info) -> int:
            info._obj.flags, info._obj.hCursor = 1, 123
            return 1

        def GetClipCursor(self, rect) -> int:
            rect._obj.left, rect._obj.top = 0, 0
            rect._obj.right, rect._obj.bottom = 1920, 1080
            return 1

        def GetSystemMetrics(self, metric: int) -> int:
            return {76: 0, 77: 0, 78: 1920, 79: 1080}[metric]

        def SendInput(self, count, inputs, size) -> int:
            del size
            if inputs._obj.mi.dwFlags == 1:
                self.pinned = False
            return count

        def GetForegroundWindow(self):
            return 0

    mouse = WindowsMouse.__new__(WindowsMouse)
    mouse.available = True
    mouse._user32 = FakeUser32()
    mouse._cursor_restore_attempts = 0
    mouse._clip_release_attempts = 0
    mouse._last_move_error = 0
    mouse._stuck_move_count = 0
    mouse._input_mode_recovery_attempts = 0
    mouse._capture_cancel_attempts = 0
    mouse._last_input_recovery_at = 0.0
    mouse._left_held = False
    mouse._second_click_due = None

    assert not mouse.move_to(300, 400)
    assert mouse.move_to(300, 400)
    assert mouse.position() == (300, 400)
    assert mouse.input_mode_recovery_attempts == 1


def test_smooth_mouse_external_rebound_pauses_worker_without_restart() -> None:
    class FakeProcess:
        def is_alive(self) -> bool:
            return True

    class FakeMouse:
        def __init__(self) -> None:
            self.x, self.y = 900, 10
            self.pinned = True
            self.recoveries = 0

        def position(self) -> tuple[int, int]:
            return self.x, self.y

        def move_to(self, x: float, y: float) -> bool:
            if self.pinned:
                return False
            self.x, self.y = int(x), int(y)
            return True

        def recover_stale_pointer_mode(self) -> bool:
            self.recoveries += 1
            return True

    mover = SmoothMouseMover.__new__(SmoothMouseMover)
    mover.mouse = FakeMouse()
    mover._lock = threading.Lock()
    mover._shared = [100.0, 100.0, 100.0, 100.0, 0.0, time.monotonic(),
                     0.0, 0.0, 0.0, 2.0, 0x8000, 0.0, 0.0, 0.0,
                     0.0, 0.0, 0.0]
    mover._process = FakeProcess()
    mover._fallback_failures = 0
    mover._restart_count = 0
    mover._last_restart_at = 0.0
    mover._actual_mismatch_since = time.monotonic() - 1.0
    mover._external_rebound_recoveries = 0
    mover._external_rebound_active = False
    mover._external_match_since = None

    mover.set_target(300.0, 400.0)
    assert mover._external_rebound_active
    assert mover._shared[11] == 1.0
    assert mover._restart_count == 0
    assert mover.mouse.recoveries == 1

    mover.mouse.pinned = False
    mover.mouse.x, mover.mouse.y = 300, 400
    mover._external_match_since = time.monotonic() - 1.0
    mover.set_target(300.0, 400.0)
    assert not mover._external_rebound_active
    assert mover._shared[11] == 0.0
    assert mover._restart_count == 0


class ProcessTestMouse:
    """Picklable on Windows so the spawned worker also uses a fake device."""

    cursor_restore_attempts = 0
    clip_release_attempts = 0
    last_move_error = 0
    input_mode_recovery_attempts = 0
    capture_cancel_attempts = 0

    def position(self) -> tuple[int, int]:
        return 100, 100

    def move_to(self, x: float, y: float) -> bool:
        return True

    def cursor_info(self) -> tuple[bool, int]:
        return True, 123


def test_smooth_mouse_process_starts_and_stops_cleanly() -> None:
    mover = SmoothMouseMover(ProcessTestMouse(), mouse_factory=ProcessTestMouse)
    try:
        deadline = time.monotonic() + 2.0
        while not mover.healthy and time.monotonic() < deadline:
            time.sleep(0.02)
        assert mover.healthy
        assert mover.position() == (100.0, 100.0)
        diagnostic = mover.diagnostics()
        assert diagnostic["alive"] is True
        if sys.platform == "win32":
            assert diagnostic["dpi_awareness"] in (1, 2)
            assert diagnostic["priority_class"] == 0x00008000
            assert diagnostic["cursor_visible"] in (True, False)
            assert isinstance(diagnostic["cursor_handle"], int)
        assert diagnostic["output_owner"] == "child"
        assert diagnostic["cursor_restores"] >= 0
        assert diagnostic["target"] == (100.0, 100.0)
        assert diagnostic["actual"] == (100, 100)

        # Simulate an already-entered fallback. The live child keeps its
        # heartbeat current while paused, then resumes only after set_target
        # performs an atomic position/serial/owner handoff.
        with mover._lock:
            mover._shared[11] = 1.0
        time.sleep(0.03)
        assert mover.diagnostics()["output_owner"] == "parent"
        mover.set_target(130.0, 140.0)
        assert mover.diagnostics()["output_owner"] == "child"

        # A transient child output failure must not stay latched after the
        # parent successfully writes the requested fallback position.
        with mover._lock:
            mover._shared[6] = 1.0
        mover.set_target(150.0, 160.0)
        recovered = mover.diagnostics()
        assert recovered["output_failed"] is False
        assert recovered["output_owner"] == "child"
    finally:
        mover.close()


def test_camera_reader_never_blocks_control_loop_and_drops_old_frames() -> None:
    class BlockingCapture:
        def __init__(self) -> None:
            self.calls = 0
            self.release_event = threading.Event()

        def read(self):
            self.calls += 1
            if self.calls == 1:
                return True, "frame-1"
            self.release_event.wait(2.0)
            return False, None

        def release(self) -> None:
            self.release_event.set()

    capture = BlockingCapture()
    reader = _LatestFrameReader(capture)
    reader.start()
    try:
        deadline = time.monotonic() + 1.0
        frame = None
        while frame is None and time.monotonic() < deadline:
            frame = reader.take_latest()
            time.sleep(0.002)
        assert frame == "frame-1"

        started = time.perf_counter()
        assert reader.take_latest() is None
        assert time.perf_counter() - started < 0.02
        assert reader.frame_age < 1.0
    finally:
        reader.stop()


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
