"""Mouth geometry and gesture detectors for clicking, dragging and speed control."""

from __future__ import annotations

import statistics
from collections import deque
from dataclasses import dataclass
from typing import Iterable, Protocol


class LandmarkLike(Protocol):
    x: float
    y: float


class CategoryLike(Protocol):
    category_name: str
    score: float


def select_gesture_owner(
    current: str | None,
    *,
    mouth_open: float,
    smile_score: float,
    wide_trigger: float,
    smile_trigger: float,
    smile_max_jaw: float = 0.38,
) -> str | None:
    """Latch one mouth command so competing expressions cannot steal it."""
    if current in {"wide", "smile", "whistle"}:
        return current
    if mouth_open >= wide_trigger:
        return "wide"
    if smile_score >= smile_trigger and mouth_open < smile_max_jaw:
        return "smile"
    return None


def should_learn_lower_lip_neutral(
    *,
    calibrated: bool,
    raw_press: float,
    raw_smile: float,
    mouth_open: float,
) -> bool:
    """Allow startup baseline learning despite a mildly high neutral press score."""
    if mouth_open >= 0.12 or raw_smile >= 0.15:
        return False
    if not calibrated:
        # Some faces report mouthPress around 0.2 even at rest.  During the
        # explicit look-forward calibration window this is still safe neutral
        # evidence and prevents the geometry gate remaining WAIT forever.
        return raw_press < 0.40
    return raw_press < 0.10 and raw_smile < 0.10


UPPER_INNER_LIP = 13
LOWER_INNER_LIP = 14
LOWER_OUTER_LIP = 17
MOUTH_LEFT = 61
MOUTH_RIGHT = 291
FACE_LEFT = 234
FACE_RIGHT = 454


def _distance(a: LandmarkLike, b: LandmarkLike) -> float:
    return ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5


def mouth_open_ratio(landmarks: Iterable[LandmarkLike] | None) -> float:
    """Return lip gap divided by mouth width; 0 when landmarks are unavailable."""
    points = list(landmarks or [])
    if len(points) <= MOUTH_RIGHT:
        return 0.0
    width = max(_distance(points[MOUTH_LEFT], points[MOUTH_RIGHT]), 1e-6)
    gap = _distance(points[UPPER_INNER_LIP], points[LOWER_INNER_LIP])
    return gap / width


@dataclass(frozen=True)
class WhistleMouthGeometryConfig:
    baseline_alpha: float = 0.20
    contraction_trigger: float = 0.92
    contraction_full: float = 0.80
    max_face_gap: float = 0.08
    wide_face_gap: float = 0.06


class WhistleMouthGeometryTracker:
    """Track mouth-corner contraction and absolute lip gap against face width."""

    def __init__(self, config: WhistleMouthGeometryConfig | None = None) -> None:
        self.config = config or WhistleMouthGeometryConfig()
        self.baseline_width: float | None = None
        self.width_ratio = 1.0
        self.face_gap = 0.0

    def reset(self) -> None:
        self.baseline_width = None
        self.width_ratio = 1.0
        self.face_gap = 0.0

    def update(
        self,
        landmarks: Iterable[LandmarkLike] | None,
        *,
        learn_neutral: bool,
    ) -> tuple[float, float]:
        points = list(landmarks or [])
        if len(points) <= FACE_RIGHT:
            return self.width_ratio, self.face_gap
        face_width = _distance(points[FACE_LEFT], points[FACE_RIGHT])
        if face_width <= 1e-6:
            return self.width_ratio, self.face_gap
        mouth_width = _distance(points[MOUTH_LEFT], points[MOUTH_RIGHT]) / face_width
        self.face_gap = (
            _distance(points[UPPER_INNER_LIP], points[LOWER_INNER_LIP])
            / face_width
        )
        if self.baseline_width is None:
            if learn_neutral:
                self.baseline_width = mouth_width
            self.width_ratio = 1.0
            return self.width_ratio, self.face_gap
        if learn_neutral:
            alpha = max(0.0, min(1.0, self.config.baseline_alpha))
            self.baseline_width += alpha * (mouth_width - self.baseline_width)
        self.width_ratio = mouth_width / max(self.baseline_width, 1e-6)
        return self.width_ratio, self.face_gap

    def whistle_geometry_score(self) -> float:
        if (
            self.baseline_width is None
            or self.width_ratio > self.config.contraction_trigger
            or self.face_gap > self.config.max_face_gap
        ):
            return 0.0
        span = max(
            1e-6,
            self.config.contraction_trigger - self.config.contraction_full,
        )
        strength = min(
            1.0,
            max(0.0, self.config.contraction_trigger - self.width_ratio) / span,
        )
        return 0.12 + 0.18 * strength

    @property
    def visibly_wide_open(self) -> bool:
        return self.face_gap >= self.config.wide_face_gap


