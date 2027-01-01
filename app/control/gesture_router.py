"""Arbitrate simultaneous mouth actions without emitting any mouse events."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.control.gesture_signals import MouthSignals
from app.control.mouth_click import (
    FastGameClickDetector,
    SmileSpeedDetector,
    WhistleRightClickDetector,
    WideMouthCommandDetector,
    select_gesture_owner,
    whistle_should_yield_to_wide,
)
from app.control.tutorial_runtime import TutorialPolicy


WideDetector = WideMouthCommandDetector | FastGameClickDetector
SMILE_INTENT_SCORE = 0.05


@dataclass(frozen=True, slots=True)
class GestureDecision:
    wide_event: str | None
    smile_circles: int | None
    smile_engaged: bool
    whistle_engaged: bool
    use_upper_face: bool


@dataclass
class GestureRouter:
    """One expression owns each command from its first candidate to release."""

    whistle: WhistleRightClickDetector = field(default_factory=WhistleRightClickDetector)
    smile: SmileSpeedDetector = field(default_factory=SmileSpeedDetector)
    owner: str | None = None

    def _acquire(
        self, signals: MouthSignals, wide: WideDetector, *,
        enabled: bool, allow_wide: bool, allow_smile: bool,
    ) -> None:
        # A wide opening can start with rounded lips. It may take over an
        # unfinished whistle candidate, never an already confirmed right click.
        clear_opening = whistle_should_yield_to_wide(
            signals.mouth_ratio,
            signals.jaw_score,
            signals.whistle_face_gap,
            signals.raw_pucker_score,
            signals.whistle_score,
            wide_trigger=wide.config.trigger_ratio,
            whistle_trigger=self.whistle.config.trigger_funnel,
        )
        if self.owner == "whistle" and not self.whistle.ready and clear_opening:
            self.whistle.reset()
            self.owner = None
        if self.owner is None and self.whistle.claims_gesture and not clear_opening:
            self.owner = "whistle"
        if enabled:
            self.owner = select_gesture_owner(
                self.owner,
                mouth_open=signals.wide_detection_ratio if allow_wide else 0.0,
                smile_score=signals.smile_score if allow_smile else 0.0,
                wide_trigger=wide.config.trigger_ratio,
                smile_trigger=self.smile.config.trigger_score,
            )

    def advance(
        self, signals: MouthSignals, wide: WideDetector, now: float, *,
        control: bool, enabled: bool, policy: TutorialPolicy | None, on_control: bool,
    ) -> GestureDecision:
        """Process a valid pose after updating whistle evidence for this frame."""
        allow_wide = policy is None or policy.allow_wide or on_control
        allow_smile = policy is None or policy.allow_smile
        self._acquire(
            signals, wide, enabled=enabled, allow_wide=allow_wide, allow_smile=allow_smile,
        )
        wide_event = None
        if control:
            # Even while arming, the detector must see a relaxed mouth.
            eligible = allow_wide and self.owner in (None, "wide")
            wide_event = wide.update(
                signals.wide_detection_ratio if eligible else 0.0,
                now,
                allow_action=enabled and eligible,
            )

        whistle_engaged = (
            control and (policy is None or policy.allow_whistle)
            and self.owner == "whistle" and self.whistle.claims_gesture
        )
        smile_circles = None
        if enabled:
            smile_circles = self.smile.update(
                signals.smile_score if allow_smile else 0.0,
                0.0 if self.owner == "smile" else signals.mouth_ratio,
                now,
                allow_toggle=allow_smile and self.owner in (None, "smile"),
            )

        smile_possible = control and allow_smile and not whistle_engaged
        smile_engaged = (
            smile_possible and self.owner in (None, "smile")
            and self.smile.engaged(signals.smile_score)
        )
        smile_intent = smile_possible and (
            self.smile.in_progress or signals.smile_score > SMILE_INTENT_SCORE
        )
        return GestureDecision(
            wide_event=wide_event,
            smile_circles=smile_circles,
            smile_engaged=smile_engaged,
            whistle_engaged=whistle_engaged,
            use_upper_face=(
                enabled and self.owner != "wide" and not wide.engaged
                and (whistle_engaged or smile_intent)
            ),
        )

    def finish(
        self, signals: MouthSignals, wide: WideDetector,
        decision: GestureDecision, whistle_event: str | None,
    ) -> None:
        """Release ownership after dispatch, including tutorial rejections."""
        if self.owner == "wide":
            released = decision.wide_event is not None or (
                not wide.in_progress and signals.mouth_ratio <= wide.config.release_ratio
            )
        elif self.owner == "smile":
            released = decision.smile_circles is not None or (
                not self.smile.in_progress and signals.smile_score <= self.smile.config.release_score
            )
        elif self.owner == "whistle":
            released = (
                whistle_event in {"right_click", "cancelled", "reset"}
                or not self.whistle.claims_gesture
            )
        else:
            return
        if released:
            self.owner = None
