"""Read-only progress and feedback shared by preview, magnifier and cursor HUD."""

from __future__ import annotations

from dataclasses import dataclass

import cv2

from app.control.camera_skin import GREEN
from app.control.gesture_signals import MouthSignals
from app.control.mouth_click import (
    FastGameClickDetector,
    SmileSpeedDetector,
    WhistleRightClickDetector,
    WideMouthCommandDetector,
)
from app.control.native_status_overlay import NativeStatusOverlay
from app.control.speed_modes import (
    MEDIUM, SLOW, SPEED_MODES, SPEED_RING_ORDER,
    completed_mode_rings_before, cycled_control_mode,
)
from app.vision.head import HeadPose


CONTOURS = [
    [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152],
    [152, 148, 176, 149, 150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109, 10],
]


@dataclass(frozen=True, slots=True)
class SmileRing:
    """The ring being drawn can differ from the speed committed on release."""

    target: str
    progress: float
    completed: int
    action_label: str
    next_mode: str

    @classmethod
    def from_detector(cls, detector: SmileSpeedDetector, origin: str, now: float) -> SmileRing | None:
        if not detector.in_progress:
            return None
        completed = detector.completed_circles(now)
        paused = detector.in_stage_pause(now) and completed > 0
        committed = cycled_control_mode(origin, completed)
        next_mode = cycled_control_mode(origin, completed + 1)
        action = "松嘴切换到" if completed else "松嘴保持"
        return cls(
            target=committed if paused else next_mode,
            progress=1.0 if paused else detector.progress(now),
            completed=completed,
            action_label=action + SPEED_MODES[committed].label,
            next_mode=next_mode,
        )


