"""光标控制：头部姿态 → 屏幕坐标，带死区、增益和输出稳定器。

设计原则（无障碍场景）：
- 绝对定位：头停在哪儿，光标就在哪儿，不需要"推着走"
- 死区：头微动不触发移动，防抖
"""

from __future__ import annotations

from dataclasses import dataclass, field
from collections import deque
import math
import statistics
from typing import Iterable


def stable_pose_center(
    yaw_values: Iterable[float],
    pitch_values: Iterable[float],
    *,
    max_spread: float = 0.035,
) -> tuple[float, float] | None:
    """Return a median neutral pose only when the sampling window is stable."""
    yaw = [float(value) for value in yaw_values]
    pitch = [float(value) for value in pitch_values]
    if not yaw or len(yaw) != len(pitch):
        return None
    if max(yaw) - min(yaw) > max_spread:
        return None
    if max(pitch) - min(pitch) > max_spread:
        return None
    return float(statistics.median(yaw)), float(statistics.median(pitch))


def pose_near_reference(
    yaw: float,
    pitch: float,
    reference_yaw: float,
    reference_pitch: float,
    *,
    max_yaw_offset: float = 0.06,
    max_pitch_offset: float = 0.055,
) -> bool:
    """Reject a motionless but deliberately turned head as a new neutral."""
    return (
        abs(float(yaw) - float(reference_yaw)) <= max_yaw_offset
        and abs(float(pitch) - float(reference_pitch)) <= max_pitch_offset
    )


def reanchor_notice_state(
    yaw: float,
    pitch: float,
    reference_yaw: float,
    reference_pitch: float,
    *,
    max_yaw_offset: float = 0.06,
    max_pitch_offset: float = 0.055,
) -> str:
    """Describe the shortest corrective movement toward the calibrated pose."""
    yaw_delta = float(yaw) - float(reference_yaw)
    pitch_delta = float(pitch) - float(reference_pitch)
    yaw_error = abs(yaw_delta) / max(float(max_yaw_offset), 1e-6)
    pitch_error = abs(pitch_delta) / max(float(max_pitch_offset), 1e-6)
    if yaw_error <= 1.0 and pitch_error <= 1.0:
        return "RETURN FORWARD - HOLD"
    if yaw_error >= pitch_error:
        return "RETURN FORWARD - LEFT" if yaw_delta > 0 else "RETURN FORWARD - RIGHT"
    return "RETURN FORWARD - UP" if pitch_delta > 0 else "RETURN FORWARD - DOWN"


@dataclass
class StablePoseWindow:
    """Wait for a short relaxed multi-frame window before choosing a neutral."""

    hold_seconds: float = 0.20
    max_spread: float = 0.018
    min_samples: int = 4
    _started_at: float | None = None
    _yaw: list[float] = field(default_factory=list)
    _pitch: list[float] = field(default_factory=list)

    def reset(self) -> None:
        self._started_at = None
        self._yaw.clear()
        self._pitch.clear()

    def update(
        self,
        yaw: float,
        pitch: float,
        now: float,
        *,
        eligible: bool = True,
    ) -> tuple[float, float] | None:
        if not eligible:
            self.reset()
            return None
        if self._started_at is None:
            self._started_at = float(now)
        self._yaw.append(float(yaw))
        self._pitch.append(float(pitch))
        if len(self._yaw) < max(1, int(self.min_samples)):
            return None
        if float(now) - self._started_at < max(0.0, float(self.hold_seconds)):
            return None
        center = stable_pose_center(
            self._yaw,
            self._pitch,
            max_spread=self.max_spread,
        )
        if center is None:
            # Discard the moving window and require a fresh quiet interval.
            last_yaw, last_pitch = float(yaw), float(pitch)
            self.reset()
            self._started_at = float(now)
            self._yaw.append(last_yaw)
            self._pitch.append(last_pitch)
            return None
        self.reset()
        return center