def blendshape_score(
    categories: Iterable[CategoryLike] | None, name: str
) -> float | None:
    """Return one named MediaPipe blendshape score when available."""
    for category in categories or []:
        if category.category_name == name:
            return max(0.0, min(1.0, float(category.score)))
    return None


def jaw_open_score(categories: Iterable[CategoryLike] | None) -> float | None:
    return blendshape_score(categories, "jawOpen")


def pitch_compensated_jaw_open_score(
    semantic_score: float | None,
    visual_ratio: float,
    upward_pitch: float,
) -> float:
    """Recover wide-mouth evidence lost when the user looks upward.

    MediaPipe's semantic ``jawOpen`` can shrink at a steep upward pitch.  The
    landmark lip-gap ratio is used only when both the upward angle and visible
    opening are meaningful, so an ordinary closed-mouth head raise cannot
    become a mouth command.
    """
    visual_ratio = max(0.0, float(visual_ratio))
    if semantic_score is None:
        return visual_ratio
    semantic = max(0.0, min(1.0, float(semantic_score)))
    upward = max(0.0, float(upward_pitch))
    if upward <= 0.035 or visual_ratio <= 0.16:
        return semantic

    # A normalized mouth gap of about 0.32 corresponds to deliberate wide
    # opening in our camera geometry, while values near 0.08 are closed.
    visual_evidence = max(0.0, min(1.0, (visual_ratio - 0.08) / 0.48))
    pose_weight = max(0.0, min(1.0, (upward - 0.035) / 0.08))
    recovered = semantic + (max(semantic, visual_evidence) - semantic) * pose_weight
    return max(0.0, min(1.0, recovered))


def pose_compensated_whistle_score(
    funnel_score: float,
    relative_yaw: float,
    relative_pitch: float,
) -> float:
    """Recover funnel evidence lost at side yaw or while looking down.

    Live samples show that the same whistle mouth can fall from roughly 0.13
    frontally to 0.06 at side yaw and 0.09 while looking down. Neutral samples
    at those poses remained below about 0.03, so a bounded pose-only gain
    restores the deliberate gesture without lowering the frontal threshold.
    Looking upward already preserves funnel evidence and receives no gain.
    """
    score = max(0.0, min(1.0, float(funnel_score)))
    side_gain = min(
        1.20,
        max(0.0, abs(float(relative_yaw)) - 0.08) / 0.17 * 1.20,
    )
    down_gain = min(
        0.70,
        max(0.0, float(relative_pitch) - 0.03) / 0.07 * 0.70,
    )
    return min(1.0, score * (1.0 + max(side_gain, down_gain)))


def whistle_should_yield_to_wide(
    mouth_open: float,
    semantic_jaw: float | None,
    absolute_face_gap: float,
    pucker_score: float,
    funnel_score: float,
    *,
    wide_trigger: float = 0.50,
    whistle_trigger: float = 0.12,
) -> bool:
    """Let only an unambiguously wide, non-rounded mouth steal the gesture."""
    rounded_whistle = (
        float(pucker_score) >= 0.90
        and float(funnel_score) >= float(whistle_trigger)
    )
    raw_wide_evidence = (
        float(semantic_jaw or 0.0) >= 0.42
        and float(absolute_face_gap) >= 0.06
    )
    return bool(
        float(mouth_open) >= float(wide_trigger)
        and raw_wide_evidence
        and not rounded_whistle
    )