@dataclass(frozen=True, slots=True)
class GestureFeedback:
    """Snapshot after recognition. Reading it never advances a detector."""

    click: float
    double: float
    drag: float
    whistle: float
    smile: SmileRing | None
    wide_active: bool
    wide_locked: bool
    whistle_active: bool
    whistle_ready: bool
    whistle_state: str
    dragging: bool

    @classmethod
    def capture(
        cls,
        now: float,
        wide: WideMouthCommandDetector | FastGameClickDetector,
        whistle: WhistleRightClickDetector,
        smile: SmileSpeedDetector,
        smile_origin: str,
    ) -> GestureFeedback:
        return cls(
            click=wide.click_progress(now),
            double=wide.double_progress(now),
            drag=wide.drag_progress(now),
            whistle=whistle.progress(now),
            smile=SmileRing.from_detector(smile, smile_origin, now),
            wide_active=wide.in_progress,
            wide_locked=wide.motion_lock_active,
            whistle_active=whistle.claims_gesture,
            whistle_ready=whistle.ready,
            whistle_state=whistle.state,
            dragging=wide.dragging,
        )

    def control_state(self, mode: str, game: bool, face_valid: bool) -> str:
        if self.dragging and self.wide_active:
            return "OPEN - HOLD TO DROP"
        if self.drag > 0:
            return "HOLD FOR DRAG"
        if self.double > 0:
            return "RELEASE FOR DOUBLE / HOLD FOR DRAG"
        if self.click >= 1.0:
            return "RELEASE FOR CLICK / HOLD FOR DOUBLE"
        if self.wide_active:
            return "GAME QUICK CLICK" if game else "HOLD FOR CLICK"
        if self.whistle_active:
            return "RELEASE FOR RIGHT CLICK" if self.whistle_ready else "WHISTLE MOUTH - HOLD FOR RIGHT"
        if self.smile:
            next_name = SPEED_MODES[self.smile.next_mode].debug_name
            return f"SMILE {self.smile.completed} - NEXT {next_name}"
        if self.dragging:
            return "DRAGGING - OPEN TO DROP"
        if mode == MEDIUM:
            return "MEDIUM SPEED"
        if mode == SLOW:
            return "PRECISION MODE"
        return "CONTROL" if face_valid else "PAUSED - NO FACE"

    def show_overlay(
        self,
        overlay: NativeStatusOverlay,
        state: str,
        position: tuple[float, float],
        *,
        reanchoring: bool,
        show_drag: bool,
    ) -> None:
        wide = self.wide_locked and not reanchoring
        whistle = not wide and self.whistle_active
        ring = self.smile
        show_speed = not wide and not whistle and ring is not None
        overlay.show(
            state,
            click_progress=self.click if wide else 0.0,
            double_progress=self.double if wide else 0.0,
            drag_progress=self.drag if wide else 0.0,
            whistle_progress=self.whistle if whistle else 0.0,
            mode_progress=max(0.01, ring.progress) if show_speed else 0.0,
            mode_label=SPEED_MODES[ring.target].label if ring else "",
            mode_action_label=ring.action_label if ring else "",
            mode_completed_rings=completed_mode_rings_before(ring.target) if ring else 0,
            dragging=show_drag,
            cursor_x=position[0],
            cursor_y=position[1],
        )

    def draw_preview(self, frame, landmarks) -> None:
        if not landmarks:
            return
        h, w = frame.shape[:2]
        points = [(int(lm.x * w), int(lm.y * h)) for lm in landmarks]
        for line in CONTOURS:
            for a, b in zip(line, line[1:]):
                cv2.line(frame, points[a], points[b], GREEN, 1, cv2.LINE_AA)
        center = points[1]
        cv2.circle(frame, center, 3, (235, 245, 240), -1, cv2.LINE_AA)
        for progress, radius, color, width in (
            (self.click, 24, (0, 255, 255), 3),
            (self.double, 28, (0, 140, 255), 3),
            (self.drag, 32, (0, 255, 0), 3),
            (self.whistle, 36, (255, 0, 255), 5),
        ):
            if progress > 0:
                cv2.ellipse(frame, center, (radius, radius), -90, 0, int(360 * progress), color, width)
        if self.smile:
            for mode, radius in zip(SPEED_RING_ORDER, (34, 41, 48)):
                current = mode == self.smile.target
                extent = int(360 * self.smile.progress) if current else 360
                cv2.ellipse(frame, center, (radius, radius), -90, 0, extent, SPEED_MODES[mode].bgr, 5)
                if current:
                    break

    def draw_debug(
        self, frame, state: str, pose: HeadPose, signals: MouthSignals,
        mode: str | None, cursor_fraction: tuple[float, float],
    ) -> None:
        mini_w, mini_h = 120, 68
        x0, y0 = frame.shape[1] - mini_w - 10, 44
        cv2.rectangle(frame, (x0, y0), (x0 + mini_w, y0 + mini_h), (60, 60, 60), -1)
        px = x0 + int(cursor_fraction[0] * mini_w)
        py = y0 + int(cursor_fraction[1] * mini_h)
        cv2.circle(frame, (px, py), 4, (0, 255, 0), -1)
        mode_text = f" mode={SPEED_MODES[mode].debug_name}" if mode else ""
        cv2.putText(
            frame,
            f"{state} {'jaw' if signals.jaw_score is not None else 'mouth'}={signals.mouth_ratio:.2f} "
            f"funnel={signals.raw_funnel_score:.2f} smile={signals.smile_score:.2f} "
            f"shape={'WAIT' if signals.mouth_shape is None else signals.mouth_shape} "
            f"yaw={pose.yaw * 57.3:+.1f} pitch={pose.pitch * 57.3:+.1f}{mode_text}",
            (10, 58), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 255, 0), 1,
        )
        if mode is None:
            return
        cv2.putText(frame, "WHISTLE: RIGHT CLICK  SMILE: MODE + RINGS (MOD 3)  WIDE: 1/2/3",
                    (10, 80), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 255, 255), 1)
        cv2.putText(
            frame,
            f"rawP={signals.raw_press_score:.2f} rawS={signals.raw_smile_score:.2f} "
            f"arc={signals.lip_arc:.3f} "
            f"arc/base={signals.lip_arc_ratio:.3f}",
            (10, 100),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 255),
            1,
        )
        cv2.putText(
            frame,
            f"WHISTLE RIGHT funnel={signals.raw_funnel_score:.2f}/{signals.whistle_score:.2f} "
            f"width={signals.whistle_width_ratio:.2f} gap={signals.whistle_face_gap:.2f} "
            f"state={self.whistle_state} "
            f"progress={self.whistle:.2f}",
            (10, 120),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 180, 80),
            1,
        )
