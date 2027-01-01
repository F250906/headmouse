"""头部姿态估计：把人脸关键点转成"头偏了多少"。

不依赖 3D 解算，用比例法，稳定且对关键点抖动不敏感：
- yaw   = 鼻尖相对两眼中点的水平偏移 / 脸宽
- pitch = 鼻尖相对两侧脸颊中点的垂直偏移 / 脸宽

pitch 不使用下巴关键点，因为张嘴会拉动下巴并造成光标纵向漂移。
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable, Protocol

import numpy as np


class LandmarkLike(Protocol):
    x: float
    y: float


# MediaPipe FaceMesh 关键点索引
NOSE_TIP = 1
EYE_LEFT = 33
EYE_RIGHT = 263
FACE_LEFT = 234
FACE_RIGHT = 454
FOREHEAD = 10
CHIN = 152

# Deliberately exclude the lips, jaw and cheeks.  These points are intended to
# behave as one rigid patch while the user smiles, presses or opens the mouth.
UPPER_FACE_RIGID_LANDMARKS = (
    10, 151,  # upper/central forehead
    67, 103, 109,  # left forehead
    297, 332, 338,  # right forehead
    127, 356,  # temples
    168, 6, 197,  # nose bridge
)


@dataclass(frozen=True)
class HeadPose:
    yaw: float      # 左右偏移，正=向右
    pitch: float    # 上下偏移，正=向下
    roll: float     # 歪头，正=左耳靠近肩膀
    face_w: float   # 归一化脸宽，用于可靠性判断
    valid: bool


class HeadPoseContinuityGate:
    """Reject isolated fitted-pose jumps around tracking loss.

    Face width alone is not a sufficient validity signal: immediately before
    or after an occlusion MediaPipe can still return a full-size face whose
    fitted rotation belongs to a bad solution. Those one-frame solutions used
    to fling the cursor to an edge before the ordinary face-loss freeze ran.
    """

    def __init__(
        self,
        *,
        max_yaw_jump: float = 0.18,
        max_pitch_jump: float = 0.18,
        reacquire_seconds: float = 0.18,
        candidate_spread: float = 0.045,
    ) -> None:
        self.max_yaw_jump = max(0.01, float(max_yaw_jump))
        self.max_pitch_jump = max(0.01, float(max_pitch_jump))
        self.reacquire_seconds = max(0.0, float(reacquire_seconds))
        self.candidate_spread = max(0.005, float(candidate_spread))
        self._accepted: HeadPose | None = None
        self._candidate: HeadPose | None = None
        self._candidate_since: float | None = None

    def reset(self) -> None:
        self._accepted = None
        self._candidate = None
        self._candidate_since = None

    def _invalid(self, pose: HeadPose) -> HeadPose:
        anchor = self._accepted or pose
        return HeadPose(
            anchor.yaw,
            anchor.pitch,
            anchor.roll,
            pose.face_w,
            False,
        )

    def update(self, pose: HeadPose, now: float) -> HeadPose:
        if not pose.valid:
            self._candidate = None
            self._candidate_since = None
            return self._invalid(pose)
        if self._accepted is None:
            self._accepted = pose
            return pose

        plausible = (
            abs(pose.yaw - self._accepted.yaw) <= self.max_yaw_jump
            and abs(pose.pitch - self._accepted.pitch) <= self.max_pitch_jump
        )
        if plausible:
            self._accepted = pose
            self._candidate = None
            self._candidate_since = None
            return pose

        candidate_stable = (
            self._candidate is not None
            and abs(pose.yaw - self._candidate.yaw) <= self.candidate_spread
            and abs(pose.pitch - self._candidate.pitch) <= self.candidate_spread
        )
        if not candidate_stable:
            self._candidate = pose
            self._candidate_since = float(now)
            return self._invalid(pose)

        if (
            self._candidate_since is not None
            and float(now) - self._candidate_since >= self.reacquire_seconds
        ):
            self._accepted = pose
            self._candidate = None
            self._candidate_since = None
            return pose
        return self._invalid(pose)


def face_resume_delay(
    missing_seconds: float,
    *,
    long_gap_seconds: float = 0.15,
    warmup_seconds: float = 0.25,
) -> float:
    """Warm up only after a real face-loss gap, not a dropped detection frame."""
    if missing_seconds < max(0.0, long_gap_seconds):
        return 0.0
    return max(0.0, warmup_seconds)


class HeadTracker:
    """带平滑的头部姿态跟踪。"""

    def __init__(self, smoothing: float = 0.35) -> None:
        self.smoothing = max(0.0, min(1.0, smoothing))
        self._yaw = 0.0
        self._pitch = 0.0
        self._roll = 0.0

    @staticmethod
    def _dist(a: LandmarkLike, b: LandmarkLike) -> float:
        return ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5

    def update(self, landmarks: Iterable[LandmarkLike] | None) -> HeadPose:
        pts = list(landmarks or [])
        if len(pts) < 468:
            return HeadPose(self._yaw, self._pitch, self._roll, 0.0, False)

        nose = pts[NOSE_TIP]
        eye_mid_x = (pts[EYE_LEFT].x + pts[EYE_RIGHT].x) / 2
        face_w = max(self._dist(pts[FACE_LEFT], pts[FACE_RIGHT]), 1e-6)
        cheek_mid_y = (pts[FACE_LEFT].y + pts[FACE_RIGHT].y) / 2

        raw_yaw = (nose.x - eye_mid_x) / face_w
        raw_pitch = (nose.y - cheek_mid_y) / face_w
        raw_roll = (pts[EYE_LEFT].y - pts[EYE_RIGHT].y) / face_w

        a = self.smoothing
        self._yaw += (raw_yaw - self._yaw) * a
        self._pitch += (raw_pitch - self._pitch) * a
        self._roll += (raw_roll - self._roll) * a

        # 脸太小说明人太远，数据不可靠
        valid = face_w > 0.08
        return HeadPose(self._yaw, self._pitch, self._roll, face_w, valid)


class _OneEuroAxis:
    """Low jitter while stationary, low latency during deliberate movement."""

    def __init__(self, min_cutoff: float = 0.5, beta: float = 4.0) -> None:
        self.min_cutoff = min_cutoff
        self.beta = beta
        self._value: float | None = None
        self._derivative = 0.0
        self._time: float | None = None

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2.0 * math.pi * max(cutoff, 1e-6))
        return 1.0 / (1.0 + tau / max(dt, 1e-6))

    def update(self, value: float, now: float) -> float:
        if self._value is None or self._time is None:
            self._value = value
            self._time = now
            return value

        dt = max(1.0 / 240.0, min(0.1, now - self._time))
        raw_derivative = (value - self._value) / dt
        derivative_alpha = self._alpha(1.0, dt)
        self._derivative += (raw_derivative - self._derivative) * derivative_alpha
        cutoff = self.min_cutoff + self.beta * abs(self._derivative)
        self._value += (value - self._value) * self._alpha(cutoff, dt)
        self._time = now
        return self._value


class MatrixHeadTracker:
    """Estimate rotation from MediaPipe's fitted 3-D face transformation matrix."""

    def __init__(self) -> None:
        self._yaw = _OneEuroAxis()
        self._pitch = _OneEuroAxis()
        self._roll = _OneEuroAxis()

    def update(self, matrix, face_w: float, now: float) -> HeadPose:
        if matrix is None or getattr(matrix, "shape", (0, 0)) < (3, 3):
            return HeadPose(0.0, 0.0, 0.0, face_w, False)

        # Euler angles for R = Rz(roll) * Ry(yaw) * Rx(pitch).
        r20 = max(-1.0, min(1.0, float(matrix[2, 0])))
        raw_yaw = math.asin(-r20)
        raw_pitch = math.atan2(float(matrix[2, 1]), float(matrix[2, 2]))
        raw_roll = math.atan2(float(matrix[1, 0]), float(matrix[0, 0]))
        return HeadPose(
            yaw=self._yaw.update(raw_yaw, now),
            pitch=self._pitch.update(raw_pitch, now),
            roll=self._roll.update(raw_roll, now),
            face_w=face_w,
            valid=face_w > 0.08,
        )


