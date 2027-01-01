"""下载 MediaPipe Tasks 模型到 models/ 目录。"""

from pathlib import Path
from urllib.request import Request, urlopen

MODELS = {
    "pose_landmarker_lite.task": (
        "https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
        "pose_landmarker_lite/float16/latest/pose_landmarker_lite.task"
    ),
    "hand_landmarker.task": (
        "https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
        "hand_landmarker/float16/latest/hand_landmarker.task"
    ),
    "face_landmarker.task": (
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
        "face_landmarker/float16/latest/face_landmarker.task"
    ),
}


def main() -> None:
    out_dir = Path(__file__).resolve().parents[1] / "models"
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, url in MODELS.items():
        target = out_dir / name
        if target.exists() and target.stat().st_size > 1_000_000:
            print(f"[skip] {name} 已存在 ({target.stat().st_size // 1024} KB)")
            continue
        print(f"[get ] {name} ...", flush=True)
        req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=120) as resp:
            data = resp.read()
        target.write_bytes(data)
        print(f"[ok  ] {name} {len(data) // 1024} KB")


if __name__ == "__main__":
    main()
