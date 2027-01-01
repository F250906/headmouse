"""Unit tests for deliberate wide-mouth click detection."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.control.speed_modes import completed_mode_rings_before, cycled_control_mode
from app.control.mouth_click import (
    WhistleRightClickConfig,
    WhistleRightClickDetector,
    WhistleMouthGeometryTracker,
    LowerLipArcConfig,
    LowerLipArcGate,
    FastGameClickDetector,
    SmileSpeedDetector,
    SmileSpeedConfig,
    WideMouthCommandConfig,
    WideMouthCommandDetector,
    compensated_smile_score,
    mouth_pucker_score,
    jaw_open_score,
    mouth_funnel_score,
    mouth_press_score,
    mouth_smile_score,
    mouth_open_ratio,
    pitch_compensated_jaw_open_score,
    pose_compensated_whistle_score,
    whistle_should_yield_to_wide,
    select_gesture_owner,
    should_learn_lower_lip_neutral,
)


def test_fast_game_click_fires_once_then_requires_closed_mouth() -> None:
    detector = FastGameClickDetector()
    assert detector.update(0.05, 0.00) is None
    assert detector.update(0.60, 0.10) is None
    assert detector.update(0.48, 0.16) is None
    assert detector.update(0.52, 0.21) == "click"
    assert detector.update(0.70, 0.35) is None
    assert detector.update(0.05, 0.40) is None
    assert detector.update(0.65, 0.50) is None
    assert detector.update(0.65, 0.61) == "click"


def test_fast_game_click_cancels_a_brief_or_aborted_opening() -> None:
    detector = FastGameClickDetector()
    detector.update(0.05, 0.00)
    detector.update(0.60, 0.10)
    assert detector.update(0.20, 0.14) is None
    assert not detector.in_progress
    detector.update(0.05, 0.20)
    detector.update(0.60, 0.30)
    assert detector.update(0.60, 0.34) is None
    assert detector.update(0.05, 0.35) is None


@dataclass
class P:
    x: float = 0.5
    y: float = 0.5


@dataclass
class C:
    category_name: str
    score: float


def test_gesture_owner_latches_until_caller_releases_it() -> None:
    owner = select_gesture_owner(
        None,
        mouth_open=0.10,
        smile_score=0.60,
        wide_trigger=0.50,
        smile_trigger=0.45,
    )
    assert owner == "smile"
    # Opening the mouth later cannot steal an already visible smile command.
    assert select_gesture_owner(
        owner,
        mouth_open=0.90,
        smile_score=0.0,
        wide_trigger=0.50,
        smile_trigger=0.45,
    ) == "smile"


def test_gesture_owner_distinguishes_moderate_open_smile_from_wide_open() -> None:
    common = dict(
        current=None,
        smile_score=0.60,
        wide_trigger=0.50,
        smile_trigger=0.45,
    )
    assert select_gesture_owner(mouth_open=0.30, **common) == "smile"
    assert select_gesture_owner(mouth_open=0.60, **common) == "wide"


def test_gesture_owner_latches_whistle_candidate() -> None:
    assert select_gesture_owner(
        "whistle",
        mouth_open=0.90,
        smile_score=0.90,
        wide_trigger=0.50,
        smile_trigger=0.45,
    ) == "whistle"


def face_with_mouth(gap: float, width: float = 0.20) -> list[P]:
    points = [P() for _ in range(468)]
    points[61] = P(0.5 - width / 2, 0.5)
    points[291] = P(0.5 + width / 2, 0.5)
    points[13] = P(0.5, 0.5 - gap / 2)
    points[14] = P(0.5, 0.5 + gap / 2)
    return points


def face_with_normalized_mouth(gap: float, width: float) -> list[P]:
    points = face_with_mouth(gap, width)
    points[234] = P(0.20, 0.50)
    points[454] = P(0.80, 0.50)
    return points


def test_whistle_geometry_uses_corner_contraction_and_absolute_gap() -> None:
    tracker = WhistleMouthGeometryTracker()
    width_ratio, face_gap = tracker.update(
        face_with_normalized_mouth(0.01, 0.24),
        learn_neutral=True,
    )
    assert width_ratio == 1.0
    assert face_gap < 0.08
    width_ratio, face_gap = tracker.update(
        face_with_normalized_mouth(0.02, 0.18),
        learn_neutral=False,
    )
    assert width_ratio < 0.80
    assert tracker.whistle_geometry_score() >= 0.12
    assert not tracker.visibly_wide_open


def test_whistle_geometry_rejects_large_absolute_gap_as_wide() -> None:
    tracker = WhistleMouthGeometryTracker()
    tracker.update(face_with_normalized_mouth(0.01, 0.24), learn_neutral=True)
    tracker.update(face_with_normalized_mouth(0.08, 0.18), learn_neutral=False)
    assert tracker.whistle_geometry_score() == 0.0
    assert tracker.visibly_wide_open


def arc_face(*, arc: float = 0.10, mouth_width: float = 0.20) -> list[P]:
    points = face_with_mouth(0.01, mouth_width)
    lower_center_y = 0.50 + arc * mouth_width
    points[14] = P(0.50, lower_center_y)
    points[17] = P(0.50, lower_center_y)
    return points


def test_mouth_ratio_is_normalized_by_width() -> None:
    assert abs(mouth_open_ratio(face_with_mouth(0.08, 0.20)) - 0.4) < 1e-6


def test_jaw_open_score_uses_semantic_blendshape() -> None:
    categories = [
        C("eyeBlinkLeft", 0.9),
        C("jawOpen", 0.72),
        C("mouthPressLeft", 0.64),
        C("mouthPressRight", 0.58),
        C("mouthSmileLeft", 0.71),
        C("mouthSmileRight", 0.63),
        C("mouthPucker", 0.81),
        C("mouthFunnel", 0.67),
    ]
    assert jaw_open_score(categories) == 0.72
    assert mouth_press_score(categories) == 0.58
    assert mouth_smile_score(categories) == 0.63
    assert mouth_pucker_score(categories) == 0.81
    assert mouth_funnel_score(categories) == 0.67
    assert jaw_open_score([C("mouthSmileLeft", 0.5)]) is None


def test_whistle_right_click_commits_after_relaxation() -> None:
    detector = WhistleRightClickDetector(
        WhistleRightClickConfig(
            hold_seconds=0.50,
            release_confirm_seconds=0.10,
        )
    )
    assert detector.update(0.70, 0.10, 0.05, 0.05, 0.00) == "start"
    assert detector.update(0.70, 0.10, 0.05, 0.05, 0.51) == "ready"
    assert detector.state == "READY"
    assert detector.update(0.01, 0.00, 0.05, 0.05, 0.60) is None
    assert detector.update(0.01, 0.00, 0.05, 0.05, 0.71) == "right_click"
    assert detector.state == "IDLE"


def test_whistle_right_click_rejects_open_mouth_and_smile() -> None:
    detector = WhistleRightClickDetector()
    assert detector.update(0.90, 0.10, 0.60, 0.05, 0.00) is None
    assert detector.update(0.90, 0.10, 0.05, 0.60, 0.10) is None
    assert detector.state == "IDLE"


def test_whistle_right_click_accepts_weaker_off_axis_funnel_evidence() -> None:
    detector = WhistleRightClickDetector()
    assert detector.update(0.14, 0.95, 0.20, 0.00, 0.00) == "start"
    assert detector.update(0.08, 0.95, 0.32, 0.00, 0.59) == "ready"


def test_whistle_right_click_ready_relaxation_through_hysteresis_commits() -> None:
    detector = WhistleRightClickDetector(
        WhistleRightClickConfig(
            hold_seconds=0.50,
            release_confirm_seconds=0.10,
        )
    )
    assert detector.update(0.20, 0.90, 0.20, 0.00, 0.00) == "start"
    assert detector.claims_gesture
    assert detector.update(0.10, 0.90, 0.20, 0.00, 0.51) == "ready"
    assert detector.ready
    # 0.04 is below sustain_funnel but above release_funnel. Previously this
    # path eventually cancelled a gesture that had already reached READY.
    assert detector.update(0.04, 0.60, 0.15, 0.00, 0.55) is None
    assert detector.update(0.04, 0.60, 0.15, 0.00, 0.66) == "right_click"
    assert not detector.claims_gesture
    assert not detector.ready


def test_whistle_right_click_unready_dropout_still_cancels() -> None:
    detector = WhistleRightClickDetector(
        WhistleRightClickConfig(dropout_grace_seconds=0.20)
    )
    assert detector.update(0.20, 0.90, 0.20, 0.00, 0.00) == "start"
    assert detector.update(0.04, 0.60, 0.15, 0.00, 0.10) is None
    assert detector.update(0.04, 0.60, 0.15, 0.00, 0.31) == "cancelled"
    assert not detector.claims_gesture


def test_upward_pitch_recovers_wide_mouth_but_not_closed_mouth() -> None:
    # Forward-looking input is deliberately unchanged.
    assert pitch_compensated_jaw_open_score(0.31, 0.40, 0.02) == 0.31
    # A steep upward pose can recover a visibly wide mouth above the command
    # threshold even when semantic jawOpen has weakened.
    recovered = pitch_compensated_jaw_open_score(0.31, 0.40, 0.11)
    assert recovered > 0.50
    # Head angle alone is insufficient: a closed or mildly parted mouth stays
    # well below the wide-mouth trigger.
    assert pitch_compensated_jaw_open_score(0.06, 0.10, 0.20) == 0.06
    assert pitch_compensated_jaw_open_score(0.10, 0.20, 0.20) < 0.30


def test_whistle_pose_compensation_recovers_side_and_down_evidence() -> None:
    assert pose_compensated_whistle_score(0.12, 0.0, 0.0) == 0.12
    assert pose_compensated_whistle_score(0.064, 0.30, 0.0) >= 0.12
    assert pose_compensated_whistle_score(0.088, 0.0, 0.09) >= 0.12
    # The largest neutral side-pose sample remains below the start threshold.
    assert pose_compensated_whistle_score(0.033, 0.34, 0.0) < 0.12


def test_whistle_pose_compensation_does_not_boost_upward_pose() -> None:
    assert pose_compensated_whistle_score(0.08, 0.0, -0.18) == 0.08


def test_rounded_upward_whistle_does_not_yield_to_compensated_wide() -> None:
    assert not whistle_should_yield_to_wide(
        0.64, 0.52, 0.02, 0.996, 0.131
    )


def test_clear_wide_mouth_can_take_over_unready_whistle_candidate() -> None:
    assert whistle_should_yield_to_wide(
        0.55, 0.49, 0.15, 0.75, 0.169
    )


def test_lower_lip_arc_has_flat_mid_and_curve_safety_states() -> None:
    gate = LowerLipArcGate(
        LowerLipArcConfig(
            flat_ratio=0.80,
            curve_ratio=1.12,
            minimum_change=0.004,
            median_window=1,
        )
    )
    assert gate.update(arc_face(arc=0.10), learn_neutral=True) == "MID"
    assert gate.update(arc_face(arc=0.09)) == "MID"
    assert gate.update(arc_face(arc=0.06)) == "FLAT"
    assert gate.update(arc_face(arc=0.14)) == "CURVE"


def test_lower_lip_arc_is_normalized_by_mouth_width() -> None:
    gate = LowerLipArcGate()
    assert gate.update(arc_face(arc=0.10, mouth_width=0.20), learn_neutral=True) == "MID"
    assert gate.update(arc_face(arc=0.10, mouth_width=0.30)) == "MID"


def test_lower_lip_arc_neutral_learning_tracks_slow_change() -> None:
    gate = LowerLipArcGate(
        LowerLipArcConfig(baseline_alpha=1.0, median_window=1)
    )
    assert gate.update(arc_face(arc=0.10), learn_neutral=True) == "MID"
    assert gate.update(arc_face(arc=0.13), learn_neutral=True) == "MID"
    assert gate.update(arc_face(arc=0.13)) == "MID"


def test_startup_can_learn_neutral_from_mildly_high_press_face() -> None:
    assert should_learn_lower_lip_neutral(
        calibrated=False,
        raw_press=0.23,
        raw_smile=0.00,
        mouth_open=0.05,
    )
    assert not should_learn_lower_lip_neutral(
        calibrated=True,
        raw_press=0.23,
        raw_smile=0.00,
        mouth_open=0.05,
    )
    assert not should_learn_lower_lip_neutral(
        calibrated=False,
        raw_press=0.23,
        raw_smile=0.20,
        mouth_open=0.05,
    )


def test_lower_lip_arc_hysteresis_keeps_flat_near_entry_boundary() -> None:
    gate = LowerLipArcGate(LowerLipArcConfig(median_window=1))
    assert gate.update(arc_face(arc=0.10), learn_neutral=True) == "MID"
    assert gate.update(arc_face(arc=0.07)) == "FLAT"
    assert gate.update(arc_face(arc=0.085)) == "FLAT"
    assert gate.update(arc_face(arc=0.097)) == "FLAT"
    assert gate.update(arc_face(arc=0.099)) == "MID"


def test_strong_curve_compensates_weak_but_real_smile_score() -> None:
    assert compensated_smile_score(0.11, "CURVE", 1.459) == 0.50
    assert compensated_smile_score(0.60, "CURVE", 1.459) == 0.60


def test_smile_compensation_requires_both_geometry_and_raw_evidence() -> None:
    assert compensated_smile_score(0.07, "CURVE", 1.459) == 0.07
    assert compensated_smile_score(0.11, "MID", 1.459) == 0.11
    assert compensated_smile_score(0.11, "CURVE", 1.10) == 0.11
    # A slight upward head pose may suppress mouthSmile, but it is safe to
    # compensate only with bilateral raw evidence and an upward lip arc.
    assert compensated_smile_score(
        0.20, "MID", 1.08, upward_pitch=0.07
    ) == 0.50
    assert compensated_smile_score(
        0.20, "MID", 1.08, upward_pitch=0.02
    ) == 0.20
    assert compensated_smile_score(
        0.70, "FLAT", 1.08, upward_pitch=0.10
    ) == 0.70


def test_brief_smile_does_not_change_speed() -> None:
    detector = SmileSpeedDetector(
        SmileSpeedConfig(
            hold_seconds=0.40,
            stage_pause_seconds=0.0,
            release_confirm_seconds=0.0,
        )
    )
    detector.update(0.05, 0.05, 0.0)
    assert detector.update(0.70, 0.05, 0.1) is None
    assert detector.in_progress
    assert detector.update(0.10, 0.05, 0.3) is None
    assert not detector.in_progress


def test_closed_mouth_smile_changes_speed() -> None:
    detector = SmileSpeedDetector(
        SmileSpeedConfig(
            hold_seconds=0.30,
            stage_pause_seconds=0.0,
            release_confirm_seconds=0.0,
        )
    )
    detector.update(0.05, 0.05, 0.0)
    assert detector.update(0.70, 0.05, 0.1) is None
    assert detector.in_progress
    assert detector.update(0.70, 0.05, 0.41) is None
    assert detector.completed_circles(0.41) == 1
    assert detector.update(0.10, 0.05, 0.42) == 1
    assert not detector.in_progress


def test_smile_toggle_requires_relax_and_rejects_open_jaw() -> None:
    detector = SmileSpeedDetector(
        SmileSpeedConfig(
            hold_seconds=0.20,
            stage_pause_seconds=0.0,
            release_confirm_seconds=0.0,
        )
    )
    detector.update(0.05, 0.05, 0.0)
    detector.update(0.70, 0.05, 0.1)
    assert detector.update(0.70, 0.05, 0.31) is None
    assert detector.update(0.05, 0.05, 0.32) == 1
    detector.update(0.70, 0.05, 0.5)
    assert detector.update(0.70, 0.05, 0.8) is None
    detector.update(0.05, 0.05, 0.9)
    detector.update(0.70, 0.70, 1.0)
    assert detector.update(0.70, 0.70, 1.3) is None


def test_continued_smile_counts_complete_rings_until_release() -> None:
    detector = SmileSpeedDetector(
        SmileSpeedConfig(
            hold_seconds=0.30,
            stage_pause_seconds=0.0,
            release_confirm_seconds=0.0,
        )
    )
    detector.update(0.05, 0.05, 0.0)
    detector.update(0.70, 0.05, 0.10)
    assert detector.update(0.70, 0.05, 0.41) is None
    assert detector.completed_circles(0.41) == 1
    assert detector.update(0.70, 0.05, 0.81) is None
    assert detector.completed_circles(0.81) == 2
    assert detector.update(0.10, 0.05, 0.82) == 2


def test_smile_ring_progress_restarts_for_each_colour() -> None:
    detector = SmileSpeedDetector(
        SmileSpeedConfig(
            hold_seconds=0.40,
            stage_pause_seconds=0.0,
            release_confirm_seconds=0.0,
        )
    )
    detector.update(0.05, 0.05, 0.0)
    detector.update(0.70, 0.05, 0.10)
    assert 0.45 <= detector.progress(0.30) <= 0.55
    assert detector.progress(0.50) == 0.0
    assert 0.45 <= detector.progress(0.70) <= 0.55


def test_default_smile_ring_is_deliberately_slower() -> None:
    assert SmileSpeedConfig().hold_seconds == 0.85
    assert SmileSpeedConfig().stage_pause_seconds == 0.0
    assert SmileSpeedConfig().release_confirm_seconds == 0.28


def test_default_smile_starts_next_ring_without_a_blank_pause() -> None:
    detector = SmileSpeedDetector()
    detector.update(0.05, 0.05, 0.00)
    detector.update(0.70, 0.05, 0.10)
    # The first ring completes at 0.95. Immediately afterward it remains in
    # the completed stack while the second ring has already begun.
    assert detector.completed_circles(0.96) == 1
    assert 0.0 < detector.progress(0.96) < 0.05
    assert not detector.in_stage_pause(0.96)


def test_smile_release_requires_sustained_relaxation_and_freezes_progress() -> None:
    detector = SmileSpeedDetector(
        SmileSpeedConfig(
            hold_seconds=0.30,
            stage_pause_seconds=0.40,
            release_confirm_seconds=0.20,
        )
    )
    detector.update(0.05, 0.05, 0.00)
    detector.update(0.70, 0.05, 0.10)
    assert detector.completed_circles(0.41) == 1

    # A brief score collapse neither submits the first ring nor advances the
    # next one; continuing the smile keeps the gesture alive.
    assert detector.update(0.05, 0.05, 0.45) is None
    held_progress = detector.progress(0.45)
    assert detector.update(0.05, 0.05, 0.55) is None
    assert detector.progress(0.55) == held_progress
    assert detector.update(0.70, 0.05, 0.56) is None
    assert detector.in_progress

    # A real sustained relaxation commits exactly the already-completed ring.
    assert detector.update(0.05, 0.05, 0.60) is None
    assert detector.update(0.05, 0.05, 0.81) == 1
    assert not detector.in_progress


def test_smile_stage_pause_holds_completed_mode_before_next_ring() -> None:
    detector = SmileSpeedDetector(
        SmileSpeedConfig(
            hold_seconds=0.30,
            stage_pause_seconds=0.40,
            release_confirm_seconds=0.0,
        )
    )
    detector.update(0.05, 0.05, 0.0)
    detector.update(0.70, 0.05, 0.10)
    assert detector.completed_circles(0.41) == 1
    assert detector.in_stage_pause(0.41)
    assert detector.progress(0.60) == 0.0
    assert detector.completed_circles(0.60) == 1
    assert not detector.in_stage_pause(0.81)
    assert 0.0 < detector.progress(0.81) < 0.1


def test_smile_modes_form_a_modulo_three_cycle() -> None:
    assert cycled_control_mode("desktop", 1) == "keyboard"
    assert cycled_control_mode("desktop", 2) == "precision"
    assert cycled_control_mode("desktop", 3) == "desktop"
    assert cycled_control_mode("keyboard", 1) == "precision"
    assert cycled_control_mode("keyboard", 2) == "desktop"
    assert cycled_control_mode("precision", 1) == "desktop"
    assert cycled_control_mode("precision", 2) == "keyboard"


def test_mode_ring_stack_matches_progressive_mode_order() -> None:
    assert completed_mode_rings_before("keyboard") == 0
    assert completed_mode_rings_before("precision") == 1
    assert completed_mode_rings_before("desktop") == 2


def advance_wide_command(
    detector: WideMouthCommandDetector,
    start: float,
    end: float,
    *,
    ratio: float = 0.80,
    step: float = 0.05,
) -> str | None:
    event = None
    now = start
    while now <= end + 1e-9:
        event = detector.update(ratio, now)
        if event is not None:
            return event
        now += step
    return event


def test_wide_command_first_stage_commits_click_on_relax() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    detector.update(0.80, 0.10)
    assert advance_wide_command(detector, 0.15, 0.80) is None
    assert detector.update(0.05, 0.80) is None
    assert detector.update(0.05, 0.93) == "click"


def test_wide_command_early_opening_intent_does_not_lock_before_counting() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    assert detector.update(0.20, 0.10) is None
    assert detector.engaged
    assert not detector.in_progress
    assert not detector.motion_lock_active
    assert detector.click_progress(0.50) == 0.0


def test_wide_command_motion_lock_begins_only_with_real_progress() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    detector.update(0.20, 0.10)
    assert not detector.motion_lock_active
    detector.update(0.55, 0.20)
    assert detector.motion_lock_active


def test_wide_command_needs_less_opening_and_keeps_wide_hysteresis() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    detector.update(0.52, 0.10)
    assert detector.in_progress
    detector.update(0.18, 0.20)
    assert detector.in_progress
    detector.update(0.13, 0.30)
    assert detector.in_progress
    detector.update(0.13, 0.61)
    assert not detector.in_progress


def test_wide_command_early_intent_uses_release_hysteresis() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    detector.update(0.20, 0.10)
    detector.update(0.15, 0.20)
    assert detector.engaged
    detector.update(0.10, 0.30)
    assert not detector.engaged


def test_wide_command_second_stage_commits_only_double_on_relax() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    detector.update(0.80, 0.10)
    assert advance_wide_command(detector, 0.15, 2.05) is None
    assert detector.update(0.05, 2.10) is None
    assert detector.update(0.05, 2.23) == "double_click"


def test_wide_command_third_stage_starts_drag_without_prior_clicks() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    detector.update(0.80, 0.10)
    assert advance_wide_command(detector, 0.15, 3.30) is None
    assert detector.update(0.05, 3.35) is None
    assert detector.update(0.05, 3.48) == "drag_start"
    assert detector.dragging
    assert not detector.in_progress
    assert not detector.motion_lock_active


def test_wide_command_pauses_between_completed_stages() -> None:
    detector = WideMouthCommandDetector(
        WideMouthCommandConfig(
            click_hold_seconds=0.30,
            double_hold_seconds=0.60,
            drag_hold_seconds=0.90,
            stage_pause_seconds=0.40,
        )
    )
    detector.update(0.05, 0.0)
    detector.update(0.80, 0.10)
    advance_wide_command(detector, 0.15, 0.45)
    assert detector.click_progress(0.45) == 1.0
    assert detector.double_progress(0.65) == 0.0
    advance_wide_command(detector, 0.50, 0.85)
    assert detector.double_progress(0.85) > 0.0


def test_default_wide_command_uses_short_reaction_pause() -> None:
    assert WideMouthCommandConfig().stage_pause_seconds == 0.15


def test_wide_command_closing_motion_stops_late_stage_advance() -> None:
    detector = WideMouthCommandDetector(
        WideMouthCommandConfig(stage_pause_seconds=0.0)
    )
    detector.update(0.05, 0.0)
    detector.update(0.80, 0.10)
    advance_wide_command(detector, 0.15, 0.95)
    before = detector.double_progress(0.95)
    assert before > 0.0
    detector.update(0.30, 1.00)
    detector.update(0.25, 1.10)
    assert detector.double_progress(1.10) == before


def test_wide_command_one_fresh_stage_stops_active_drag() -> None:
    detector = WideMouthCommandDetector(
        WideMouthCommandConfig(drag_hold_seconds=0.80, stage_pause_seconds=0.0)
    )
    detector.update(0.05, 0.00)
    detector.update(0.80, 0.10)
    assert advance_wide_command(detector, 0.15, 0.95) is None
    assert detector.update(0.05, 1.00) is None
    assert detector.update(0.05, 1.13) == "drag_start"
    assert detector.dragging and detector.armed
    detector.update(0.80, 1.20)
    assert advance_wide_command(detector, 1.25, 1.90) is None
    assert detector.update(0.05, 1.95) is None
    assert detector.update(0.05, 2.08) == "drag_stop"
    assert not detector.dragging


def test_wide_command_face_loss_requests_safe_drag_release() -> None:
    detector = WideMouthCommandDetector(
        WideMouthCommandConfig(drag_hold_seconds=0.80, stage_pause_seconds=0.0)
    )
    detector.update(0.05, 0.00)
    detector.update(0.80, 0.10)
    assert advance_wide_command(detector, 0.15, 0.95) is None
    assert detector.update(0.05, 1.00) is None
    assert detector.update(0.05, 1.13) == "drag_start"
    assert detector.update(0.80, 1.20, face_valid=False) == "drag_stop"
    assert not detector.dragging


def test_wide_command_dropped_frames_do_not_jump_progress() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    detector.update(0.80, 0.10)
    # A full second with no verified frame contributes only the configured
    # safety cap, not a completed click ring.
    assert detector.update(0.80, 1.10) is None
    assert 0.0 < detector.click_progress(1.10) < 0.25
    assert detector.double_progress(1.10) == 0.0


def test_wide_command_release_debounces_then_clears_all_progress() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    detector.update(0.80, 0.10)
    advance_wide_command(detector, 0.15, 0.50)
    assert detector.click_progress(0.50) > 0.0
    assert detector.update(0.05, 0.51) is None
    assert detector.click_progress(0.51) > 0.0
    assert detector.update(0.05, 0.82) == "cancel"
    assert detector.click_progress(0.82) == 0.0
    assert detector.double_progress(0.82) == 0.0
    assert detector.drag_progress(0.82) == 0.0


def test_wide_command_incomplete_ring_tolerates_quarter_second_dropout() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    detector.update(0.80, 0.10)
    advance_wide_command(detector, 0.15, 0.45)
    before = detector.click_progress(0.45)
    assert detector.update(0.05, 0.46) is None
    assert detector.update(0.05, 0.70) is None
    assert detector.in_progress
    assert detector.click_progress(0.70) == before
    assert detector.update(0.80, 0.72) is None
    assert detector.in_progress


def test_wide_command_completed_ring_keeps_fast_release_commit() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    detector.update(0.80, 0.10)
    assert advance_wide_command(detector, 0.15, 0.80) is None
    assert detector.click_progress(0.80) == 1.0
    assert detector.update(0.05, 0.81) is None
    assert detector.update(0.05, 0.94) == "click"


def test_wide_command_one_low_frame_does_not_flash_or_cancel_ring() -> None:
    detector = WideMouthCommandDetector()
    detector.update(0.05, 0.00)
    detector.update(0.80, 0.10)
    advance_wide_command(detector, 0.15, 0.45)
    before = detector.click_progress(0.45)
    assert detector.update(0.05, 0.46) is None
    assert detector.in_progress
    assert detector.click_progress(0.46) == before
    assert detector.update(0.80, 0.50) is None
    assert detector.in_progress
    assert detector.click_progress(0.50) >= before


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
