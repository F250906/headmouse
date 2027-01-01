"""摄像头管理：优先共享后端、被占用时重试、按需释放。

Windows 现实：多数 UVC 摄像头同一时刻只能被一个进程占用。
所以这里的策略不是"求用户关掉别的软件"，而是：
1. 优先 MediaFoundation（共享能力比 DirectShow 好）
2. 占用时按退避重试，期间如实上报状态
3. 提供 release()，空闲时把设备让给别人
4. 支持视频文件作为降级源，保证演示不翻车
"""

from __future__ import annotations

import time
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

import cv2

# Chromium/Edge 本身会大量使用 MediaFoundation。本机实测在浏览器
# 页面活跃时 MSMF cap.read() 会阻塞 2--3 秒，而设备并未掉线。
# 正常桌面完整性下 DirectShow 已可用，因此优先走独立的 DShow 通道。
BACKENDS = [
    (cv2.CAP_DSHOW, "DirectShow"),
    (cv2.CAP_MSMF, "MediaFoundation"),
    (cv2.CAP_ANY, "Default"),
]


class CameraState(str, Enum):
    IDLE = "idle"
    OPENING = "opening"
    READY = "ready"
    BUSY = "busy"          # 被别的程序占着
    MISSING = "missing"    # 系统里没有摄像头
    ERROR = "error"


@dataclass
class CameraStatus:
    state: CameraState = CameraState.IDLE
    message: str = ""
    index: int = -1
    backend: str = ""
    width: int = 0
    height: int = 0


class CameraManager:
    def __init__(
        self,
        max_index: int = 2,
        retries: int = 3,
        on_status: Callable[[CameraStatus], None] | None = None,
    ) -> None:
        self.max_index = max_index
        self.retries = retries
        self.on_status = on_status
        self.status = CameraStatus()
        self.cap: cv2.VideoCapture | None = None
        self._reader: _LatestFrameReader | None = None

    # ---------- 状态 ----------
    def _set(self, state: CameraState, msg: str, **kw) -> None:
        self.status = CameraStatus(state=state, message=msg, **{
            k: v for k, v in kw.items() if k in {"index", "backend", "width", "height"}
        })
        if self.on_status:
            self.on_status(self.status)

    # ---------- 打开 ----------
    def _try_open(self) -> bool:
        for index in range(self.max_index + 1):
            for backend, name in BACKENDS:
                cap = cv2.VideoCapture(index, backend)
                if not cap.isOpened():
                    cap.release()
                    continue
                # 尽量在第一次 read 前完成协商，避免默认高分辨率管线已
                # 经启动后再重建。不强制 FOURCC，兼容只提供 YUY2 的摄像头。
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                cap.set(cv2.CAP_PROP_FPS, 30)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                ok, frame = cap.read()
                if not ok or frame is None:
                    cap.release()
                    continue
                h, w = frame.shape[:2]
                self.cap = cap
                self._reader = _LatestFrameReader(cap)
                self._reader.start()
                self._set(CameraState.READY, f"设备 {index} · {name}", index=index,
                          backend=name, width=w, height=h)
                return True
        return False

    def open(self, wait_seconds: float = 0.0) -> bool:
        """打开摄像头；wait_seconds > 0 时在被占用的情况下重试。"""
        self._set(CameraState.OPENING, "正在打开摄像头…")
        deadline = time.time() + max(0.0, wait_seconds)
        attempt = 0
        while True:
            if self._try_open():
                return True
            attempt += 1
            if time.time() >= deadline or attempt > self.retries:
                self._set(CameraState.BUSY, "摄像头被占用或不可用")
                return False
            self._set(CameraState.BUSY, f"摄像头被占用，{attempt}/{self.retries} 次重试…")
            time.sleep(1.5)

    # ---------- 读帧 ----------
    def read(self):
        if self.cap is None or self._reader is None:
            return None
        return self._reader.take_latest()

    @property
    def frame_age(self) -> float:
        """距离最近一次成功取帧的秒数。"""
        if self._reader is None:
            return float("inf")
        return self._reader.frame_age

    @property
    def last_read_ms(self) -> float:
        if self._reader is None:
            return 0.0
        return self._reader.last_read_ms

    # ---------- 释放 ----------
    def release(self) -> None:
        if self._reader is not None:
            self._reader.stop()
            self._reader = None
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        self._set(CameraState.IDLE, "已释放摄像头")


class _LatestFrameReader:
    """在独立线程里承担可能阻塞的 VideoCapture.read。

    主控制循环只取“最新且尚未消费”的一帧，不排队旧帧。这保证
    浏览器抢占媒体管线时，OpenCV 窗口、HUD 和退出操作不再被
    cap.read() 一起锁住。
    """

    def __init__(self, cap: cv2.VideoCapture) -> None:
        self._cap = cap
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._frame = None
        self._sequence = 0
        self._consumed_sequence = 0
        self._last_frame_at = 0.0
        self._last_read_ms = 0.0

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run,
            name="camera-latest-frame",
            daemon=True,
        )
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            started = time.perf_counter()
            ok, frame = self._cap.read()
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            with self._lock:
                self._last_read_ms = elapsed_ms
                if ok and frame is not None:
                    self._frame = frame
                    self._sequence += 1
                    self._last_frame_at = time.monotonic()
            if not ok or frame is None:
                self._stop.wait(0.01)

    def take_latest(self):
        with self._lock:
            if self._sequence == self._consumed_sequence:
                return None
            self._consumed_sequence = self._sequence
            return self._frame

    @property
    def frame_age(self) -> float:
        with self._lock:
            captured_at = self._last_frame_at
        if captured_at <= 0.0:
            return float("inf")
        return max(0.0, time.monotonic() - captured_at)

    @property
    def last_read_ms(self) -> float:
        with self._lock:
            return self._last_read_ms

    def stop(self) -> None:
        self._stop.set()
        # release() 通常会让阻塞的 read 返回；这里不无限等待驱动。
        try:
            self._cap.release()
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=0.5)


def open_video(path: str) -> cv2.VideoCapture:
    """降级源：用视频文件跑，演示/测试不依赖摄像头。"""
    return cv2.VideoCapture(path)
