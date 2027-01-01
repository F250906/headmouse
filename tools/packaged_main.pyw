"""Single executable entry point for the distributable Windows build."""

from __future__ import annotations

import multiprocessing
import json
import sys
import traceback
from pathlib import Path

from tools import desktop_head_demo, desktop_main


def _self_test(result_path: str) -> int:
    """Exercise packaged resources and the MediaPipe model without a camera."""
    result = {"ok": False}
    try:
        root = Path(getattr(sys, "_MEIPASS"))
        model = root / "models" / "face_landmarker.task"
        logo = root / "assets" / "handsfree-winged.png"
        guide = root / "docs" / "USER_GUIDE.md"

        import cv2
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision
        from PIL import Image
        from app.ui import main_window  # noqa: F401
        from tools import head_demo  # noqa: F401

        with Image.open(logo) as image:
            image.verify()
        options = vision.FaceLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_buffer=model.read_bytes()),
            running_mode=vision.RunningMode.IMAGE,
            output_face_blendshapes=True,
            output_facial_transformation_matrixes=True,
            num_faces=1,
        )
        detector = vision.FaceLandmarker.create_from_options(options)
        detector.close()
        result.update(
            ok=True,
            opencv=cv2.__version__,
            mediapipe=mp.__version__,
            model_bytes=model.stat().st_size,
            guide_bytes=guide.stat().st_size,
            control_module=True,
        )
    except BaseException:
        result["error"] = traceback.format_exc()
    Path(result_path).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0 if result["ok"] else 1


def run() -> int:
    multiprocessing.freeze_support()
    if "--self-test" in sys.argv[1:]:
        index = sys.argv.index("--self-test")
        if index + 1 >= len(sys.argv):
            return 2
        return _self_test(sys.argv[index + 1])
    if "--control" in sys.argv[1:]:
        return int(desktop_head_demo.run())
    return int(desktop_main.run())


if __name__ == "__main__":
    raise SystemExit(run())