def mouth_press_score(categories: Iterable[CategoryLike] | None) -> float | None:
    """Require both lip corners to press, rejecting normal close/asymmetric faces."""
    left = blendshape_score(categories, "mouthPressLeft")
    right = blendshape_score(categories, "mouthPressRight")
    if left is None or right is None:
        return None
    return min(left, right)


def mouth_smile_score(categories: Iterable[CategoryLike] | None) -> float | None:
    """Require both mouth corners to smile."""
    left = blendshape_score(categories, "mouthSmileLeft")
    right = blendshape_score(categories, "mouthSmileRight")
    if left is None or right is None:
        return None
    return min(left, right)


@dataclass(frozen=True)
class LowerLipArcConfig:
    flat_ratio: float = 0.80
    flat_exit_ratio: float = 0.98
    curve_ratio: float = 1.12
    curve_exit_ratio: float = 1.02
    minimum_change: float = 0.004
    baseline_alpha: float = 0.25
    median_window: int = 5


class LowerLipArcGate:
    """Classify the lower-lip crescent from two corners and its midpoint."""

    def __init__(self, config: LowerLipArcConfig | None = None) -> None:
        self.config = config or LowerLipArcConfig()
        self.baseline_arc: float | None = None
        self.last_arc = 0.0
        self.last_ratio = 1.0
        self._state = "MID"
        self._history: deque[float] = deque(
            maxlen=max(1, int(self.config.median_window))
        )

    def reset(self) -> None:
        self.baseline_arc = None
        self.last_arc = 0.0
        self.last_ratio = 1.0
        self._state = "MID"
        self._history.clear()

    @staticmethod
    def _measure(landmarks: Iterable[LandmarkLike] | None) -> float | None:
        points = list(landmarks or [])
        if len(points) <= MOUTH_RIGHT:
            return None
        left = points[MOUTH_LEFT]
        right = points[MOUTH_RIGHT]
        dx = right.x - left.x
        dy = right.y - left.y
        width_squared = dx * dx + dy * dy
        if width_squared <= 1e-12:
            return None
        # The midpoint of the inner and outer lower-lip centers is less noisy
        # than either landmark alone. Cross-product distance to the corner
        # chord, divided by mouth width again, is rotation/scale invariant.
        center_x = (
            points[LOWER_INNER_LIP].x + points[LOWER_OUTER_LIP].x
        ) / 2.0
        center_y = (
            points[LOWER_INNER_LIP].y + points[LOWER_OUTER_LIP].y
        ) / 2.0
        cross = abs(dx * (center_y - left.y) - dy * (center_x - left.x))
        return cross / width_squared

    def update(
        self,
        landmarks: Iterable[LandmarkLike] | None,
        *,
        learn_neutral: bool = False,
    ) -> str | None:
        raw_arc = self._measure(landmarks)
        if raw_arc is None:
            return None
        self._history.append(raw_arc)
        arc = float(statistics.median(self._history))
        self.last_arc = arc
        if self.baseline_arc is None:
            if not learn_neutral:
                return None
            self.baseline_arc = arc
            self._state = "MID"
            return "MID"

        self.last_ratio = arc / max(self.baseline_arc, 1e-6)
        if learn_neutral:
            alpha = max(0.0, min(1.0, self.config.baseline_alpha))
            self.baseline_arc += alpha * (arc - self.baseline_arc)
            self.last_ratio = arc / max(self.baseline_arc, 1e-6)
            self._state = "MID"
            return "MID"

        change = arc - self.baseline_arc
        flat_enter = (
            change <= -self.config.minimum_change
            and self.last_ratio <= self.config.flat_ratio
        )
        curve_enter = (
            change >= self.config.minimum_change
            and self.last_ratio >= self.config.curve_ratio
        )
        if self._state == "FLAT":
            if curve_enter:
                self._state = "CURVE"
            elif self.last_ratio >= self.config.flat_exit_ratio:
                self._state = "MID"
        elif self._state == "CURVE":
            if flat_enter:
                self._state = "FLAT"
            elif self.last_ratio <= self.config.curve_exit_ratio:
                self._state = "MID"
        elif flat_enter:
            self._state = "FLAT"
        elif curve_enter:
            self._state = "CURVE"
        return self._state