class UpperFaceRigidTracker:
    """Experimental expression-resistant pose from a rigid upper-face patch.

    This tracker is intentionally independent from MediaPipe's fitted whole-
    face matrix.  It aligns the current upper-face landmarks to a calibrated
    reference with Kabsch rigid registration.  Translation and uniform scale
    are removed before fitting, so facial expressions below the nose cannot
    directly pull the estimate around.

    It is currently suitable for shadow diagnostics; callers can compare it
    with the production matrix pose before allowing it to control the cursor.
    """

    def __init__(self) -> None:
        self._reference: np.ndarray | None = None
        self._yaw = _OneEuroAxis(min_cutoff=0.45, beta=3.0)
        self._pitch = _OneEuroAxis(min_cutoff=0.45, beta=3.0)
        self._roll = _OneEuroAxis(min_cutoff=0.45, beta=3.0)

    @staticmethod
    def _points(
        landmarks: Iterable[LandmarkLike] | None,
        image_aspect: float,
    ) -> tuple[np.ndarray | None, float]:
        pts = list(landmarks or [])
        if len(pts) < 468:
            return None, 0.0
        aspect = max(0.25, min(4.0, float(image_aspect)))
        selected = np.asarray(
            [
                (
                    float(pts[index].x),
                    float(pts[index].y) * aspect,
                    float(getattr(pts[index], "z", 0.0)),
                )
                for index in UPPER_FACE_RIGID_LANDMARKS
            ],
            dtype=np.float64,
        )
        face_w = math.hypot(
            float(pts[127].x) - float(pts[356].x),
            (float(pts[127].y) - float(pts[356].y)) * aspect,
        )
        selected -= np.mean(selected, axis=0, keepdims=True)
        scale = float(np.sqrt(np.mean(np.sum(selected * selected, axis=1))))
        if not np.isfinite(selected).all() or scale < 1e-6:
            return None, face_w
        return selected / scale, face_w

    def calibrate(
        self,
        landmarks: Iterable[LandmarkLike] | None,
        *,
        image_aspect: float = 1.0,
    ) -> bool:
        points, _ = self._points(landmarks, image_aspect)
        if points is None:
            return False
        self._reference = points
        self._yaw = _OneEuroAxis(min_cutoff=0.45, beta=3.0)
        self._pitch = _OneEuroAxis(min_cutoff=0.45, beta=3.0)
        self._roll = _OneEuroAxis(min_cutoff=0.45, beta=3.0)
        return True

    def update(
        self,
        landmarks: Iterable[LandmarkLike] | None,
        now: float,
        *,
        image_aspect: float = 1.0,
    ) -> HeadPose:
        current, face_w = self._points(landmarks, image_aspect)
        if current is None:
            return HeadPose(0.0, 0.0, 0.0, face_w, False)
        if self._reference is None:
            self._reference = current
            return HeadPose(0.0, 0.0, 0.0, face_w, face_w > 0.08)

        covariance = self._reference.T @ current
        try:
            u, _, vt = np.linalg.svd(covariance)
        except np.linalg.LinAlgError:
            return HeadPose(0.0, 0.0, 0.0, face_w, False)
        rotation = vt.T @ u.T
        if np.linalg.det(rotation) < 0.0:
            vt[-1, :] *= -1.0
            rotation = vt.T @ u.T

        r20 = max(-1.0, min(1.0, float(rotation[2, 0])))
        raw_yaw = math.asin(-r20)
        raw_pitch = math.atan2(float(rotation[2, 1]), float(rotation[2, 2]))
        raw_roll = math.atan2(float(rotation[1, 0]), float(rotation[0, 0]))
        return HeadPose(
            yaw=self._yaw.update(raw_yaw, now),
            pitch=self._pitch.update(raw_pitch, now),
            roll=self._roll.update(raw_roll, now),
            face_w=face_w,
            valid=face_w > 0.08,
        )