@dataclass
class SoftCursorLeash:
    """Bound expression-induced drift without creating an early hard freeze."""

    free_radius_px: float = 2.0
    escape_pose_distance: float = 0.025
    escape_hold_seconds: float = 0.16
    active: bool = False
    bypassed: bool = False
    _anchor: tuple[float, float] = (0.0, 0.0)
    _pose_anchor: tuple[float, float] = (0.0, 0.0)
    _escape_since: float | None = None

    def reset(self) -> None:
        self.active = False
        self.bypassed = False
        self._escape_since = None

    def begin(
        self,
        x: float,
        y: float,
        yaw: float,
        pitch: float,
    ) -> None:
        self.active = True
        self.bypassed = False
        self._anchor = (float(x), float(y))
        self._pose_anchor = (float(yaw), float(pitch))
        self._escape_since = None

    def apply(
        self,
        x: float,
        y: float,
        yaw: float,
        pitch: float,
        now: float,
        *,
        outer_radius_px: float,
        evidence: float,
        escape_allowed: bool = True,
    ) -> tuple[float, float]:
        if not self.active:
            self.begin(x, y, yaw, pitch)
        if self.bypassed:
            return float(x), float(y)

        pose_distance = math.hypot(
            float(yaw) - self._pose_anchor[0],
            float(pitch) - self._pose_anchor[1],
        )
        if not escape_allowed:
            self._escape_since = None
        elif pose_distance >= max(0.0, self.escape_pose_distance):
            if self._escape_since is None:
                self._escape_since = float(now)
            elif float(now) - self._escape_since >= max(
                0.0, self.escape_hold_seconds
            ):
                self.bypassed = True
                return float(x), float(y)
        else:
            self._escape_since = None

        strength = max(0.0, min(1.0, float(evidence)))
        outer = max(self.free_radius_px + 0.5, float(outer_radius_px))
        # Weak evidence uses the requested generous radius. Strong evidence
        # tightens it by 45%, but never creates a zero-motion hard lock.
        radius = outer * (1.0 - 0.45 * strength)
        radius = max(self.free_radius_px + 0.5, radius)
        dx = float(x) - self._anchor[0]
        dy = float(y) - self._anchor[1]
        distance = math.hypot(dx, dy)
        if distance <= self.free_radius_px or distance <= 1e-9:
            return float(x), float(y)

        span = max(0.5, radius - self.free_radius_px)
        compressed = self.free_radius_px + span * (
            1.0 - math.exp(-(distance - self.free_radius_px) / span)
        )
        scale = compressed / distance
        return self._anchor[0] + dx * scale, self._anchor[1] + dy * scale


@dataclass
class CursorConfig:
    gain: float = 6.25         # 0.08 头部偏移可覆盖半个屏幕
    deadzone: float = 0.004    # 死区（归一化）
    max_offset: float = 0.08   # 头部最大有效偏移，超出按上限算
    output_smoothing: float = 0.22  # 小幅移动的输出平滑
    fast_smoothing: float = 0.45    # 大幅移动时加快追随
    fast_distance_px: float = 180.0
    stick_radius_px: float = 10.0   # 目标在此半径内时吸附不动