def compensated_smile_score(
    raw_smile_score: float,
    mouth_shape: str | None,
    arc_ratio: float,
    *,
    upward_pitch: float = 0.0,
    minimum_raw_evidence: float = 0.08,
    strong_curve_ratio: float = 1.20,
    off_axis_pitch_threshold: float = 0.05,
    off_axis_minimum_raw: float = 0.12,
    off_axis_curve_ratio: float = 1.02,
    compensated_score: float = 0.50,
) -> float:
    """Boost weak bilateral smile evidence when safe geometry agrees."""
    if (
        mouth_shape == "CURVE"
        and arc_ratio >= strong_curve_ratio
        and raw_smile_score >= minimum_raw_evidence
    ):
        return max(raw_smile_score, compensated_score)
    if (
        mouth_shape == "MID"
        and upward_pitch >= off_axis_pitch_threshold
        and arc_ratio >= off_axis_curve_ratio
        and raw_smile_score >= off_axis_minimum_raw
    ):
        # Looking upward suppresses MediaPipe's mouthSmile scores on the target
        # camera.  MID plus a slightly rising lower-lip arc supplies the missing
        # geometric evidence. A flat lip never receives this boost.
        return max(raw_smile_score, compensated_score)
    return raw_smile_score


def mouth_pucker_score(categories: Iterable[CategoryLike] | None) -> float | None:
    return blendshape_score(categories, "mouthPucker")


def mouth_funnel_score(categories: Iterable[CategoryLike] | None) -> float | None:
    return blendshape_score(categories, "mouthFunnel")


@dataclass(frozen=True)
class WideMouthCommandConfig:
    intent_ratio: float = 0.18
    intent_release_ratio: float = 0.12
    trigger_ratio: float = 0.50
    release_ratio: float = 0.14
    click_hold_seconds: float = 0.65
    double_hold_seconds: float = 1.40
    drag_hold_seconds: float = 2.15
    stage_pause_seconds: float = 0.15
    closing_pause_ratio: float = 0.32
    closing_drop_delta: float = 0.04
    closing_resume_ratio: float = 0.42
    # Only continuously observed open-mouth time counts. A delayed/dropped
    # vision frame must not make the ring jump across a command boundary.
    max_verified_frame_gap: float = 0.10
    # Before the first ring is complete, tolerate a longer semantic-jaw
    # dropout. MediaPipe can briefly report a nearly closed jaw while the
    # user is still opening. Once an actionable ring is complete, keep the
    # shorter release confirmation so click submission remains responsive.
    incomplete_release_confirm_seconds: float = 0.30
    release_confirm_seconds: float = 0.12


