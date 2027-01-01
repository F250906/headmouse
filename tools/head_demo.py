"""头部控制演示：摄像头 → 头部姿态 → 光标。

用法：
    python tools/head_demo.py                # 打开摄像头（被占用时自动重试）
    python tools/head_demo.py --move         # 同时移动系统鼠标
    python tools/head_demo.py --video a.mp4  # 用视频文件代替摄像头（演示兜底）

按键：
    c  校准（把当前头位设为屏幕中心）
    q  退出
"""

from __future__ import annotations

import argparse
import ctypes
import sys
import threading
import time
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cv2
import mediapipe as mp
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision

from app.control.cursor import (
    CursorConfig,
    CursorController,
    PrecisionCursorConfig,
    PrecisionCursorController,
    SoftCursorLeash,
    StablePoseWindow,
    pose_near_reference,
    reanchor_notice_state,
    stable_pose_center,
)
from app.control.diagnostics import log_expression, log_mouse, log_slow_frame
from app.control.gesture_signals import MouthSignalTracker
from app.control.gesture_router import GestureRouter, SMILE_INTENT_SCORE
from app.control.mouth_click import FastGameClickDetector, WideMouthCommandDetector
from app.control.runtime_mode import CONTROL_MUTEX_NAME, RuntimeModeReader
from app.control.tutorial_runtime import (
    TUTORIAL_LESSONS,
    TutorialSessionReader,
    write_tutorial_result,
)
from app.control.precision_magnifier import PrecisionMagnifier
from app.control.medium_speed_cursor import MediumSpeedCursor
from app.control.speed_modes import (
    FAST, MEDIUM, SLOW, SPEED_MODES,
    cycled_control_mode,
)
from app.control.smooth_mouse import SmoothMouseMover
from app.control.native_status_overlay import NativeStatusOverlay
from app.control.camera_skin import CameraSkin
from app.control.gesture_feedback import GestureFeedback
from app.control.windows_mouse import WindowsMouse
from app.vision.camera import CameraManager, open_video
from app.vision.head import (
    HeadPoseContinuityGate,
    HeadTracker,
    MatrixHeadTracker,
    UpperFacePoseBridge,
    UpperFaceRigidTracker,
    face_resume_delay,
)
from app.windows_runtime import (
    camera_access_is_sandboxed,
    set_above_normal_process_priority,
    windows_integrity_name,
)

MODEL = ROOT / "models" / "face_landmarker.task"
# OpenCV HighGUI treats a non-ASCII window name through the active ANSI code
# page on Windows. Keep its internal lookup key ASCII, then set the visible
# caption through the Unicode Win32 API.
WINDOW_NAME = "HandsFreeControl Camera"
WINDOW_TITLE = "头控鼠标 · 摄像头"
_INSTANCE_MUTEX = None
_PREVIEW_SKIN: CameraSkin | None = None
_PREVIEW_CUSTOM_CHROME = False
_PREVIEW_IMAGE_SIZE = (640, 584)


class WinRect(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class WinPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def preview_window_handle():
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = ctypes.c_void_p
    return user32.FindWindowW(None, WINDOW_TITLE) or user32.FindWindowW(
        None, WINDOW_NAME
    )


def preview_window_rect() -> tuple[int, int, int, int] | None:
    hwnd = preview_window_handle()
    if not hwnd:
        return None
    user32 = ctypes.windll.user32
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(WinRect)]
    user32.GetWindowRect.restype = ctypes.c_bool
    rect = WinRect()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    return rect.left, rect.top, rect.right, rect.bottom


def preview_window_hit_zone(point: tuple[float, float] | None) -> str | None:
    """Return ``caption`` or ``client`` for a point over the preview.

    Head-control caption dragging is implemented without sending a native
    mouse-down to HighGUI. A native mouse-down can enter OpenCV's modal window
    loop and pause face tracking until Windows releases capture.
    """
    if sys.platform != "win32" or point is None:
        return None
    hwnd = preview_window_handle()
    outer = preview_window_rect()
    if not hwnd or outer is None:
        return None
    x, y = point
    left, top, right, bottom = outer
    if not (left <= x < right and top <= y < bottom):
        return None

    if _PREVIEW_CUSTOM_CHROME and _PREVIEW_SKIN is not None:
        outer_w = max(1, right - left)
        outer_h = max(1, bottom - top)
        image_w, image_h = _PREVIEW_IMAGE_SIZE
        image_x = (x - left) * image_w / outer_w
        image_y = (y - top) * image_h / outer_h
        zone = _PREVIEW_SKIN.hit_test(image_x, image_y, image_w, image_h)
        return "caption" if zone == "caption" else "client"

    user32 = ctypes.windll.user32
    user32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(WinRect)]
    user32.GetClientRect.restype = ctypes.c_bool
    user32.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(WinPoint)]
    user32.ClientToScreen.restype = ctypes.c_bool
    client = WinRect()
    origin = WinPoint(0, 0)
    if not user32.GetClientRect(hwnd, ctypes.byref(client)):
        return "client"
    if not user32.ClientToScreen(hwnd, ctypes.byref(origin)):
        return "client"
    client_right = origin.x + (client.right - client.left)
    client_bottom = origin.y + (client.bottom - client.top)
    if origin.x <= x < client_right and origin.y <= y < client_bottom:
        return "client"
    return "caption"


def place_preview_inside_work_area(*, margin: int = 16) -> bool:
    """Clamp the whole preview window to the visible Windows work area."""
    if sys.platform != "win32":
        return True
    hwnd = preview_window_handle()
    outer = preview_window_rect()
    if not hwnd or outer is None:
        return False
    user32 = ctypes.windll.user32
    user32.SystemParametersInfoW.argtypes = [
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_uint,
    ]
    user32.SystemParametersInfoW.restype = ctypes.c_bool
    user32.SetWindowPos.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    user32.SetWindowPos.restype = ctypes.c_bool
    work = WinRect()
    spi_getworkarea = 0x0030
    if not user32.SystemParametersInfoW(
        spi_getworkarea, 0, ctypes.byref(work), 0
    ):
        return False
    left, top, right, bottom = outer
    width, height = right - left, bottom - top
    x = min(max(left, work.left + margin), max(work.left, work.right - width - margin))
    y = min(max(top, work.top + margin), max(work.top, work.bottom - height - margin))
    swp_nosize = 0x0001
    swp_nozorder = 0x0004
    swp_noactivate = 0x0010
    return bool(
        user32.SetWindowPos(
            hwnd,
            0,
            int(x),
            int(y),
            0,
            0,
            swp_nosize | swp_nozorder | swp_noactivate,
        )
    )