class UpperFacePoseBridge:
    """Continuously hand pointer pose to the upper-face estimator and back.

    The upper-face tracker is calibrated as a relative pose, while the normal
    MediaPipe matrix pose is absolute. On expression entry we pin the upper-
    face pose to the current matrix pose and use only its subsequent rigid
    movement. Short cross-fades avoid a visible jump at either edge.
    """

    def __init__(
        self,
        *,
        enter_seconds: float = 0.10,
        exit_seconds: float = 0.16,
    ) -> None:
        self.enter_seconds = max(0.0, float(enter_seconds))
        self.exit_seconds = max(0.0, float(exit_seconds))
        self._active = False
        self._blend = 0.0
        self._last_time: float | None = None
        self._anchor_matrix_yaw = 0.0
        self._anchor_matrix_pitch = 0.0
        self._anchor_upper_yaw = 0.0
        self._anchor_upper_pitch = 0.0
        self._exit_yaw_offset = 0.0
        self._exit_pitch_offset = 0.0
        self._last_output: HeadPose | None = None

    @property
    def active(self) -> bool:
        return self._active or self._blend > 0.0

    def reset(self) -> None:
        self._active = False
        self._blend = 0.0
        self._last_time = None
        self._exit_yaw_offset = 0.0
        self._exit_pitch_offset = 0.0
        self._last_output = None

    @staticmethod
    def _step(value: float, target: float, amount: float) -> float:
        if target > value:
            return min(target, value + max(0.0, amount))
        return max(target, value - max(0.0, amount))

    def update(
        self,
        matrix_pose: HeadPose,
        upper_pose: HeadPose,
        *,
        expression_active: bool,
        now: float,
    ) -> HeadPose:
        if not matrix_pose.valid:
            self.reset()
            return matrix_pose

        requested = bool(expression_active and upper_pose.valid)
        dt = (
            1.0 / 60.0
            if self._last_time is None
            else max(1.0 / 240.0, min(0.10, now - self._last_time))
        )
        self._last_time = now

        just_exited = False
        if requested and not self._active:
            resuming_exit = self._blend > 0.0 and self._last_output is not None
            anchor = self._last_output if resuming_exit else matrix_pose
            self._anchor_matrix_yaw = anchor.yaw
            self._anchor_matrix_pitch = anchor.pitch
            self._anchor_upper_yaw = upper_pose.yaw
            self._anchor_upper_pitch = upper_pose.pitch
            self._blend = 1.0 if resuming_exit else 0.0
        elif not requested and self._active:
            last = self._last_output or matrix_pose
            self._exit_yaw_offset = last.yaw - matrix_pose.yaw
            self._exit_pitch_offset = last.pitch - matrix_pose.pitch
            self._blend = 1.0
            just_exited = True
        self._active = requested

        if requested:
            self._blend = self._step(
                self._blend,
                1.0,
                1.0 if self.enter_seconds <= 0.0 else dt / self.enter_seconds,
            )
            # Kabsch's yaw convention is opposite to MediaPipe's matrix yaw.
            upper_yaw = self._anchor_matrix_yaw - (
                upper_pose.yaw - self._anchor_upper_yaw
            )
            upper_pitch = self._anchor_matrix_pitch + (
                upper_pose.pitch - self._anchor_upper_pitch
            )
            yaw = matrix_pose.yaw + (upper_yaw - matrix_pose.yaw) * self._blend
            pitch = matrix_pose.pitch + (
                upper_pitch - matrix_pose.pitch
            ) * self._blend
        else:
            self._blend = self._step(
                self._blend,
                0.0,
                0.0
                if just_exited
                else 1.0
                if self.exit_seconds <= 0.0
                else dt / self.exit_seconds,
            )
            yaw = matrix_pose.yaw + self._exit_yaw_offset * self._blend
            pitch = matrix_pose.pitch + self._exit_pitch_offset * self._blend

        output = HeadPose(
            yaw=yaw,
            pitch=pitch,
            roll=matrix_pose.roll,
            face_w=matrix_pose.face_w,
            valid=True,
        )
        self._last_output = output
        return output