class WideMouthCommandDetector:
    """Resolve one/two/three wide-mouth stages into click/double/drag.

    Single and double click are committed when the mouth relaxes, so reaching
    the third stage can start a drag without first emitting either click.
    While dragging, one fresh first-stage gesture toggles the held button off.
    """

    def __init__(self, config: WideMouthCommandConfig | None = None) -> None:
        self.config = config or WideMouthCommandConfig()
        self.armed = False
        self.dragging = False
        self._started_at: float | None = None
        self._verified_elapsed = 0.0
        self._last_verified_at: float | None = None
        self._release_started_at: float | None = None
        self._last_ratio: float | None = None
        self._closing_intent = False
        self._intent_active = False
        self.last_event_elapsed = 0.0
        self.last_event_ratio = 0.0
        self.last_release_duration = 0.0

    def reset(self) -> bool:
        """Reset state and report whether a held left button must be released."""
        was_dragging = self.dragging
        self.armed = False
        self.dragging = False
        self._started_at = None
        self._verified_elapsed = 0.0
        self._last_verified_at = None
        self._release_started_at = None
        self._last_ratio = None
        self._closing_intent = False
        self._intent_active = False
        return was_dragging

    def update(
        self,
        ratio: float,
        now: float,
        *,
        face_valid: bool = True,
        allow_action: bool = True,
    ) -> str | None:
        if not face_valid:
            return "drag_stop" if self.reset() else None

        if ratio >= self.config.intent_ratio:
            self._intent_active = True
        elif ratio <= self.config.intent_release_ratio:
            self._intent_active = False

        if not self.armed:
            if ratio <= self.config.release_ratio:
                self.armed = True
            return None

        if not allow_action:
            self._started_at = None
            self._verified_elapsed = 0.0
            self._last_verified_at = None
            self._release_started_at = None
            self._last_ratio = None
            self._closing_intent = False
            return None

        if self._started_at is None:
            if ratio >= self.config.trigger_ratio:
                self._started_at = now
                self._verified_elapsed = 0.0
                self._last_verified_at = now
                self._release_started_at = None
                self._last_ratio = ratio
                self._closing_intent = False
            return None

        previous_ratio = self._last_ratio
        self._last_ratio = ratio
        if ratio >= self.config.closing_resume_ratio:
            self._closing_intent = False
        elif (
            previous_ratio is not None
            and previous_ratio - ratio >= self.config.closing_drop_delta
            and ratio <= self.config.closing_pause_ratio
        ):
            self._closing_intent = True

        if ratio <= self.config.release_ratio:
            if self._release_started_at is None:
                self._release_started_at = now
            # A tentative low-jaw frame is not verified open-mouth time.
            # Move the sampling anchor forward so a rebound cannot add the
            # debounce interval back into the progress ring.
            self._last_verified_at = now
            required_release = (
                self.config.release_confirm_seconds
                if self._verified_elapsed >= self.config.click_hold_seconds
                else self.config.incomplete_release_confirm_seconds
            )
            if now - self._release_started_at < required_release:
                return None
        else:
            self._release_started_at = None
            previous = self._last_verified_at
            if previous is not None and not self._closing_intent:
                observed_gap = max(0.0, now - previous)
                self._verified_elapsed += min(
                    observed_gap,
                    max(0.0, self.config.max_verified_frame_gap),
                )
            self._last_verified_at = now
        elapsed = self._verified_elapsed

        if ratio <= self.config.release_ratio:
            self.last_event_elapsed = elapsed
            self.last_event_ratio = ratio
            self.last_release_duration = max(
                0.0,
                now - (
                    self._release_started_at
                    if self._release_started_at is not None
                    else now
                ),
            )
            self._started_at = None
            self._verified_elapsed = 0.0
            self._last_verified_at = None
            self._release_started_at = None
            self._last_ratio = None
            self._closing_intent = False
            # The observed relaxed frame immediately rearms the next cycle.
            self.armed = True
            if self.dragging:
                if elapsed >= self.config.click_hold_seconds:
                    self.dragging = False
                    return "drag_stop"
                return "cancel"
            if elapsed >= self._drag_ready_elapsed():
                self.dragging = True
                return "drag_start"
            if elapsed >= self._double_ready_elapsed():
                return "double_click"
            if elapsed >= self.config.click_hold_seconds:
                return "click"
            return "cancel"
        return None

    @property
    def in_progress(self) -> bool:
        return self._started_at is not None

    @property
    def engaged(self) -> bool:
        """Whether early opening intent should freeze pointer motion."""
        return self._intent_active or self._started_at is not None

    @property
    def motion_lock_active(self) -> bool:
        """Only lock after the wide-mouth command has actually started."""
        # A forming command must hold the pointer still, but an established
        # drag must immediately give head motion back to the user. Including
        # ``dragging`` here leaves the OS button held while permanently
        # freezing the pointer at the pickup position.
        return self._started_at is not None

    def _elapsed(self, now: float) -> float:
        del now
        if self._started_at is None:
            return 0.0
        return self._verified_elapsed

    def _double_ready_elapsed(self) -> float:
        return self.config.double_hold_seconds + self.config.stage_pause_seconds

    def _drag_ready_elapsed(self) -> float:
        return self.config.drag_hold_seconds + 2.0 * self.config.stage_pause_seconds

    def click_progress(self, now: float) -> float:
        return min(1.0, self._elapsed(now) / self.config.click_hold_seconds)

    def double_progress(self, now: float) -> float:
        elapsed = self._elapsed(now) - (
            self.config.click_hold_seconds + self.config.stage_pause_seconds
        )
        span = self.config.double_hold_seconds - self.config.click_hold_seconds
        return min(1.0, max(0.0, elapsed) / max(1e-6, span))

    def drag_progress(self, now: float) -> float:
        if self.dragging:
            return self.click_progress(now)
        elapsed = self._elapsed(now) - (
            self.config.double_hold_seconds + 2.0 * self.config.stage_pause_seconds
        )
        span = self.config.drag_hold_seconds - self.config.double_hold_seconds
        return min(1.0, max(0.0, elapsed) / max(1e-6, span))