def move_preview_from_pointer(
    point: tuple[float, float] | None,
    offset: tuple[float, float] | None,
) -> bool:
    """Move the preview as a head-controlled title-bar drag."""
    if sys.platform != "win32" or point is None or offset is None:
        return False
    hwnd = preview_window_handle()
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    outer = preview_window_rect()
    if outer is None:
        return False
    work = WinRect()
    spi_getworkarea = 0x0030
    user32.SystemParametersInfoW.argtypes = [
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_uint,
    ]
    user32.SystemParametersInfoW.restype = ctypes.c_bool
    if not user32.SystemParametersInfoW(
        spi_getworkarea, 0, ctypes.byref(work), 0
    ):
        return False
    width = outer[2] - outer[0]
    height = outer[3] - outer[1]
    margin = 8
    requested_x = int(point[0] - offset[0])
    requested_y = int(point[1] - offset[1])
    # Clamp before moving.  The previous implementation moved once and then
    # corrected the position with a second SetWindowPos call every frame,
    # which made the HighGUI client area visibly flash while being dragged.
    x = min(
        max(requested_x, work.left + margin),
        max(work.left, work.right - width - margin),
    )
    y = min(
        max(requested_y, work.top + margin),
        max(work.top, work.bottom - height - margin),
    )
    user32.SetWindowPos.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    user32.SetWindowPos.restype = ctypes.c_bool
    return bool(
        user32.SetWindowPos(
            hwnd,
            0,
            int(x),
            int(y),
            0,
            0,
            0x0001 | 0x0004 | 0x0010,
        )
    )


def set_unicode_window_title() -> bool:
    """Set the HighGUI caption without corrupting Chinese characters."""
    if sys.platform != "win32":
        return True
    hwnd = ctypes.windll.user32.FindWindowW(None, WINDOW_NAME)
    if not hwnd:
        return False
    return bool(ctypes.windll.user32.SetWindowTextW(hwnd, WINDOW_TITLE))


def make_preview_tool_window() -> bool:
    """Keep the tutorial preview visible without a second taskbar button."""
    if sys.platform != "win32":
        return True
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, WINDOW_NAME)
    if not hwnd:
        return False
    gwl_exstyle = -20
    ws_ex_toolwindow = 0x00000080
    ws_ex_appwindow = 0x00040000
    style = user32.GetWindowLongW(hwnd, gwl_exstyle)
    style = (style | ws_ex_toolwindow) & ~ws_ex_appwindow
    if not user32.SetWindowLongW(hwnd, gwl_exstyle, style):
        # SetWindowLongW may validly return zero when the previous value was
        # zero; verify the resulting flags instead of treating zero as failure.
        updated = user32.GetWindowLongW(hwnd, gwl_exstyle)
        if not (updated & ws_ex_toolwindow) or updated & ws_ex_appwindow:
            return False
    swp_flags = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020
    user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, swp_flags)
    return True


def make_preview_borderless() -> bool:
    """Replace HighGUI's native caption with the in-image custom chrome."""
    global _PREVIEW_CUSTOM_CHROME
    if sys.platform != "win32":
        return False
    hwnd = preview_window_handle()
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    gwl_style = -16
    ws_caption = 0x00C00000
    ws_thickframe = 0x00040000
    ws_maximizebox = 0x00010000
    ws_popup = 0x80000000
    style = user32.GetWindowLongW(hwnd, gwl_style)
    updated = (style & ~(ws_caption | ws_thickframe | ws_maximizebox)) | ws_popup
    ctypes.set_last_error(0)
    result = user32.SetWindowLongW(hwnd, gwl_style, updated)
    if result == 0 and ctypes.get_last_error() != 0:
        return False
    swp_framechanged = 0x0020
    swp_nomove = 0x0002
    swp_nosize = 0x0001
    swp_nozorder = 0x0004
    swp_noactivate = 0x0010
    user32.SetWindowPos(
        hwnd,
        0,
        0,
        0,
        0,
        0,
        swp_framechanged | swp_nomove | swp_nosize | swp_nozorder | swp_noactivate,
    )
    _PREVIEW_CUSTOM_CHROME = True
    return True


class PreviewChromeInteraction:
    """Mouse bridge for custom close/minimize and physical title dragging."""

    def __init__(self, skin: CameraSkin) -> None:
        self.skin = skin
        self.image_width, self.image_height = _PREVIEW_IMAGE_SIZE
        self.hover_zone: str | None = None
        self.pointer_zone: str | None = None
        self.pressed_zone: str | None = None
        self.close_requested = False
        self.physical_dragging = False
        self.drag_offset: tuple[float, float] | None = None

    def set_image_size(self, width: int, height: int) -> None:
        self.image_width = max(1, int(width))
        self.image_height = max(1, int(height))

    def _zone(self, x: int, y: int) -> str:
        return self.skin.hit_test(
            x,
            y,
            self.image_width,
            self.image_height,
        )

    @staticmethod
    def _apply_system_cursor(zone: str | None) -> None:
        """Show a move cursor only while the pointer is over the title drag area."""
        if sys.platform != "win32" or not _PREVIEW_CUSTOM_CHROME:
            return
        cursor_id = 32646 if zone == "caption" else 32512  # IDC_SIZEALL / IDC_ARROW
        cursor = ctypes.windll.user32.LoadCursorW(None, cursor_id)
        if cursor:
            # HighGUI/Windows may restore the class cursor between messages, so
            # this is intentionally cheap and safe to repeat on each refresh.
            ctypes.windll.user32.SetCursor(cursor)

    def _set_pointer_zone(self, zone: str | None) -> None:
        self.pointer_zone = zone
        self.hover_zone = zone if zone in {"minimize", "close"} else None
        self._apply_system_cursor(zone)

    def callback(self, event, x, y, flags, _param) -> None:
        del flags
        zone = self._zone(x, y)
        if event == cv2.EVENT_MOUSEMOVE:
            self._set_pointer_zone(zone)
            return
        if event == cv2.EVENT_LBUTTONDOWN:
            self.pressed_zone = zone
            if zone == "caption":
                outer = preview_window_rect()
                point = WindowsMouse().position()
                if outer is not None and point is not None:
                    self.physical_dragging = True
                    self.drag_offset = (point[0] - outer[0], point[1] - outer[1])
            return
        if event != cv2.EVENT_LBUTTONUP:
            return
        pressed = self.pressed_zone
        self.pressed_zone = None
        self.physical_dragging = False
        self.drag_offset = None
        if pressed != zone:
            return
        if zone == "close":
            self.close_requested = True
        elif zone == "minimize" and sys.platform == "win32":
            hwnd = preview_window_handle()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE

    def pump_drag(self, point: tuple[float, float] | None) -> None:
        if not self.physical_dragging or self.drag_offset is None:
            return
        if sys.platform != "win32" or not (ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000):
            self.physical_dragging = False
            self.drag_offset = None
            return
        move_preview_from_pointer(point, self.drag_offset)

    def refresh_hover_from_screen(self, point: tuple[float, float] | None) -> None:
        """Clear stale button hover even when HighGUI emits no leave event."""
        outer = preview_window_rect()
        if point is None or outer is None:
            if self.pointer_zone is not None:
                self._set_pointer_zone(None)
            return
        left, top, right, bottom = outer
        if not (left <= point[0] < right and top <= point[1] < bottom):
            if self.pointer_zone is not None:
                self._set_pointer_zone(None)
            return
        outer_w = max(1, right - left)
        outer_h = max(1, bottom - top)
        image_x = (point[0] - left) * self.image_width / outer_w
        image_y = (point[1] - top) * self.image_height / outer_h
        zone = self.skin.hit_test(
            image_x,
            image_y,
            self.image_width,
            self.image_height,
        )
        self._set_pointer_zone(zone)


def acquire_single_instance() -> bool:
    """Keep accidental double-clicks from opening two camera demo processes."""
    global _INSTANCE_MUTEX
    if sys.platform != "win32":
        return True

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_bool
    handle = kernel32.CreateMutexW(None, False, CONTROL_MUTEX_NAME)
    if not handle:
        return True
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    _INSTANCE_MUTEX = handle
    return True


