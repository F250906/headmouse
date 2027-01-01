"""Headless checks for the camera preview skin."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.control.camera_skin import CameraSkin, alpha_blit  # noqa: E402


def test_alpha_blit_clips_at_frame_edges() -> None:
    frame = np.zeros((10, 10, 3), dtype=np.uint8)
    image = np.zeros((6, 6, 4), dtype=np.uint8)
    image[:, :, :3] = (10, 20, 30)
    image[:, :, 3] = 255
    alpha_blit(frame, image, -3, -2)
    assert tuple(frame[0, 0]) == (10, 20, 30)
    assert tuple(frame[4, 4]) == (0, 0, 0)


def test_camera_skin_keeps_video_center_and_draws_external_chrome() -> None:
    frame = np.full((480, 640, 3), 120, dtype=np.uint8)
    original_center = frame[240, 320].copy()
    skin = CameraSkin(ROOT / "assets" / "handsfree-winged.png")
    output = skin.compose(
        frame,
        status="追踪正常",
        status_kind="ok",
        speed="快速",
        click_mode="日常操作",
    )
    expected_w, expected_h = skin.output_size(640, 480)
    assert output.shape == (expected_h, expected_w, 3)
    assert np.array_equal(
        output[skin.header_height + 240, skin.side_width + 320],
        original_center,
    )
    assert np.array_equal(frame[240, 320], original_center)
    assert not np.array_equal(output[10, 10], np.array([120, 120, 120]))
    assert not np.array_equal(output[-2, 10], np.array([120, 120, 120]))


def test_camera_skin_hit_areas_keep_caption_away_from_buttons() -> None:
    skin = CameraSkin()
    width, height = skin.output_size(640, 480)
    assert skin.hit_test(100, 20, width, height) == "caption"
    assert skin.hit_test(width - 70, 20, width, height) == "minimize"
    assert skin.hit_test(width - 20, 20, width, height) == "close"
    assert skin.hit_test(width - 20, 100, width, height) == "client"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