@dataclass(frozen=True)
class FastGameClickConfig:
    intent_ratio: float = 0.18
    trigger_ratio: float = 0.50
    trigger_release_ratio: float = 0.36
    release_ratio: float = 0.14
    confirm_seconds: float = 0.10
    max_verified_frame_gap: float = 0.10


class FastGameClickDetector:
    """Emit one immediate click per deliberate open-mouth onset."""

    def __init__(self, config: FastGameClickConfig | None = None) -> None:
        self.config = config or FastGameClickConfig()
        self.armed = False
        self.dragging = False
        self._started_at: float | None = None
        self._verified_elapsed = 0.0
        self._last_verified_at: float | None = None
        self.last_event_elapsed = 0.0
        self.last_event_ratio = 0.0
        self.last_release_duration = 0.0

    def reset(self) -> bool:
        self.armed = False
        self._started_at = None
        self._verified_elapsed = 0.0
        self._last_verified_at = None
        return False

    def update(
        self,
        ratio: float,
        now: float,
        *,
        face_valid: bool = True,
        allow_action: bool = True,
    ) -> str | None:
        if not face_valid:
            self.reset()
            return None
        if not self.armed:
            if ratio <= self.config.release_ratio:
                self.armed = True
            return None
        if not allow_action:
            self._started_at = None
            self._verified_elapsed = 0.0
            self._last_verified_at = None
            return None
        if self._started_at is None:
            if ratio >= self.config.trigger_ratio:
                self._started_at = now
                self._verified_elapsed = 0.0
                self._last_verified_at = now
            return None
        # Once a deliberate opening has crossed the trigger, tolerate normal
        # landmark flutter while the 100 ms confirmation finishes.  A real
        # cancellation still drops well below this lower sustain threshold.
        if ratio < self.config.trigger_release_ratio:
            self._started_at = None
            self._verified_elapsed = 0.0
            self._last_verified_at = None
            return None
        previous = self._last_verified_at
        if previous is not None:
            self._verified_elapsed += min(
                max(0.0, now - previous),
                self.config.max_verified_frame_gap,
            )
        self._last_verified_at = now
        if self._verified_elapsed < self.config.confirm_seconds:
            return None
        self.last_event_elapsed = self._verified_elapsed
        self.last_event_ratio = ratio
        self._started_at = None
        self._verified_elapsed = 0.0
        self._last_verified_at = None
        self.armed = False
        return "click"

    @property
    def in_progress(self) -> bool:
        return self._started_at is not None

    @property
    def engaged(self) -> bool:
        return self.in_progress

    @property
    def motion_lock_active(self) -> bool:
        return self.in_progress

    def click_progress(self, now: float) -> float:
        del now
        return 0.0

    def double_progress(self, now: float) -> float:
        del now
        return 0.0

    def drag_progress(self, now: float) -> float:
        del now
        return 0.0

@dataclass(frozen=True)
class WhistleRightClickConfig:
    """Thresholds for a rounded, slightly open whistle-mouth right click."""

    # First live pass: frontal whistle samples reached 0.25-0.55 funnel, but
    # off-axis samples often peaked at 0.13-0.19 while neutral stayed near
    # 0.00-0.02. Keep the threshold below those off-axis peaks.
    trigger_funnel: float = 0.12
    sustain_funnel: float = 0.06
    release_funnel: float = 0.025
    # Forming the small round opening raised semantic jawOpen to 0.25-0.42 on
    # this camera even without a deliberate wide-mouth command.
    max_jaw_open: float = 0.45
    max_smile: float = 0.22
    hold_seconds: float = 0.58
    release_confirm_seconds: float = 0.12
    dropout_grace_seconds: float = 0.28