class AsyncFaceLandmarker:
    """MediaPipe LIVE_STREAM 封装：主循环永不等待推理。

    Tasks 的 LIVE_STREAM 模式在忙时会丢弃中间帧，这正是头控需要的
    “最新结果优先”，不会在卡顿恢复后回放过时动作。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latest = None
        self._submitted_at: dict[int, float] = {}
        self._last_timestamp_ms = -1
        opts = vision.FaceLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_buffer=MODEL.read_bytes()),
            running_mode=vision.RunningMode.LIVE_STREAM,
            num_faces=1,
            output_face_blendshapes=True,
            output_facial_transformation_matrixes=True,
            result_callback=self._on_result,
        )
        self._landmarker = vision.FaceLandmarker.create_from_options(opts)

    def _on_result(self, result, output_image, timestamp_ms: int) -> None:
        completed_at = time.monotonic()
        # callback 返回后 output_image 的底层缓冲可被复用，必须拷贝。
        rgb = output_image.numpy_view().copy()
        with self._lock:
            submitted_at = self._submitted_at.pop(timestamp_ms, completed_at)
            # 删掉 Tasks 忙时丢弃的旧帧时间戳，避免字典增长。
            for old_timestamp in tuple(self._submitted_at):
                if old_timestamp < timestamp_ms:
                    self._submitted_at.pop(old_timestamp, None)
            self._latest = (
                timestamp_ms,
                result,
                rgb,
                completed_at,
                max(0.0, (completed_at - submitted_at) * 1000.0),
            )

    def submit(self, rgb) -> None:
        submitted_at = time.monotonic()
        timestamp_ms = int(submitted_at * 1000.0)
        with self._lock:
            timestamp_ms = max(timestamp_ms, self._last_timestamp_ms + 1)
            self._last_timestamp_ms = timestamp_ms
            self._submitted_at[timestamp_ms] = submitted_at
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        self._landmarker.detect_async(image, timestamp_ms)

    def take_latest(self, after_timestamp_ms: int):
        with self._lock:
            packet = self._latest
        if packet is None or packet[0] <= after_timestamp_ms:
            return None
        return packet

    def close(self) -> None:
        self._landmarker.close()


def screen_size() -> tuple[int, int]:
    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ap.add_argument("--move", action="store_true", help="真正移动鼠标")
    ap.add_argument("--control", action="store_true", help="头部移动真实鼠标，大幅张嘴单击")
    ap.add_argument("--video", default="", help="用视频文件代替摄像头")
    ap.add_argument("--no-status-hud", action="store_true", help="关闭独立进程状态条")
    ap.add_argument("--camera-debug", action="store_true", help="显示摄像头画面上的调试参数")
    ap.add_argument("--tutorial", choices=TUTORIAL_LESSONS, default="")
    ap.add_argument("--tutorial-session", default="")
    ap.add_argument("--tutorial-result", default="")
    return ap.parse_args()


def main() -> int:
    global _PREVIEW_SKIN, _PREVIEW_IMAGE_SIZE
    args = parse_args()
    camera_debug = bool(args.camera_debug)

    if args.tutorial and (not args.tutorial_session or not args.tutorial_result):
        print("教学模式缺少会话文件，已拒绝启动。", file=sys.stderr)
        return 2
    if args.tutorial:
        args.control = True

    tutorial_reader = (
        TutorialSessionReader(Path(args.tutorial_session))
        if args.tutorial and args.tutorial_session
        else None
    )
    tutorial_result_path = (
        Path(args.tutorial_result)
        if args.tutorial and args.tutorial_result
        else None
    )

    if not args.video and camera_access_is_sandboxed():
        print("[环境受限] 当前进程处于 Windows 低完整性沙箱。", file=sys.stderr)
        print("摄像头和驱动可能完全正常，但 MSMF/DirectShow 会被系统拒绝。", file=sys.stderr)
        print("请从桌面双击“头控鼠标”，不要从 Codex 终端启动。", file=sys.stderr)
        print(f"当前完整性级别：{windows_integrity_name()}", file=sys.stderr)
        return 3

    if not acquire_single_instance():
        print("头控鼠标已经在运行，请先关闭现有窗口。", file=sys.stderr)
        return 4

    main_priority_class = set_above_normal_process_priority()
    print(f"[运行时] main_priority=0x{main_priority_class:X}")

    sw, sh = screen_size()
    print(f"屏幕: {sw}x{sh}")
    camera_skin = CameraSkin(ROOT / "assets" / "handsfree-winged.png")
    _PREVIEW_SKIN = camera_skin

    landmarker = AsyncFaceLandmarker()
    tracker = HeadTracker(smoothing=0.35)
    matrix_tracker = MatrixHeadTracker()
    upper_face_tracker = UpperFaceRigidTracker()
    expression_pose_bridge = UpperFacePoseBridge()
    normal_wide_commands = WideMouthCommandDetector()
    game_wide_commands = FastGameClickDetector()
    runtime_mode_reader = RuntimeModeReader()
    game_click_mode = False if tutorial_reader is not None else runtime_mode_reader.game_click
    wide_commands = (
        game_wide_commands if game_click_mode else normal_wide_commands
    )
    gestures = GestureRouter()
    signal_tracker = MouthSignalTracker()
    mouse = WindowsMouse()
    if args.control:
        cursor = PrecisionCursorController(PrecisionCursorConfig(), screen_w=sw, screen_h=sh)
        cursor.calibrate(0.0, 0.0, x=sw / 2, y=sh / 2, now=time.monotonic())
    else:
        cursor = CursorController(CursorConfig(), screen_w=sw, screen_h=sh)
        cursor.calibrate(0.0, 0.0)

    manager: CameraManager | None = None
    cap = None
    if args.video:
        cap = open_video(args.video)
        if not cap.isOpened():
            print(f"打不开视频：{args.video}", file=sys.stderr)
            return 1
        print(f"使用视频源：{args.video}")
    else:
        manager = CameraManager(
            max_index=2,
            retries=4,
            on_status=lambda s: print(f"[摄像头] {s.state.value}: {s.message}"),
        )
        if not manager.open(wait_seconds=8):
            print("摄像头取流失败，请检查摄像头占用情况和 Windows 相机权限。", file=sys.stderr)
            print("可用 --video 路径验证算法。", file=sys.stderr)
            return 1
        print(f"摄像头就绪：{manager.status.message}")

    smooth_mouse = SmoothMouseMover(mouse) if args.control else None
    magnifier = PrecisionMagnifier(sw, sh) if args.control else None
    status_overlay = (
        NativeStatusOverlay(sw, sh)
        if args.control and not args.no_status_hud
        else None
    )
    medium_cursor = MediumSpeedCursor()
    preview_interaction = PreviewChromeInteraction(camera_skin)
    initial_preview_size = camera_skin.output_size(640, 480)
    _PREVIEW_IMAGE_SIZE = initial_preview_size
    preview_interaction.set_image_size(*initial_preview_size)
    cv2.namedWindow(WINDOW_NAME, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WINDOW_NAME, *initial_preview_size)
    cv2.setMouseCallback(WINDOW_NAME, preview_interaction.callback)
    if tutorial_reader is not None:
        # Keep the live preview visible for alignment without covering the
        # lesson. The tutorial window reserves the rest of the screen.
        cv2.moveWindow(WINDOW_NAME, max(0, sw - 660), 40)
        make_preview_tool_window()

    print("按 c 校准，按 d 切换调试信息，按 q 退出")
    print(f"运行模式：{'头控鼠标' if args.control else '安全预览'}")
    calibrated = False
    calibration_started_at: float | None = None
    calibration_yaw: deque[float] = deque(maxlen=60)
    calibration_pitch: deque[float] = deque(maxlen=60)
    calibration_seconds = 0.60
    lost_frames = 0
    window_created = False
    window_title_set = False
    face_was_valid = False
    face_lost_at: float | None = None
    pose_resume_until = 0.0
    control_ready_at = float("inf")
    click_flash_until = 0.0
    flash_state = ""
    next_mouse_diagnostic_at = 0.0
    control_mode = FAST
    smile_cycle_origin_mode: str | None = None
    pending_mode_reanchor: str | None = None
    pending_mode_position = (sw / 2, sh / 2)
    mode_reanchor_window = StablePoseWindow()
    pose_continuity_gate = HeadPoseContinuityGate()
    wide_intent_leash = SoftCursorLeash()
    expression_intent_leash = SoftCursorLeash(
        free_radius_px=2.0,
        escape_pose_distance=0.022,
        escape_hold_seconds=0.14,
    )
    gesture_neutral_yaw = 0.0
    gesture_neutral_pitch = 0.0
    previous_loop_started = time.perf_counter()
    last_result_timestamp_ms = -1
    last_fresh_sensor_at = time.monotonic()
    sensor_wait_reset = False
    sensor_wait_wide_reset = False
    pending_double_anchor: tuple[int, int] | None = None
    tutorial_ready_sent = False
    preview_window_placed = False
    preview_chrome_ready = False
    preview_window_dragging = False
    preview_window_drag_offset: tuple[float, float] | None = None

    while True:
        if preview_interaction.close_requested:
            break
        current_pointer = mouse.position()
        preview_interaction.pump_drag(current_pointer)
        preview_interaction.refresh_hover_from_screen(current_pointer)
        loop_started = time.perf_counter()
        loop_now = time.monotonic()
        tutorial_policy = None
        if tutorial_reader is not None:
            tutorial_reader.update(loop_now)
            if tutorial_reader.stop_requested:
                break
            tutorial_policy = tutorial_reader.policy
            if sys.platform == "win32" and ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000:
                break
        pending_double_result = mouse.pump_double_click(loop_now)
        if pending_double_result is not None:
            pending_double_anchor = None
            if pending_double_result:
                flash_state = "DOUBLE CLICK"
                click_flash_until = loop_now + 0.35
                if tutorial_result_path is not None:
                    write_tutorial_result(
                        tutorial_result_path,
                        event="double_click",
                    )
                print("张嘴第二阶段后松嘴双击", flush=True)
            else:
                print("双击第二次点击发送失败", flush=True)
        frame_gap_ms = (loop_started - previous_loop_started) * 1000.0
        previous_loop_started = loop_started
        if window_created:
            try:
                if cv2.getWindowProperty(WINDOW_NAME, cv2.WND_PROP_VISIBLE) < 1:
                    break
            except cv2.error:
                break

        capture_started = time.perf_counter()
        frame = None
        if manager is not None:
            frame = manager.read()
        else:
            frame = cap.read()[1]
        capture_ms = (time.perf_counter() - capture_started) * 1000.0
        if frame is not None:
            lost_frames = 0
            frame = cv2.flip(frame, 1)  # 镜像，符合直觉
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            landmarker.submit(rgb)
        elif manager is None:
            lost_frames += 1
            if lost_frames > 30:
                print("读不到画面（视频或摄像头连接中断）")
                break

        packet = landmarker.take_latest(last_result_timestamp_ms)
        if packet is None:
            sensor_wait_age = time.monotonic() - last_fresh_sensor_at
            if sensor_wait_age >= 0.35 and not sensor_wait_reset:
                # 没有新视觉证据时不得让旧表情继续计时，否则恢复的
                # 第一帧会把卡顿的几秒误算成长按/拖拽。
                # Preserve an unfinished wide-mouth ring across a short
                # inference gap. It no longer advances without verified
                # frames. An active held drag is different: release it
                # immediately so a lost camera can never leave the button down.
                if wide_commands.dragging:
                    if wide_commands.reset():
                        mouse.left_up()
                        if tutorial_result_path is not None:
                            write_tutorial_result(
                                tutorial_result_path,
                                event="drag_cancelled",
                                mode=control_mode,
                                dragging=False,
                            )
                    sensor_wait_wide_reset = True
                gestures.whistle.reset()
                gestures.smile.reset()
                wide_intent_leash.reset()
                expression_intent_leash.reset()
                expression_pose_bridge.reset()
                gestures.owner = None
                smile_cycle_origin_mode = None
                mode_reanchor_window.reset()
                if smooth_mouse is not None:
                    smooth_mouse.freeze()
                if status_overlay is not None and smooth_mouse is not None:
                    hud_x, hud_y = smooth_mouse.position()
                    status_overlay.show(
                        "CAMERA WAIT",
                        cursor_x=hud_x,
                        cursor_y=hud_y,
                    )
                sensor_wait_reset = True
                print(
                    "[视觉等待] 暂停表情计时 "
                    f"age={sensor_wait_age:.3f}s "
                    f"camera_read={manager.last_read_ms:.1f}ms"
                    if manager is not None
                    else f"[视觉等待] 暂停表情计时 age={sensor_wait_age:.3f}s",
                    flush=True,
                )
            if (
                sensor_wait_age >= 2.0
                and not sensor_wait_wide_reset
                and wide_commands.in_progress
            ):
                wide_commands.reset()
                sensor_wait_wide_reset = True
                print("[视觉等待] 未完成的张嘴动作已超时取消", flush=True)
            key = cv2.waitKey(1) & 0xFF if window_created else 255
            if key == ord("q"):
                break
            if window_created:
                try:
                    if cv2.getWindowProperty(WINDOW_NAME, cv2.WND_PROP_VISIBLE) < 1:
                        break
                except cv2.error:
                    break
            time.sleep(0.002)
            continue

        (
            result_timestamp_ms,
            res,
            result_rgb,
            result_completed_at,
            inference_ms,
        ) = packet
        last_result_timestamp_ms = result_timestamp_ms
        # 卡顿期间的旧结果只用来清空队列，绝不用来控制鼠标。
        if inference_ms > 500.0:
            print(
                f"[过时推理] 已丢弃 latency={inference_ms:.1f}ms",
                flush=True,
            )
            continue
        frame = cv2.cvtColor(result_rgb, cv2.COLOR_RGB2BGR)
        h, w = frame.shape[:2]
        last_fresh_sensor_at = result_completed_at
        sensor_wait_reset = False
        sensor_wait_wide_reset = False
        logic_started = time.perf_counter()

        now = time.monotonic()
        requested_game_click_mode = (
            tutorial_reader.game_click_mode
            if tutorial_reader is not None
            else runtime_mode_reader.update(now)
        )
        if requested_game_click_mode != game_click_mode:
            if wide_commands.reset():
                mouse.left_up()
            game_click_mode = requested_game_click_mode
            wide_commands = (
                game_wide_commands if game_click_mode else normal_wide_commands
            )
            wide_commands.reset()
            wide_intent_leash.reset()
            gestures.owner = None
            flash_state = "GAME MODE" if game_click_mode else "STANDARD MODE"
            click_flash_until = now + 0.65
            print(
                "[点击模式] " + ("游戏快速点击" if game_click_mode else "日常操作"),
                flush=True,
            )
        landmarks = res.face_landmarks[0] if res.face_landmarks else None
        fallback_pose = tracker.update(landmarks)
        matrix = (
            res.facial_transformation_matrixes[0]
            if res.facial_transformation_matrixes
            else None
        )
        matrix_pose = matrix_tracker.update(matrix, fallback_pose.face_w, now)
        pose = matrix_pose if matrix_pose.valid else fallback_pose
        pose = pose_continuity_gate.update(pose, now)
        pointer_pose = pose
        upper_pose = upper_face_tracker.update(
            landmarks,
            now,
            image_aspect=h / max(1, w),
        )
        blendshapes = res.face_blendshapes[0] if res.face_blendshapes else None
        signals = signal_tracker.measure(
            landmarks,
            blendshapes,
            relative_yaw=pose.yaw - gesture_neutral_yaw,
            relative_pitch=pose.pitch - gesture_neutral_pitch,
            calibrated=calibrated,
            gesture_owner=gestures.owner,
            wide_trigger=wide_commands.config.trigger_ratio,
        )

        if not pose.valid and face_was_valid:
            face_lost_at = now
        if pose.valid and not face_was_valid:
            if calibrated:
                missing_seconds = (
                    max(0.0, now - face_lost_at)
                    if face_lost_at is not None
                    else 0.0
                )
                pose_resume_until = now + face_resume_delay(missing_seconds)
            face_lost_at = None
        face_was_valid = pose.valid

        if pose.valid and not calibrated:
            if calibration_started_at is None:
                calibration_started_at = now
                calibration_yaw.clear()
                calibration_pitch.clear()
            calibration_yaw.append(pose.yaw)
            calibration_pitch.append(pose.pitch)
            if (
                now - calibration_started_at >= calibration_seconds
                and len(calibration_yaw) >= 5
            ):
                neutral_pose = stable_pose_center(
                    calibration_yaw,
                    calibration_pitch,
                )
                if neutral_pose is None:
                    calibration_started_at = now
                    calibration_yaw.clear()
                    calibration_pitch.clear()
                    continue
                neutral_yaw, neutral_pitch = neutral_pose
                gesture_neutral_yaw = neutral_yaw
                gesture_neutral_pitch = neutral_pitch
                upper_face_tracker.calibrate(
                    landmarks,
                    image_aspect=h / max(1, w),
                )
                upper_pose = upper_face_tracker.update(
                    landmarks,
                    now,
                    image_aspect=h / max(1, w),
                )
                if args.control:
                    center_x, center_y = sw / 2, sh / 2
                    cursor.calibrate(
                        neutral_yaw,
                        neutral_pitch,
                        x=center_x,
                        y=center_y,
                        now=now,
                    )
                    mouse.move_to(center_x, center_y)
                    smooth_mouse.reset(center_x, center_y)
                else:
                    cursor.calibrate(neutral_yaw, neutral_pitch)
                calibrated = True
                calibration_started_at = None
                calibration_yaw.clear()
                calibration_pitch.clear()
                control_ready_at = now + (2.0 if args.control else 0.0)
                if wide_commands.reset():
                    mouse.left_up()
                gestures.whistle.reset()
                gestures.smile.reset()
                wide_intent_leash.reset()
                expression_intent_leash.reset()
                expression_pose_bridge.reset()
                gestures.owner = None
                if medium_cursor.active:
                    medium_cursor.exit()
                control_mode = FAST
                smile_cycle_origin_mode = None
                pending_mode_reanchor = None
                mode_reanchor_window.reset()
                print("已稳定校准：正脸对应屏幕中心（按 c 可重新校准）")
        elif not pose.valid and not calibrated:
            calibration_started_at = None
            calibration_yaw.clear()
            calibration_pitch.clear()

        control_enabled = (
            args.control
            and calibrated
            and pose.valid
            and now >= control_ready_at
            and now >= pose_resume_until
        )
        whistle_was_owner = gestures.owner == "whistle"
        whistle_allowed = bool(
            control_enabled
            and (tutorial_policy is None or tutorial_policy.allow_whistle)
        )
        whistle_event = gestures.whistle.update(
            signals.whistle_score,
            signals.raw_pucker_score,
            signals.whistle_jaw_score,
            signals.raw_smile_score,
            now,
            face_valid=pose.valid,
            enabled=whistle_allowed,
        )
        if whistle_event is not None:
            whistle_event_progress = (
                1.0
                if whistle_event in {"ready", "right_click"}
                else gestures.whistle.progress(now)
            )
            print(
                "[吹口哨右键] "
                f"event={whistle_event} "
                f"funnel={signals.raw_funnel_score:.3f}/{signals.whistle_score:.3f} "
                f"width={signals.whistle_width_ratio:.3f} gap={signals.whistle_face_gap:.3f} "
                f"pucker={signals.raw_pucker_score:.3f} "
                f"progress={whistle_event_progress:.2f} "
                f"state={gestures.whistle.state} "
                f"jaw={signals.whistle_jaw_score:.3f} rawSmile={signals.raw_smile_score:.3f} "
                f"relative=({pose.yaw - gesture_neutral_yaw:+.3f},"
                f"{pose.pitch - gesture_neutral_pitch:+.3f})",
                flush=True,
            )
        if (
            tutorial_result_path is not None
            and control_enabled
            and not tutorial_ready_sent
        ):
            write_tutorial_result(
                tutorial_result_path,
                event="ready",
                mode=control_mode,
                dragging=False,
            )
            tutorial_ready_sent = True

        # Display and diagnostics also run on frames without a face, including
        # the first frame. Never inherit a one-frame transition from last time.
        smile_engaged = False
        mode_switched = False
        mode_reanchor_applied = False
        if pose.valid:
            tutorial_control_point = bool(
                tutorial_reader is not None
                and tutorial_reader.point_is_control(mouse.position())
            )
            wide_was_in_progress = wide_commands.in_progress
            decision = gestures.advance(
                signals, wide_commands, now,
                control=args.control,
                enabled=control_enabled,
                policy=tutorial_policy,
                on_control=tutorial_control_point,
            )
            wide_event = decision.wide_event
            smile_circles = decision.smile_circles
            smile_engaged = decision.smile_engaged
            if not wide_was_in_progress and wide_commands.in_progress:
                print(
                    "[张嘴诊断] 开始 "
                    f"rawJaw={(signals.jaw_score if signals.jaw_score is not None else -1.0):.3f} "
                    f"visualGap={signals.visual_mouth_ratio:.3f} "
                    f"compensated={signals.mouth_ratio:.3f} "
                    f"upward={signals.upward_pitch:.3f} "
                    f"relative=({pose.yaw - gesture_neutral_yaw:+.3f},"
                    f"{pose.pitch - gesture_neutral_pitch:+.3f}) "
                    f"owner={gestures.owner or 'none'}",
                    flush=True,
                )
            if gestures.smile.in_progress and smile_cycle_origin_mode is None:
                smile_cycle_origin_mode = control_mode
            pointer_pose = expression_pose_bridge.update(
                pose,
                upper_pose,
                expression_active=decision.use_upper_face,
                now=now,
            )
            if smile_circles is not None and smile_circles > 0:
                origin_mode = smile_cycle_origin_mode or control_mode
                target_mode = cycled_control_mode(origin_mode, smile_circles)
                current_position = smooth_mouse.freeze()
                if medium_cursor.active:
                    medium_cursor.exit()
                if cursor.fine_active and target_mode != SLOW:
                    cursor.exit_fine(pose.yaw, pose.pitch, now=now)
                cursor.x, cursor.y = current_position
                smooth_mouse.reset(current_position[0], current_position[1])
                control_mode = target_mode
                pending_mode_reanchor = target_mode
                pending_mode_position = current_position
                mode_reanchor_window.reset()
                print(
                    "[模式重锚] 等待稳定 "
                    f"mode={target_mode} position=({current_position[0]:.1f},"
                    f"{current_position[1]:.1f})"
                )
                smile_cycle_origin_mode = None
                mode_switched = True
                flash_state = f"{SPEED_MODES[target_mode].debug_name} MODE"
                click_flash_until = now + 0.45
                if tutorial_result_path is not None:
                    write_tutorial_result(
                        tutorial_result_path,
                        event="mode",
                        mode=target_mode,
                        dragging=wide_commands.dragging,
                    )
            elif not gestures.smile.in_progress and not smile_engaged:
                smile_cycle_origin_mode = None
            if pending_mode_reanchor is not None and not mode_switched:
                near_calibrated_pose = pose_near_reference(
                    pose.yaw,
                    pose.pitch,
                    gesture_neutral_yaw,
                    gesture_neutral_pitch,
                )
                relaxed_expression = (
                    control_enabled
                    and not gestures.smile.in_progress
                    and not smile_engaged
                    and signals.smile_score <= gestures.smile.config.release_score
                    and not decision.whistle_engaged
                    and not wide_commands.engaged
                )
                stable_neutral = mode_reanchor_window.update(
                    pose.yaw,
                    pose.pitch,
                    now,
                    eligible=(relaxed_expression and near_calibrated_pose),
                )
                if stable_neutral is not None:
                    neutral_yaw, neutral_pitch = stable_neutral
                    anchor_x, anchor_y = pending_mode_position
                    if pending_mode_reanchor == SLOW:
                        cursor.x, cursor.y = anchor_x, anchor_y
                        if not cursor.fine_active:
                            cursor.enter_fine(neutral_yaw, neutral_pitch)
                        cursor.reanchor_fine(
                            neutral_yaw,
                            neutral_pitch,
                            x=anchor_x,
                            y=anchor_y,
                        )
                    elif pending_mode_reanchor == MEDIUM:
                        medium_cursor.enter(
                            neutral_yaw,
                            neutral_pitch,
                            anchor_x,
                            anchor_y,
                        )
                    else:
                        cursor.resume_from_external_mode(
                            neutral_yaw,
                            neutral_pitch,
                            anchor_x,
                            anchor_y,
                            now=now,
                        )
                    smooth_mouse.reset(anchor_x, anchor_y)
                    print(
                        "[模式重锚] 已稳定 "
                        f"mode={pending_mode_reanchor} neutral=("
                        f"{neutral_yaw:+.4f},{neutral_pitch:+.4f})"
                        " fallback=False"
                    )
                    pending_mode_reanchor = None
                    mode_reanchor_window.reset()
                    mode_reanchor_applied = True
            expression_command_active = bool(
                gestures.whistle.motion_lock_active
                or gestures.smile.motion_lock_active
            )
            mouth_lock = (
                args.control and calibrated and pose.valid and (
                    now < control_ready_at
                    or now < pose_resume_until
                    or (
                        control_enabled
                        and (
                            wide_commands.motion_lock_active
                            or gestures.whistle.motion_lock_active
                            or gestures.smile.motion_lock_active
                            or mode_switched
                            or pending_mode_reanchor is not None
                            or mode_reanchor_applied
                            or wide_event is not None
                        )
                    )
                )
            )
            wide_leash_active = bool(
                control_enabled
                and wide_commands.engaged
                and not wide_commands.motion_lock_active
                and not wide_commands.dragging
            )
            if not wide_leash_active:
                wide_intent_leash.reset()
            expression_leash_active = bool(
                decision.use_upper_face
                and not expression_command_active
                and not wide_leash_active
            )
            if not expression_leash_active:
                expression_intent_leash.reset()
            if mouth_lock:
                cx, cy = smooth_mouse.freeze()
                cursor.x, cursor.y = cx, cy
                if medium_cursor.active:
                    medium_cursor.x, medium_cursor.y = cx, cy
            elif args.control:
                if medium_cursor.active:
                    cx, cy = medium_cursor.update(
                        pointer_pose.yaw,
                        pointer_pose.pitch,
                        screen_bounds=(0, 0, sw - 1, sh - 1),
                    )
                    cursor.x, cursor.y = cx, cy
                else:
                    cx, cy = cursor.update(
                        pointer_pose.yaw,
                        pointer_pose.pitch,
                        now,
                    )
            else:
                cx, cy = cursor.update(pose.yaw, pose.pitch)
            if control_enabled:
                if not mouth_lock:
                    if expression_leash_active:
                        anchor_x, anchor_y = smooth_mouse.position()
                        if not expression_intent_leash.active:
                            expression_intent_leash.begin(
                                anchor_x,
                                anchor_y,
                                pose.yaw,
                                pose.pitch,
                            )
                        smile_evidence = (
                            signals.smile_score - SMILE_INTENT_SCORE
                        ) / max(1e-6, gestures.smile.config.trigger_score - SMILE_INTENT_SCORE)
                        leash_radius = SPEED_MODES[control_mode].expression_radius_px
                        cx, cy = expression_intent_leash.apply(
                            cx,
                            cy,
                            pose.yaw,
                            pose.pitch,
                            now,
                            outer_radius_px=leash_radius,
                            evidence=smile_evidence,
                            # Once facial evidence is meaningful, a large
                            # fitted-pose change is more likely cheek/lip
                            # deformation than intentional head movement.
                            escape_allowed=smile_evidence < 0.25,
                        )
                        cursor.x, cursor.y = cx, cy
                        if medium_cursor.active:
                            medium_cursor.x, medium_cursor.y = cx, cy
                    elif wide_leash_active:
                        anchor_x, anchor_y = smooth_mouse.position()
                        if not wide_intent_leash.active:
                            wide_intent_leash.begin(
                                anchor_x,
                                anchor_y,
                                pose.yaw,
                                pose.pitch,
                            )
                        evidence = (
                            signals.mouth_ratio - wide_commands.config.intent_ratio
                        ) / max(
                            1e-6,
                            wide_commands.config.trigger_ratio
                            - wide_commands.config.intent_ratio,
                        )
                        leash_radius = SPEED_MODES[control_mode].wide_radius_px
                        cx, cy = wide_intent_leash.apply(
                            cx,
                            cy,
                            pose.yaw,
                            pose.pitch,
                            now,
                            outer_radius_px=leash_radius,
                            evidence=evidence,
                        )
                        cursor.x, cursor.y = cx, cy
                        if medium_cursor.active:
                            medium_cursor.x, medium_cursor.y = cx, cy
                    if mouse.double_click_pending and pending_double_anchor is not None:
                        smooth_mouse.set_target(*pending_double_anchor)
                    else:
                        smooth_mouse.set_target(cx, cy)
                if (
                    wide_event == "drag_start"
                    and tutorial_reader is not None
                    and tutorial_reader.lesson != "drag"
                ):
                    wide_commands.reset()
                    flash_state = "GESTURE CANCELLED"
                    click_flash_until = now + 0.45
                    if tutorial_result_path is not None:
                        write_tutorial_result(
                            tutorial_result_path,
                            event="too_long",
                        )
                elif wide_event == "drag_start":
                    pointer_position = mouse.position()
                    preview_hit_zone = preview_window_hit_zone(pointer_position)
                    tutorial_drag_allowed = bool(
                        tutorial_reader is None
                        or (
                            tutorial_reader.lesson == "drag"
                            and tutorial_reader.point_is_target(mouse.position())
                        )
                    )
                    if preview_hit_zone == "caption":
                        outer = preview_window_rect()
                        if outer is None:
                            wide_commands.reset()
                        else:
                            preview_window_dragging = True
                            preview_window_drag_offset = (
                                pointer_position[0] - outer[0],
                                pointer_position[1] - outer[1],
                            )
                            flash_state = "DRAG START"
                            click_flash_until = now + 0.35
                            print("开始移动摄像头窗口", flush=True)
                    elif preview_hit_zone == "client":
                        wide_commands.reset()
                        flash_state = "PREVIEW - NO DRAG"
                        click_flash_until = now + 0.75
                        print(
                            "摄像头画面不接受长按；请长按上方标题栏移动窗口",
                            flush=True,
                        )
                        if tutorial_result_path is not None:
                            write_tutorial_result(
                                tutorial_result_path,
                                event="outside",
                            )
                    elif not tutorial_drag_allowed:
                        wide_commands.reset()
                        flash_state = "TUTORIAL TARGET"
                        click_flash_until = now + 0.55
                        if tutorial_result_path is not None:
                            write_tutorial_result(
                                tutorial_result_path,
                                event="outside",
                            )
                    elif mouse.left_down():
                        flash_state = "DRAG START"
                        click_flash_until = now + 0.35
                        if tutorial_result_path is not None:
                            write_tutorial_result(
                                tutorial_result_path,
                                event="drag_start",
                                mode=control_mode,
                                dragging=True,
                            )
                        print("张嘴第三阶段开始拖拽")
                    else:
                        wide_commands.reset()
                elif wide_event == "drag_stop":
                    if preview_window_dragging:
                        preview_window_dragging = False
                        preview_window_drag_offset = None
                        print("摄像头窗口移动结束", flush=True)
                    else:
                        mouse.left_up()
                    flash_state = "DROP"
                    click_flash_until = now + 0.35
                    if tutorial_result_path is not None:
                        write_tutorial_result(
                            tutorial_result_path,
                            event="drag_stop",
                            mode=control_mode,
                            dragging=False,
                        )
                    print("拖拽中张嘴第一阶段结束拖拽")
                if whistle_event == "right_click" and whistle_was_owner:
                    tutorial_right_allowed = bool(
                        tutorial_reader is not None
                        and tutorial_reader.lesson == "right"
                        and tutorial_reader.point_is_target(mouse.position())
                    )
                    should_right_click = (
                        tutorial_right_allowed
                        if tutorial_reader is not None
                        else True
                    )
                    if should_right_click and mouse.right_click():
                        flash_state = "RIGHT CLICK"
                        click_flash_until = now + 0.35
                        print("吹口哨嘴型右键")
                        if tutorial_result_path is not None:
                            write_tutorial_result(
                                tutorial_result_path,
                                event="right_click",
                                mode=control_mode,
                                dragging=wide_commands.dragging,
                            )
                    elif tutorial_reader is not None and tutorial_result_path is not None:
                        write_tutorial_result(
                            tutorial_result_path,
                            event="outside",
                            mode=control_mode,
                            dragging=wide_commands.dragging,
                        )
                if wide_event == "click":
                    tutorial_target_allowed = bool(
                        tutorial_reader is not None
                        and tutorial_policy is not None
                        and tutorial_policy.allow_system_click
                        and tutorial_reader.point_is_target(mouse.position())
                    )
                    tutorial_control_allowed = bool(
                        tutorial_reader is not None
                        and tutorial_reader.point_is_control(mouse.position())
                    )
                    should_click = (
                        tutorial_target_allowed
                        or tutorial_control_allowed
                        if tutorial_reader is not None
                        else True
                    )
                    if should_click and mouse.left_click():
                        flash_state = "GAME CLICK" if game_click_mode else "CLICK"
                        click_flash_until = now + 0.35
                        if (
                            tutorial_result_path is not None
                            and not tutorial_control_allowed
                        ):
                            write_tutorial_result(
                                tutorial_result_path,
                                event="click",
                            )
                        print(
                            "游戏快速点击"
                            if game_click_mode
                            else "张嘴第一阶段后松嘴单击"
                        )
                    elif tutorial_reader is not None:
                        flash_state = "TUTORIAL TARGET"
                        click_flash_until = now + 0.55
                        if tutorial_result_path is not None:
                            write_tutorial_result(
                                tutorial_result_path,
                                event="outside",
                            )
                elif wide_event == "double_click":
                    # Stop the high-rate mover before click one, then keep
                    # click two on the same pixel for the whole 60 ms gap.
                    # Otherwise Explorer can receive two valid single clicks
                    # at slightly different locations.
                    double_anchor = mouse.position()
                    tutorial_double_allowed = bool(
                        tutorial_reader is not None
                        and tutorial_policy is not None
                        and tutorial_policy.allow_system_click
                        and tutorial_reader.point_is_target(double_anchor)
                    )
                    tutorial_double_control = bool(
                        tutorial_reader is not None
                        and tutorial_reader.point_is_control(double_anchor)
                    )
                    should_double = (
                        tutorial_double_allowed or tutorial_double_control
                        if tutorial_reader is not None
                        else True
                    )
                    if not should_double:
                        flash_state = "TUTORIAL TARGET"
                        click_flash_until = now + 0.55
                        if tutorial_result_path is not None:
                            write_tutorial_result(
                                tutorial_result_path,
                                event="outside",
                            )
                    elif tutorial_double_control:
                        # Navigation controls always receive one click even if
                        # the user held the gesture into the second ring.
                        mouse.left_click()
                    elif double_anchor is not None:
                        smooth_mouse.reset(*double_anchor)
                        if mouse.begin_double_click(now):
                            pending_double_anchor = double_anchor
                elif wide_event == "cancel":
                    flash_state = "GESTURE CANCELLED"
                    click_flash_until = now + 0.55
                    print(
                        "张嘴动作未完成，已取消 "
                        f"progress={wide_commands.last_event_elapsed:.3f}s "
                        f"jaw={wide_commands.last_event_ratio:.3f} "
                        f"release={wide_commands.last_release_duration:.3f}s",
                        flush=True,
                    )
                gestures.finish(signals, wide_commands, decision, whistle_event)
            elif args.move:
                mouse.move_to(cx, cy)
        else:
            missing_seconds = (
                max(0.0, now - face_lost_at)
                if face_lost_at is not None
                else 0.0
            )
            if missing_seconds >= 0.35:
                if wide_commands.reset():
                    if preview_window_dragging:
                        preview_window_dragging = False
                        preview_window_drag_offset = None
                    else:
                        mouse.left_up()
                    if tutorial_result_path is not None:
                        write_tutorial_result(
                            tutorial_result_path,
                            event="drag_cancelled",
                            mode=control_mode,
                            dragging=False,
                        )
                gestures.owner = None
            # A single missed landmark frame must not erase a command after
            # the HUD has promised it. Sustained loss still cancels safely.
            if missing_seconds >= 0.35:
                gestures.whistle.reset()
                gestures.smile.reset()
                wide_intent_leash.reset()
                expression_intent_leash.reset()
                expression_pose_bridge.reset()
                gestures.owner = None
                smile_cycle_origin_mode = None
                mode_reanchor_window.reset()
            if smooth_mouse is not None:
                smooth_mouse.freeze()

        if preview_window_dragging and not wide_commands.dragging:
            preview_window_dragging = False
            preview_window_drag_offset = None
        elif preview_window_dragging:
            move_preview_from_pointer(mouse.position(), preview_window_drag_offset)

        feedback = GestureFeedback.capture(
            now, wide_commands, gestures.whistle, gestures.smile,
            smile_cycle_origin_mode or control_mode,
        )
        # A reanchor notice must take priority over "dragging" on both displays.
        show_drag = (
            feedback.dragging
            and pending_mode_reanchor is None
            and not mode_switched
            and not mode_reanchor_applied
        )
        if magnifier is not None:
            if cursor.fine_active and not medium_cursor.active:
                magnifier.show(
                    *smooth_mouse.position(),
                    click_progress=feedback.click,
                    double_progress=feedback.double,
                    drag_progress=feedback.drag,
                    dragging=show_drag,
                )
            else:
                magnifier.hide()

        feedback.draw_preview(frame, landmarks)
        if args.control and not calibrated:
            if pose.valid and calibration_started_at is not None:
                remaining = max(0.0, calibration_seconds - (now - calibration_started_at))
                state = f"CALIBRATING CENTER {remaining:.1f}s"
            else:
                state = "CALIBRATING - LOOK FORWARD"
        elif args.control and calibrated and now < pose_resume_until:
            state = "RESUMING - HOLD STILL"
        elif args.control and calibrated and now < control_ready_at:
            state = f"ARMING {control_ready_at - now:.1f}s"
        elif args.control and pending_mode_reanchor is not None:
            state = reanchor_notice_state(
                pose.yaw,
                pose.pitch,
                gesture_neutral_yaw,
                gesture_neutral_pitch,
            )
        elif args.control and now < click_flash_until:
            state = flash_state
        elif args.control:
            state = feedback.control_state(control_mode, game_click_mode, pose.valid)
        else:
            state = "OK" if pose.valid else "NO FACE"
        if not pose.valid:
            camera_status, camera_status_kind = "未识别人脸", "error"
        elif not calibrated:
            camera_status, camera_status_kind = "正在校准", "wait"
        elif pending_mode_reanchor is not None or now < pose_resume_until:
            camera_status, camera_status_kind = "等待稳定", "wait"
        else:
            camera_status, camera_status_kind = "追踪正常", "ok"
        if camera_debug:
            feedback.draw_debug(
                frame, state, pose, signals, control_mode if args.control else None,
                (cursor.x / sw, cursor.y / sh),
            )
        if status_overlay is not None:
            feedback.show_overlay(
                status_overlay, state, smooth_mouse.position(),
                reanchoring=pending_mode_reanchor is not None,
                show_drag=show_drag,
            )
        if smooth_mouse is not None and now >= next_mouse_diagnostic_at:
            log_mouse(smooth_mouse.diagnostics(), now, frame_gap_ms, status_overlay)
            log_expression(
                signals, feedback, pose=pose, upper_pose=upper_pose, pointer_pose=pointer_pose,
                neutral=(gesture_neutral_yaw, gesture_neutral_pitch),
                upper_active=expression_pose_bridge.active,
                owner=gestures.owner,
                wide_engaged=wide_commands.engaged,
                smile_engaged=smile_engaged,
            )
            if status_overlay is not None:
                hud_transitions = status_overlay.drain_diagnostic_transitions()
                if hud_transitions:
                    print(
                        "[HUD诊断] " + " -> ".join(hud_transitions),
                        flush=True,
                    )
            next_mouse_diagnostic_at = now + 0.50
        logic_ms = (time.perf_counter() - logic_started) * 1000.0
        display_frame = camera_skin.compose(
            frame,
            status=camera_status,
            status_kind=camera_status_kind,
            speed=SPEED_MODES[control_mode].label,
            click_mode="游戏快速" if game_click_mode else "日常操作",
            hover_zone=preview_interaction.hover_zone,
        )
        display_h, display_w = display_frame.shape[:2]
        _PREVIEW_IMAGE_SIZE = (display_w, display_h)
        preview_interaction.set_image_size(display_w, display_h)
        imshow_started = time.perf_counter()
        cv2.imshow(WINDOW_NAME, display_frame)
        imshow_ms = (time.perf_counter() - imshow_started) * 1000.0
        window_created = True

        wait_key_started = time.perf_counter()
        key = cv2.waitKey(1) & 0xFF
        if not window_title_set:
            window_title_set = set_unicode_window_title()
        if window_title_set and not preview_chrome_ready:
            preview_chrome_ready = make_preview_borderless()
            if preview_chrome_ready:
                cv2.resizeWindow(WINDOW_NAME, display_w, display_h)
        if tutorial_reader is not None and window_title_set and not preview_window_placed:
            preview_window_placed = place_preview_inside_work_area()
        wait_key_ms = (time.perf_counter() - wait_key_started) * 1000.0
        loop_ms = (time.perf_counter() - loop_started) * 1000.0
        log_slow_frame(
            frame_gap_ms=frame_gap_ms, loop_ms=loop_ms, capture_ms=capture_ms,
            inference_ms=inference_ms, logic_ms=logic_ms, imshow_ms=imshow_ms,
            wait_key_ms=wait_key_ms,
        )
        try:
            if cv2.getWindowProperty(WINDOW_NAME, cv2.WND_PROP_VISIBLE) < 1:
                break
        except cv2.error:
            break
        if key == ord("q"):
            break
        if key == ord("d"):
            camera_debug = not camera_debug
            print("摄像头调试信息：" + ("开启" if camera_debug else "关闭"), flush=True)
        if key == 27 and tutorial_reader is not None:  # Escape
            break
        if key == ord("c"):
            if args.control:
                smooth_mouse.freeze()
                calibrated = False
                calibration_started_at = None
                calibration_yaw.clear()
                calibration_pitch.clear()
                control_ready_at = float("inf")
            else:
                cursor.calibrate(pose.yaw, pose.pitch)
            if wide_commands.reset():
                mouse.left_up()
            gestures.whistle.reset()
            gestures.smile.reset()
            wide_intent_leash.reset()
            expression_intent_leash.reset()
            expression_pose_bridge.reset()
            gestures.owner = None
            signal_tracker.reset()
            if medium_cursor.active:
                medium_cursor.exit()
            control_mode = FAST
            smile_cycle_origin_mode = None
            pending_mode_reanchor = None
            mode_reanchor_window.reset()
            print("正在重新采样稳定头姿……" if args.control else "已重新校准")

    if manager is not None:
        manager.release()
    elif cap is not None:
        cap.release()
    if smooth_mouse is not None:
        smooth_mouse.close()
    if wide_commands.dragging or mouse.left_held:
        mouse.left_up()
    if magnifier is not None:
        magnifier.close()
    if status_overlay is not None:
        status_overlay.close()
    landmarker.close()
    cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