@dataclass
class CursorController:
    config: CursorConfig = field(default_factory=CursorConfig)
    screen_w: int = 1920
    screen_h: int = 1080

    x: float = 0.0
    y: float = 0.0
    _neutral: tuple[float, float] = (0.0, 0.0)

    def calibrate(self, yaw: float, pitch: float) -> None:
        """把当前位置设为静止点（屏幕中心）。"""
        self._neutral = (yaw, pitch)
        self.x = self.screen_w / 2
        self.y = self.screen_h / 2

    def update(self, yaw: float, pitch: float) -> tuple[float, float]:
        dyaw = yaw - self._neutral[0]
        dpitch = pitch - self._neutral[1]

        if abs(dyaw) < self.config.deadzone:
            dyaw = 0.0
        if abs(dpitch) < self.config.deadzone:
            dpitch = 0.0

        lim = self.config.max_offset
        dyaw = max(-lim, min(lim, dyaw))
        dpitch = max(-lim, min(lim, dpitch))

        cx = self.screen_w / 2
        cy = self.screen_h / 2
        target_x = cx + dyaw * self.config.gain * self.screen_w
        target_y = cy + dpitch * self.config.gain * self.screen_h

        # 输出端再做一层吸附 + 自适应平滑：静止时不抖，大动作仍能跟手。
        dx = target_x - self.x
        dy = target_y - self.y
        distance = (dx * dx + dy * dy) ** 0.5
        if distance <= self.config.stick_radius_px:
            return self.x, self.y

        alpha = (
            self.config.fast_smoothing
            if distance >= self.config.fast_distance_px
            else self.config.output_smoothing
        )
        alpha = max(0.0, min(1.0, alpha))
        self.x = max(0.0, min(self.screen_w - 1, self.x + dx * alpha))
        self.y = max(0.0, min(self.screen_h - 1, self.y + dy * alpha))
        return self.x, self.y


@dataclass(frozen=True)
class PrecisionCursorConfig:
    """Nonlinear absolute mapping: precise near neutral, full range at extremes."""

    max_yaw: float = 0.20
    max_pitch: float = 0.14       # upward range (negative pitch), about 8 degrees
    max_pitch_down: float = 0.11  # downward range, about 6.3 degrees
    vertical_center_slope: float = 0.45
    edge_slope: float = 0.18
    curve: float = 1.35
    stick_radius_px: float = 4.0
    moving_stick_radius_px: float = 2.0
    adaptive_radius_distance_px: float = 60.0
    edge_escape_stick_radius_px: float = 0.25
    edge_response_zone_ratio: float = 0.08
    fine_stick_radius_px: float = 2.0
    fine_gain: float = 0.097
    fine_gain_y: float = 0.088
    median_window: int = 3
    resume_seconds: float = 0.35


