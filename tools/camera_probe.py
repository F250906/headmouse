"""摄像头探测：列出能用的设备与后端，帮助排查"打不开摄像头"。"""

from __future__ import annotations

import sys

import cv2

BACKENDS = [
    (cv2.CAP_MSMF, "MediaFoundation"),
    (cv2.CAP_DSHOW, "DirectShow"),
    (cv2.CAP_ANY, "Default"),
]


def probe(max_index: int = 5):
    found = []
    for index in range(max_index + 1):
        for backend, name in BACKENDS:
            cap = cv2.VideoCapture(index, backend)
            if not cap.isOpened():
                cap.release()
                continue
            ok, frame = cap.read()
            if ok and frame is not None:
                h, w = frame.shape[:2]
                found.append((index, name, w, h))
            cap.release()
    return found


def main() -> int:
    print("正在探测摄像头（0-5 号 × 3 种后端），可能要几秒……\n")
    found = probe()
    if not found:
        print("没有找到任何可用摄像头。")
        print("排查顺序：")
        print("  1. 设置 → 隐私和安全性 → 相机 → 打开「允许桌面应用访问相机」")
        print("  2. 关掉正在用摄像头的通话/会议（临时）")
        print("  3. 笔记本检查摄像头物理开关或 Fn 快捷键")
        print("  4. 设备管理器 → 相机，看有没有黄色感叹号")
        return 1

    seen = set()
    for index, name, w, h in found:
        flag = "（可用）" if index not in seen else ""
        seen.add(index)
        print(f"设备 {index}: {name:<16} {w}x{h} {flag}")
    print(f"\n共 {len(seen)} 个设备可用。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
