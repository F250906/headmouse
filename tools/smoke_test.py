"""最小验证：加载三个 MediaPipe 模型，跑一张空白图，确认管线可用。

用法：
    python tools/smoke_test.py            # 空白图（无需摄像头）
    python tools/smoke_test.py --camera   # 打开摄像头实时画关键点（需本机）
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models"

import mediapipe as mp
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision


def build_pose() -> vision.PoseLandmarker:
    opts = vision.PoseLandmarkerOptions(
        base_options=mp_python.BaseOptions(model_asset_buffer=(MODELS / "pose_landmarker_lite.task").read_bytes()),
        running_mode=vision.RunningMode.IMAGE,
        num_poses=1,
    )
    return vision.PoseLandmarker.create_from_options(opts)


def build_hands() -> vision.HandLandmarker:
    opts = vision.HandLandmarkerOptions(
        base_options=mp_python.BaseOptions(model_asset_buffer=(MODELS / "hand_landmarker.task").read_bytes()),
        running_mode=vision.RunningMode.IMAGE,
        num_hands=1,
    )
    return vision.HandLandmarker.create_from_options(opts)


def build_face() -> vision.FaceLandmarker:
    opts = vision.FaceLandmarkerOptions(
        base_options=mp_python.BaseOptions(model_asset_buffer=(MODELS / "face_landmarker.task").read_bytes()),
        running_mode=vision.RunningMode.IMAGE,
        num_faces=1,
    )
    return vision.FaceLandmarker.create_from_options(opts)


def to_mp_image(bgr: np.ndarray) -> mp.Image:
    rgb = bgr[:, :, ::-1].copy()
    return mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))


def run_blank() -> int:
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    img = to_mp_image(frame)
    pose, hands, face = build_pose(), build_hands(), build_face()
    print("pose landmarks :", len(pose.detect(img).pose_landmarks))
    print("hand landmarks :", len(hands.detect(img).hand_landmarks))
    print("face landmarks :", len(face.detect(img).face_landmarks))
    print("OK：三个模型都能加载并推理（空白图检测数为 0 属正常）")
    return 0


def run_camera() -> int:
    import cv2

    pose, hands, face = build_pose(), build_hands(), build_face()
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("打不开摄像头（被占用或没有权限）", file=sys.stderr)
        return 1
    print("按 q 退出")
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        img = to_mp_image(frame)
        h, w = frame.shape[:2]

        for res, color in (
            (pose.detect(img).pose_landmarks, (0, 255, 0)),
            (hands.detect(img).hand_landmarks, (255, 128, 0)),
            (face.detect(img).face_landmarks, (0, 200, 255)),
        ):
            for item in res:
                for lm in item:
                    cv2.circle(frame, (int(lm.x * w), int(lm.y * h)), 2, color, -1)

        cv2.imshow("头控鼠标 · 摄像头测试", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break
    cap.release()
    cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--camera", action="store_true")
    args = parser.parse_args()
    sys.exit(run_camera() if args.camera else run_blank())