class WhistleRightClickDetector:
    """Commit one right-click after a recognised whistle mouth relaxes."""

    def __init__(self, config: WhistleRightClickConfig | None = None) -> None:
        self.config = config or WhistleRightClickConfig()
        self._candidate_since: float | None = None
        self._dropout_since: float | None = None
        self._release_since: float | None = None
        self._ready = False

    def reset(self) -> None:
        self._candidate_since = None
        self._dropout_since = None
        self._release_since = None
        self._ready = False

    def update(
        self,
        funnel_score: float,
        pucker_score: float,
        jaw_open: float,
        smile_score: float,
        now: float,
        *,
        face_valid: bool = True,
        enabled: bool = True,
    ) -> str | None:
        """Return recognition transitions; the caller performs the mouse input."""
        if not face_valid or not enabled:
            was_active = self.in_progress
            self.reset()
            return "reset" if was_active else None

        # Pucker is observed only as diagnostic context. A whistle is the
        # small rounded opening represented by funnel, not necessarily closed
        # protruding lips, so pucker must not be a trigger requirement.
        del pucker_score
        funnel_score = max(0.0, min(1.0, float(funnel_score)))
        compatible = (
            float(jaw_open) <= self.config.max_jaw_open
            and float(smile_score) <= self.config.max_smile
        )
        if self._candidate_since is None:
            if compatible and funnel_score >= self.config.trigger_funnel:
                self._candidate_since = float(now)
                return "start"
            return None

        if compatible and funnel_score >= self.config.sustain_funnel:
            if self._dropout_since is not None:
                self._candidate_since += float(now) - self._dropout_since
                self._dropout_since = None
            self._release_since = None
            if not self._ready and self._elapsed(now) >= self.config.hold_seconds:
                self._ready = True
                return "ready"
            return None

        # Once the deliberate hold has reached READY, the next sustained
        # relaxation is a submission, even when the score decays through the
        # hysteresis band instead of jumping straight below release_funnel.
        # The former dropout path could therefore report "cancelled" after a
        # gesture that had already been recognised successfully.
        if self._ready:
            self._dropout_since = None
            if self._release_since is None:
                self._release_since = float(now)
                return None
            if float(now) - self._release_since < self.config.release_confirm_seconds:
                return None
            self.reset()
            return "right_click"

        if funnel_score <= self.config.release_funnel:
            if self._release_since is None:
                self._release_since = float(now)
                return None
            if float(now) - self._release_since < self.config.release_confirm_seconds:
                return None
            event = "right_click" if self._ready else "cancelled"
            self.reset()
            return event

        self._release_since = None
        if self._dropout_since is None:
            self._dropout_since = float(now)
            return None
        if float(now) - self._dropout_since <= self.config.dropout_grace_seconds:
            return None
        self.reset()
        return "cancelled"

    def _elapsed(self, now: float) -> float:
        if self._candidate_since is None:
            return 0.0
        effective_now = (
            min(float(now), self._dropout_since)
            if self._dropout_since is not None
            else float(now)
        )
        return max(0.0, effective_now - self._candidate_since)

    def progress(self, now: float) -> float:
        return min(1.0, self._elapsed(now) / max(self.config.hold_seconds, 1e-6))

    @property
    def in_progress(self) -> bool:
        return self._candidate_since is not None

    @property
    def claims_gesture(self) -> bool:
        """Reserve this mouth gesture while the whistle candidate is active."""
        return self._candidate_since is not None

    @property
    def ready(self) -> bool:
        """Whether the whistle hold has already become a recognised gesture."""
        return self._ready

    @property
    def motion_lock_active(self) -> bool:
        return self._candidate_since is not None


    @property
    def state(self) -> str:
        if self._candidate_since is None:
            return "IDLE"
        return "READY" if self._ready else "HOLD"


@dataclass(frozen=True)
class SmileSpeedConfig:
    trigger_score: float = 0.45
    release_score: float = 0.20
    max_jaw_open: float = 0.20
    hold_seconds: float = 0.85
    # Unlike wide-mouth commands, smile rings form one continuous mode
    # cycle. A forced gap here makes the smile score naturally relax during
    # the gap and can falsely submit the just-completed mode.
    stage_pause_seconds: float = 0.0
    # A smile score can briefly collapse at a ring boundary even though the
    # user is still visibly smiling. Require a sustained relaxed expression
    # before committing the completed ring count.
    release_confirm_seconds: float = 0.28