@dataclass
class PrecisionCursorController:
    """Absolute head pointer without velocity integration or coasting."""

    config: PrecisionCursorConfig = field(default_factory=PrecisionCursorConfig)
    screen_w: int = 1920
    screen_h: int = 1080

    x: float = 0.0
    y: float = 0.0
    _neutral: tuple[float, float] = (0.0, 0.0)
    _origin: tuple[float, float] = (0.0, 0.0)
    _history_x: deque[float] = field(default_factory=deque)
    _history_y: deque[float] = field(default_factory=deque)
    _fine_active: bool = False
    _fine_neutral: tuple[float, float] = (0.0, 0.0)
    _fine_origin: tuple[float, float] = (0.0, 0.0)
    _resume_from: tuple[float, float] | None = None
    _resume_started: float | None = None
    def calibrate(
        self,
        yaw: float,
        pitch: float,
        *,
        x: float | None = None,
        y: float | None = None,
        now: float | None = None,
    ) -> None:
        self._neutral = (yaw, pitch)
        self.x = self.screen_w / 2 if x is None else float(x)
        self.y = self.screen_h / 2 if y is None else float(y)
        self._origin = (self.x, self.y)
        self._fine_active = False
        self._resume_from = None
        self._resume_started = None
        window = max(1, int(self.config.median_window))
        self._history_x = deque(maxlen=window)
        self._history_y = deque(maxlen=window)

    @property
    def fine_active(self) -> bool:
        return self._fine_active

    def enter_fine(self, yaw: float, pitch: float) -> None:
        if self._fine_active:
            return
        self._fine_active = True
        self._fine_neutral = (yaw, pitch)
        self._fine_origin = (self.x, self.y)
        self._resume_from = None
        self._resume_started = None
        self._history_x.clear()
        self._history_y.clear()

    def reanchor_fine(
        self,
        yaw: float,
        pitch: float,
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> None:
        """Rebase fine control after the toggle expression has relaxed."""
        if not self._fine_active:
            return
        self.x = self.x if x is None else float(x)
        self.y = self.y if y is None else float(y)
        self._fine_neutral = (yaw, pitch)
        self._fine_origin = (self.x, self.y)
        self._history_x.clear()
        self._history_y.clear()

    def exit_fine(
        self, yaw: float, pitch: float, *, now: float | None = None
    ) -> None:
        if not self._fine_active:
            return
        self._fine_active = False
        self._history_x.clear()
        self._history_y.clear()
        self._resume_from = (self.x, self.y) if now is not None else None
        self._resume_started = now

    def resume_from_external_mode(
        self,
        yaw: float,
        pitch: float,
        x: float,
        y: float,
        *,
        now: float,
    ) -> None:
        """Resume from a local UI mode at the current pose and screen point."""
        self.x, self.y = float(x), float(y)
        self._history_x.clear()
        self._history_y.clear()
        if self._fine_active:
            self.reanchor_fine(yaw, pitch, x=x, y=y)
        else:
            # Reusing the old full-screen neutral makes the pointer visibly
            # chase an unrelated target after leaving medium speed. Anchor
            # coarse control here instead, so hand-off has zero residual drift.
            self._neutral = (float(yaw), float(pitch))
            self._origin = (self.x, self.y)
            self._resume_from = None
            self._resume_started = None

    @staticmethod
    def _shape(delta: float, maximum: float, curve: float) -> float:
        normalized = max(-1.0, min(1.0, delta / max(maximum, 1e-6)))
        return math.copysign(abs(normalized) ** curve, normalized)

    @staticmethod
    def _shape_smooth_stop(
        delta: float, maximum: float, edge_slope: float = 0.0
    ) -> float:
        """Smooth mapping with low center gain and responsive screen edges."""
        normalized = max(-1.0, min(1.0, delta / max(maximum, 1e-6)))
        magnitude = abs(normalized)
        if magnitude >= 1.0:
            return math.copysign(1.0, normalized)
        edge = max(0.0, min(1.0, edge_slope))
        shaped = (
            (3.0 - edge) * magnitude * magnitude
            + (edge - 2.0) * magnitude * magnitude * magnitude
        )
        return math.copysign(shaped, normalized)

    @staticmethod
    def _shape_vertical(
        delta: float,
        maximum: float,
        center_slope: float,
        edge_slope: float = 0.0,
    ) -> float:
        """Respond near neutral while still easing to a stop at the edge."""
        normalized = max(-1.0, min(1.0, delta / max(maximum, 1e-6)))
        magnitude = abs(normalized)
        if magnitude >= 1.0:
            return math.copysign(1.0, normalized)
        slope = max(0.0, min(1.0, center_slope))
        edge = max(0.0, min(1.0, edge_slope))
        # Cubic Hermite curve constrained to f(0)=0, f(1)=1,
        # f'(0)=slope and f'(1)=0. Unlike smoothstep, small deliberate
        # pitch changes are not swallowed around the neutral pose.
        shaped = (
            slope * magnitude
            + (3.0 - 2.0 * slope - edge) * magnitude * magnitude
            + (slope + edge - 2.0) * magnitude * magnitude * magnitude
        )
        return math.copysign(shaped, normalized)

    @staticmethod
    def _target(origin: float, end: float, shaped: float) -> float:
        if shaped < 0:
            return origin * (1.0 + shaped)
        return origin + (end - origin) * shaped

    def _edge_adjusted_stick_radius(
        self,
        stick_radius: float,
        raw_x: float,
        raw_y: float,
    ) -> float:
        """Shrink coarse stabilization smoothly before reaching an edge."""
        zone = max(0.0, min(0.5, self.config.edge_response_zone_ratio))
        if zone <= 0.0:
            return stick_radius
        max_x = max(1.0, float(self.screen_w - 1))
        max_y = max(1.0, float(self.screen_h - 1))
        edge_distance = min(
            max(0.0, min(1.0, raw_x / max_x)),
            max(0.0, min(1.0, (max_x - raw_x) / max_x)),
            max(0.0, min(1.0, raw_y / max_y)),
            max(0.0, min(1.0, (max_y - raw_y) / max_y)),
        )
        t = max(0.0, min(1.0, edge_distance / zone))
        eased = t * t * (3.0 - 2.0 * t)
        edge_radius = max(0.0, self.config.edge_escape_stick_radius_px)
        return edge_radius + (stick_radius - edge_radius) * eased

    def update(self, yaw: float, pitch: float, now: float | None = None) -> tuple[float, float]:
        if self._fine_active:
            scale_x = self.screen_w * self.config.fine_gain / (2.0 * self.config.max_yaw)
            scale_y = self.screen_h * self.config.fine_gain_y / (2.0 * self.config.max_pitch)
            raw_x = self._fine_origin[0] + (yaw - self._fine_neutral[0]) * scale_x
            raw_y = self._fine_origin[1] + (pitch - self._fine_neutral[1]) * scale_y
            stick_radius = self.config.fine_stick_radius_px
        else:
            shaped_x = self._shape_smooth_stop(
                yaw - self._neutral[0],
                self.config.max_yaw,
                self.config.edge_slope,
            )
            pitch_delta = pitch - self._neutral[1]
            pitch_range = (
                self.config.max_pitch_down if pitch_delta >= 0 else self.config.max_pitch
            )
            shaped_y = self._shape_vertical(
                pitch_delta,
                pitch_range,
                self.config.vertical_center_slope,
                self.config.edge_slope,
            )
            raw_x = self._target(self._origin[0], self.screen_w - 1, shaped_x)
            raw_y = self._target(self._origin[1], self.screen_h - 1, shaped_y)
            if (
                now is not None
                and self._resume_from is not None
                and self._resume_started is not None
            ):
                elapsed = max(0.0, now - self._resume_started)
                t = min(1.0, elapsed / max(self.config.resume_seconds, 1e-6))
                eased = t * t * (3.0 - 2.0 * t)
                raw_x = self._resume_from[0] + (raw_x - self._resume_from[0]) * eased
                raw_y = self._resume_from[1] + (raw_y - self._resume_from[1]) * eased
                if t >= 1.0:
                    self._resume_from = None
                    self._resume_started = None
            stick_radius = self.config.stick_radius_px
        self._history_x.append(raw_x)
        self._history_y.append(raw_y)
        target_x = float(statistics.median(self._history_x))
        target_y = float(statistics.median(self._history_y))

        dx = target_x - self.x
        dy = target_y - self.y
        distance = (dx * dx + dy * dy) ** 0.5
        active_stick_radius = stick_radius
        if not self._fine_active:
            active_stick_radius = self._edge_adjusted_stick_radius(
                stick_radius,
                raw_x,
                raw_y,
            )
        if distance <= active_stick_radius:
            return self.x, self.y

        if not self._fine_active and active_stick_radius > 0.0:
            moving_radius = max(
                0.0,
                min(active_stick_radius, self.config.moving_stick_radius_px),
            )
            blend_distance = max(1e-6, self.config.adaptive_radius_distance_px)
            blend = min(1.0, distance / blend_distance)
            soft_radius = active_stick_radius + (
                moving_radius - active_stick_radius
            ) * blend
            if distance <= soft_radius:
                return self.x, self.y
            # Move only the portion outside the adaptive stabilization radius.
            fraction = (distance - soft_radius) / distance
            target_x = self.x + dx * fraction
            target_y = self.y + dy * fraction

            # Full head deflection must still reach clickable screen edges.
            if raw_x <= 0.0 or raw_x >= self.screen_w - 1:
                target_x = raw_x
            if raw_y <= 0.0 or raw_y >= self.screen_h - 1:
                target_y = raw_y

        # Pose filtering already adapts to motion speed. Assign directly here so
        # the cursor never keeps "catching up" after the user's head has stopped.
        self.x = max(0.0, min(self.screen_w - 1, target_x))
        self.y = max(0.0, min(self.screen_h - 1, target_y))
        return self.x, self.y
