"""Diagnostic reporting for the head control loop, with no input or window updates."""

from __future__ import annotations

import time

from app.control.gesture_feedback import GestureFeedback
from app.control.gesture_signals import MouthSignals
from app.control.native_status_overlay import NativeStatusOverlay
from app.vision.head import HeadPose


def log_mouse(
    diagnostic: dict, now: float, frame_gap_ms: float,
    status_overlay: NativeStatusOverlay | None,
) -> None:
    hud_updates = status_overlay.snapshot_updates if status_overlay else 0
    hud_failures = status_overlay.send_failures if status_overlay else 0
    print(
        "[鼠标诊断] "
        f"mono={now:.3f} frame_gap={frame_gap_ms:.1f}ms "
        f"alive={diagnostic['alive']} pid={diagnostic['pid']} "
        f"exit={diagnostic['exitcode']} "
        f"heartbeat={diagnostic['heartbeat_age']:.3f}s "
        f"failed={diagnostic['output_failed']} "
        f"dpi={diagnostic['dpi_awareness']} "
        f"priority=0x{diagnostic['priority_class']:X} "
        f"owner={diagnostic['output_owner']} "
        "stabilizer=fixed "
        f"calls={diagnostic['successes']}/{diagnostic['attempts']} "
        f"visible={diagnostic['cursor_visible']} "
        f"cursor=0x{(diagnostic['cursor_handle'] or 0):X} "
        f"restores={diagnostic['cursor_restores']} "
        f"clip_releases={diagnostic['clip_releases']} "
        f"move_error={diagnostic['move_error']} "
        f"clip={diagnostic['clip_rect']} "
        f"restarts={diagnostic['output_restarts']} "
        f"external_rebounds={diagnostic['external_rebounds']} "
        f"input_recoveries={diagnostic['input_recoveries']} "
        f"capture_cancels={diagnostic['capture_cancels']} "
        f"target={diagnostic['target']} "
        f"smooth={diagnostic['current']} "
        f"actual={diagnostic['actual']} "
        f"hud_snapshot={hud_updates}/{hud_failures}",
        flush=True,
    )


def log_expression(
    signals: MouthSignals, feedback: GestureFeedback, *,
    pose: HeadPose, upper_pose: HeadPose, pointer_pose: HeadPose,
    neutral: tuple[float, float], upper_active: bool,
    owner: str | None, wide_engaged: bool, smile_engaged: bool,
) -> None:
    neutral_yaw, neutral_pitch = neutral
    if wide_engaged or feedback.wide_active:
        expression_state = "wide"
    elif feedback.whistle_active:
        expression_state = "whistle"
    elif smile_engaged or feedback.smile:
        expression_state = "smile"
    else:
        expression_state = "neutral"
    print(
        "[影子头姿] "
        f"expr={expression_state} "
        f"matrix=({pose.yaw - neutral_yaw:+.4f},"
        f"{pose.pitch - neutral_pitch:+.4f},"
        f"{pose.roll:+.4f}) "
        f"upper=({upper_pose.yaw:+.4f},"
        f"{upper_pose.pitch:+.4f},{upper_pose.roll:+.4f}) "
        f"pointer=({pointer_pose.yaw - neutral_yaw:+.4f},"
        f"{pointer_pose.pitch - neutral_pitch:+.4f}) "
        f"upper_control={upper_active} "
        f"owner={owner or 'none'} "
        f"valid={upper_pose.valid} "
        f"jaw={signals.mouth_ratio:.3f} "
        f"rawJaw={(signals.jaw_score if signals.jaw_score is not None else -1.0):.3f} "
        f"visualGap={signals.visual_mouth_ratio:.3f} "
        f"upward={signals.upward_pitch:.3f} "
        f"smile={signals.smile_score:.3f} "
        f"rawP={signals.raw_press_score:.3f} rawS={signals.raw_smile_score:.3f} "
        f"funnel={signals.raw_funnel_score:.3f}/{signals.whistle_score:.3f} "
        f"pucker={signals.raw_pucker_score:.3f} "
        f"mouthWidth={signals.whistle_width_ratio:.3f} "
        f"faceGap={signals.whistle_face_gap:.3f} "
        f"whistleState={feedback.whistle_state} "
        f"whistleProgress={feedback.whistle:.2f} "
        f"shape={signals.mouth_shape or 'NONE'} "
        f"arc/base={signals.lip_arc_ratio:.3f} "
        f"relative=({pose.yaw - neutral_yaw:+.3f},"
        f"{pose.pitch - neutral_pitch:+.3f})",
        flush=True,
    )


def log_slow_frame(
    *, frame_gap_ms: float, loop_ms: float, capture_ms: float, inference_ms: float,
    logic_ms: float, imshow_ms: float, wait_key_ms: float,
) -> None:
    if (
        frame_gap_ms >= 100.0
        or loop_ms >= 100.0
        or capture_ms >= 80.0
        or inference_ms >= 80.0
        or imshow_ms >= 80.0
        or wait_key_ms >= 80.0
    ):
        print(
            "[性能诊断] "
            f"mono={time.monotonic():.3f} gap={frame_gap_ms:.1f}ms "
            f"total={loop_ms:.1f}ms capture={capture_ms:.1f}ms "
            f"inference={inference_ms:.1f}ms logic={logic_ms:.1f}ms "
            f"imshow={imshow_ms:.1f}ms waitKey={wait_key_ms:.1f}ms",
            flush=True,
        )
