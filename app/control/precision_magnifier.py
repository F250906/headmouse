"""Always-on-top desktop magnifier shown only during mouth precision mode."""

from __future__ import annotations

import ctypes
import os

import cv2
import numpy as np
from PIL import ImageGrab


class PrecisionMagnifier:
    # OpenCV's Windows title path is not reliably Unicode-aware. Keep an
    # ASCII key for OpenCV and set the visible caption through Win32.
    WINDOW = "HeadControlPrecisionZoom"
    DISPLAY_TITLE = "头控鼠标 · 放大镜"

    def __init__(self, screen_w: int, screen_h: int) -> None:
        self.screen_w = screen_w
        self.screen_h = screen_h
        self.visible = False
        self.crop_w = 120
        self.crop_h = 80
        self.output_w = 480
        self.output_h = 320
        self._hwnd: int | None = None

    def _apply_unicode_title(self) -> None:
        if os.name != "nt":
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.SetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        user32.SetWindowTextW.restype = ctypes.c_bool
        hwnd = user32.FindWindowW(None, self.WINDOW)
        if hwnd:
            user32.SetWindowTextW(hwnd, self.DISPLAY_TITLE)
            self._hwnd = int(hwnd)

    def _keep_topmost_click_through(self) -> None:
        if os.name != "nt":
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        hwnd = self._hwnd or user32.FindWindowW(None, self.DISPLAY_TITLE)
        if not hwnd:
            return
        gwl_exstyle = -20
        ws_ex_transparent = 0x00000020
        ws_ex_toolwindow = 0x00000080
        ws_ex_noactivate = 0x08000000
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long
        style = user32.GetWindowLongW(hwnd, gwl_exstyle)
        user32.SetWindowLongW(
            hwnd,
            gwl_exstyle,
            style | ws_ex_transparent | ws_ex_toolwindow | ws_ex_noactivate,
        )
        hwnd_topmost = ctypes.c_void_p(
            -1 & ((1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1)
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
        user32.SetWindowPos(hwnd, hwnd_topmost, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

    def show(
        self,
        x: float,
        y: float,
        *,
        click_progress: float = 0.0,
        double_progress: float = 0.0,
        drag_progress: float = 0.0,
        dragging: bool = False,
    ) -> None:
        cx, cy = int(x), int(y)
        left = max(0, min(self.screen_w - self.crop_w, cx - self.crop_w // 2))
        top = max(0, min(self.screen_h - self.crop_h, cy - self.crop_h // 2))
        image = ImageGrab.grab(
            bbox=(left, top, left + self.crop_w, top + self.crop_h),
            all_screens=False,
        )
        frame = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
        frame = cv2.resize(
            frame, (self.output_w, self.output_h), interpolation=cv2.INTER_CUBIC
        )
        center = (self.output_w // 2, self.output_h // 2)
        cv2.line(frame, (center[0] - 18, center[1]),
                 (center[0] + 18, center[1]), (0, 255, 255), 2)
        cv2.line(frame, (center[0], center[1] - 18),
                 (center[0], center[1] + 18), (0, 255, 255), 2)
        cv2.rectangle(frame, (0, 0), (self.output_w - 1, self.output_h - 1),
                      (0, 255, 255), 3)
        if dragging and drag_progress > 0:
            progress = drag_progress
            label = "HOLD OPEN TO DROP"
            color = (0, 255, 0)
        elif dragging:
            progress = 1.0
            label = "DRAGGING - OPEN TO DROP"
            color = (0, 255, 0)
        elif drag_progress > 0:
            progress = drag_progress
            label = "HOLD FOR DRAG"
            color = (0, 255, 0)
        elif double_progress > 0:
            progress = double_progress
            label = (
                "RELEASE FOR DOUBLE"
                if double_progress >= 1.0
                else "HOLD FOR DOUBLE"
            )
            color = (0, 140, 255)
        else:
            progress = click_progress
            label = (
                "RELEASE FOR CLICK"
                if click_progress >= 1.0
                else "HOLD FOR CLICK"
            )
            color = (0, 255, 255)
        if progress > 0:
            bar_y = self.output_h - 24
            cv2.rectangle(frame, (10, bar_y), (self.output_w - 10, bar_y + 14),
                          (40, 40, 40), -1)
            cv2.rectangle(frame, (10, bar_y),
                          (10 + int((self.output_w - 20) * progress), bar_y + 14),
                          color, -1)
            cv2.putText(frame, label, (12, bar_y - 7),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)

        if not self.visible:
            cv2.namedWindow(self.WINDOW, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(self.WINDOW, self.output_w, self.output_h)
            cv2.setWindowProperty(self.WINDOW, cv2.WND_PROP_TOPMOST, 1)
            self._apply_unicode_title()
            self.visible = True
        # Keep the magnifier on the side opposite the current target.
        window_x = 20 if cx > self.screen_w // 2 else self.screen_w - self.output_w - 20
        cv2.moveWindow(self.WINDOW, window_x, 40)
        cv2.imshow(self.WINDOW, frame)
        self._keep_topmost_click_through()

    def hide(self) -> None:
        if not self.visible:
            return
        try:
            cv2.destroyWindow(self.WINDOW)
        except cv2.error:
            pass
        self.visible = False
        self._hwnd = None

    def close(self) -> None:
        self.hide()

