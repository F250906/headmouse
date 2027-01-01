"""Measure facial expressions once per frame before deciding which gesture owns it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from app.control.mouth_click import (
    CategoryLike,
    LandmarkLike,
    LowerLipArcGate,
    WhistleMouthGeometryTracker,
    compensated_smile_score,
    jaw_open_score,
    mouth_funnel_score,
    mouth_open_ratio,
    mouth_press_score,
    mouth_pucker_score,
    mouth_smile_score,
    pitch_compensated_jaw_open_score,
    pose_compensated_whistle_score,
    should_learn_lower_lip_neutral,
)


@dataclass(frozen=True, slots=True)
class MouthSignals:
    """Raw measurements and pose-corrected scores used by control and feedback."""

    jaw_score: float | None
    raw_funnel_score: float
    raw_pucker_score: float
    raw_press_score: float
    raw_smile_score: float
    visual_mouth_ratio: float
    upward_pitch: float
    mouth_ratio: float
    whistle_score: float
    whistle_width_ratio: float
    whistle_face_gap: float
    whistle_jaw_score: float
    wide_detection_ratio: float
    mouth_shape: str | None
    smile_score: float
    lip_arc: float
    lip_arc_ratio: float


class MouthSignalTracker:
    """Keep neutral lip measurements across frames until manual recalibration."""

    def __init__(self) -> None:
        self._whistle = WhistleMouthGeometryTracker()
        self._lip_arc = LowerLipArcGate()

    def reset(self) -> None:
        self._lip_arc.reset()
        self._whistle.reset()

    def measure(
        self,
        landmarks: Sequence[LandmarkLike] | None,
        blendshapes: Sequence[CategoryLike] | None,
        *,
        relative_yaw: float,
        relative_pitch: float,
        calibrated: bool,
        gesture_owner: str | None,
        wide_trigger: float,
    ) -> MouthSignals:
        jaw_score = jaw_open_score(blendshapes)
        raw_funnel_score = mouth_funnel_score(blendshapes) or 0.0
        raw_pucker_score = mouth_pucker_score(blendshapes) or 0.0
        raw_press_score = mouth_press_score(blendshapes) or 0.0
        raw_smile_score = mouth_smile_score(blendshapes) or 0.0
        visual_mouth_ratio = mouth_open_ratio(landmarks)
        upward_pitch = max(0.0, -relative_pitch)
        mouth_ratio = pitch_compensated_jaw_open_score(
            jaw_score,
            visual_mouth_ratio,
            upward_pitch,
        )
        whistle_score = pose_compensated_whistle_score(
            raw_funnel_score,
            relative_yaw,
            relative_pitch,
        )
        whistle_width_ratio, whistle_face_gap = self._whistle.update(
            landmarks,
            learn_neutral=(
                not calibrated
                or (
                    gesture_owner is None
                    and raw_funnel_score < 0.03
                    and raw_smile_score < 0.10
                    and (jaw_score or 0.0) < 0.15
                )
            ),
        )
        geometry_whistle_score = (
            self._whistle.whistle_geometry_score()
            if raw_pucker_score >= 0.90
            else 0.0
        )
        whistle_score = max(whistle_score, geometry_whistle_score)
        # Wide-mouth pitch recovery must not make an upward whistle look too
        # open for its own detector. Use the unmodified semantic jaw evidence.
        whistle_jaw_score = (
            jaw_score if jaw_score is not None else visual_mouth_ratio
        )
        # Semantic jawOpen spikes to 0.5+ during a whistle on this camera even
        # while the absolute inner-lip gap stays tiny. Never start a wide-mouth
        # ring without visible opening relative to the whole face.
        wide_detection_ratio = (
            mouth_ratio
            if self._whistle.visibly_wide_open
            else min(mouth_ratio, wide_trigger - 1e-3)
        )
        neutral_geometry = should_learn_lower_lip_neutral(
            calibrated=calibrated,
            raw_press=raw_press_score,
            raw_smile=raw_smile_score,
            mouth_open=mouth_ratio,
        )
        mouth_shape = self._lip_arc.update(
            landmarks,
            learn_neutral=neutral_geometry,
        )
        smile_score = compensated_smile_score(
            raw_smile_score,
            mouth_shape,
            self._lip_arc.last_ratio,
            upward_pitch=upward_pitch,
        )
        return MouthSignals(
            jaw_score=jaw_score,
            raw_funnel_score=raw_funnel_score,
            raw_pucker_score=raw_pucker_score,
            raw_press_score=raw_press_score,
            raw_smile_score=raw_smile_score,
            visual_mouth_ratio=visual_mouth_ratio,
            upward_pitch=upward_pitch,
            mouth_ratio=mouth_ratio,
            whistle_score=whistle_score,
            whistle_width_ratio=whistle_width_ratio,
            whistle_face_gap=whistle_face_gap,
            whistle_jaw_score=whistle_jaw_score,
            wide_detection_ratio=wide_detection_ratio,
            mouth_shape=mouth_shape,
            smile_score=smile_score,
            lip_arc=self._lip_arc.last_arc,
            lip_arc_ratio=self._lip_arc.last_ratio,
        )