class SmileSpeedDetector:
    """Count complete smile rings and commit the count on relaxation."""

    def __init__(self, config: SmileSpeedConfig | None = None) -> None:
        self.config = config or SmileSpeedConfig()
        self.armed = False
        self._candidate_since: float | None = None
        self._release_since: float | None = None

    def reset(self) -> None:
        self.armed = False
        self._candidate_since = None
        self._release_since = None

    def update(
        self,
        smile_score: float,
        jaw_open: float,
        now: float,
        *,
        face_valid: bool = True,
        allow_toggle: bool = True,
    ) -> int | None:
        if not face_valid:
            self.reset()
            return None
        if not self.armed:
            if smile_score <= self.config.release_score:
                self.armed = True
            return None
        if not allow_toggle:
            self._candidate_since = None
            self._release_since = None
            return None
        if self._candidate_since is not None and jaw_open >= self.config.max_jaw_open:
            self._candidate_since = None
            self._release_since = None
            return None
        if self._candidate_since is not None:
            if smile_score <= self.config.release_score:
                if self._release_since is None:
                    self._release_since = now
                if now - self._release_since < self.config.release_confirm_seconds:
                    return None
                # Commit the state that existed when relaxation began. The
                # confirmation interval must not accidentally finish a ring.
                circles = self.completed_circles(self._release_since)
                self._candidate_since = None
                self._release_since = None
                if circles > 0:
                    return circles
                return None
            if self._release_since is not None:
                # A short score dip was noise. Exclude that interval from the
                # ring timer so the HUD neither jumps nor silently advances.
                self._candidate_since += now - self._release_since
                self._release_since = None
        if smile_score < self.config.trigger_score:
            return None
        if self._candidate_since is None:
            self._candidate_since = now
            self._release_since = None
            return None
        return None

    def engaged(self, smile_score: float) -> bool:
        return self._candidate_since is not None or (
            not self.armed and smile_score > self.config.release_score
        )

    def progress(self, now: float) -> float:
        if self._candidate_since is None:
            return 0.0
        elapsed = max(0.0, self._effective_now(now) - self._candidate_since)
        circle_seconds = max(1e-6, self.config.hold_seconds)
        cycle_seconds = circle_seconds + max(0.0, self.config.stage_pause_seconds)
        within_cycle = elapsed % max(cycle_seconds, 1e-6)
        if within_cycle >= circle_seconds:
            return 0.0
        return within_cycle / circle_seconds

    def completed_circles(self, now: float) -> int:
        if self._candidate_since is None:
            return 0
        elapsed = max(0.0, self._effective_now(now) - self._candidate_since)
        circle_seconds = max(1e-6, self.config.hold_seconds)
        cycle_seconds = circle_seconds + max(0.0, self.config.stage_pause_seconds)
        completed_cycles = int(elapsed / max(cycle_seconds, 1e-6))
        within_cycle = elapsed - completed_cycles * cycle_seconds
        return completed_cycles + int(within_cycle >= circle_seconds)

    def in_stage_pause(self, now: float) -> bool:
        if self._candidate_since is None:
            return False
        elapsed = max(0.0, self._effective_now(now) - self._candidate_since)
        circle_seconds = max(1e-6, self.config.hold_seconds)
        cycle_seconds = circle_seconds + max(0.0, self.config.stage_pause_seconds)
        return elapsed % max(cycle_seconds, 1e-6) >= circle_seconds

    def _effective_now(self, now: float) -> float:
        """Freeze visual/counting time while a possible release is verified."""
        if self._release_since is not None:
            return min(float(now), self._release_since)
        return float(now)

    @property
    def in_progress(self) -> bool:
        return self._candidate_since is not None

    @property
    def motion_lock_active(self) -> bool:
        """A confirmed smile ring freezes motion; weak evidence does not."""
        return self._candidate_since is not None
