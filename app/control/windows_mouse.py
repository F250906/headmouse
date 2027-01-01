"""Minimal Win32 mouse output used by the hands-free controller."""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes


INPUT_MOUSE = 0
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000
CURSOR_SHOWING = 0x00000001
WM_CANCELMODE = 0x001F
SMTO_ABORTIFHUNG = 0x0002
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _InputUnion(ctypes.Union):
    _fields_ = [("mi", _MouseInput)]


class _Input(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = [("type", wintypes.DWORD), ("data", _InputUnion)]


class _Point(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _Rect(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _CursorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hCursor", wintypes.HANDLE),
        ("ptScreenPos", _Point),
    ]


class _GuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", _Rect),
    ]


def absolute_mouse_coordinate(value: float, origin: int, size: int) -> int:
    """Map a virtual-desktop pixel coordinate to Win32's 0..65535 range."""
    if size <= 1:
        return 0
    relative = max(0.0, min(float(size - 1), float(value) - float(origin)))
    return int(round(relative * 65535.0 / float(size - 1)))


class WindowsMouse:
    def __init__(self) -> None:
        self.available = os.name == "nt"
        self._user32 = None
        self._left_held = False
        self._cursor_restore_attempts = 0
        self._clip_release_attempts = 0
        self._last_move_error = 0
        self._stuck_move_count = 0
        self._input_mode_recovery_attempts = 0
        self._capture_cancel_attempts = 0
        self._last_input_recovery_at = 0.0
        self._second_click_due: float | None = None
        if self.available:
            self._user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
            self._user32.SetCursorPos.restype = wintypes.BOOL
            self._user32.GetCursorPos.argtypes = [ctypes.POINTER(_Point)]
            self._user32.GetCursorPos.restype = wintypes.BOOL
            self._user32.GetCursorInfo.argtypes = [ctypes.POINTER(_CursorInfo)]
            self._user32.GetCursorInfo.restype = wintypes.BOOL
            self._user32.GetSystemMetrics.argtypes = [ctypes.c_int]
            self._user32.GetSystemMetrics.restype = ctypes.c_int
            self._user32.GetClipCursor.argtypes = [ctypes.POINTER(_Rect)]
            self._user32.GetClipCursor.restype = wintypes.BOOL
            self._user32.ClipCursor.argtypes = [ctypes.POINTER(_Rect)]
            self._user32.ClipCursor.restype = wintypes.BOOL
            self._user32.SendInput.argtypes = [
                wintypes.UINT,
                ctypes.POINTER(_Input),
                ctypes.c_int,
            ]
            self._user32.SendInput.restype = wintypes.UINT
            self._user32.GetForegroundWindow.argtypes = []
            self._user32.GetForegroundWindow.restype = wintypes.HWND
            self._user32.GetWindowThreadProcessId.argtypes = [
                wintypes.HWND,
                ctypes.POINTER(wintypes.DWORD),
            ]
            self._user32.GetWindowThreadProcessId.restype = wintypes.DWORD
            self._user32.GetGUIThreadInfo.argtypes = [
                wintypes.DWORD,
                ctypes.POINTER(_GuiThreadInfo),
            ]
            self._user32.GetGUIThreadInfo.restype = wintypes.BOOL
            self._user32.SendMessageTimeoutW.argtypes = [
                wintypes.HWND,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
                wintypes.UINT,
                wintypes.UINT,
                ctypes.POINTER(ctypes.c_size_t),
            ]
            self._user32.SendMessageTimeoutW.restype = wintypes.LPARAM

    def move_to(self, x: float, y: float) -> bool:
        if not self.available or self._user32 is None:
            return False
        target_x, target_y = int(x), int(y)
        ctypes.set_last_error(0)
        positioned = bool(self._user32.SetCursorPos(target_x, target_y))
        cursor = self.cursor_info()
        actual = self.position() if positioned else None
        position_matches = (
            actual is not None
            and abs(actual[0] - target_x) <= 2
            and abs(actual[1] - target_y) <= 2
        )
        needs_input_recovery = (
            not positioned
            or not position_matches
            or (cursor is not None and not cursor[0])
        )
        if needs_input_recovery:
            # Pointer-lock/capture APIs may leave ClipCursor active after a
            # browser page closes. In that state movement APIs can report
            # success while Windows clamps the pointer to the old clip edge.
            # Release only a clip that excludes our requested point.
            clip = self.clip_rect()
            target_is_clipped = bool(
                clip is not None
                and not (
                    clip[0] <= target_x < clip[2]
                    and clip[1] <= target_y < clip[3]
                )
            )
            if target_is_clipped and self.release_cursor_clip():
                self._clip_release_attempts += 1
                positioned = bool(self._user32.SetCursorPos(target_x, target_y))
                actual = self.position() if positioned else None
                if (
                    actual is not None
                    and abs(actual[0] - target_x) <= 2
                    and abs(actual[1] - target_y) <= 2
                ):
                    self._stuck_move_count = 0
                    self._last_move_error = 0
                    return True
            # Touch input can hide the glyph, and some browser/page input
            # states can reject or immediately neutralize SetCursorPos while
            # leaving a visible but frozen arrow. Absolute SendInput restores
            # mouse modality/output without the process-global ShowCursor
            # counter, then SetCursorPos preserves the exact requested pixel.
            left = int(self._user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
            top = int(self._user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
            width = int(self._user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
            height = int(self._user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
            movement = _Input(
                type=INPUT_MOUSE,
                mi=_MouseInput(
                    dx=absolute_mouse_coordinate(target_x, left, width),
                    dy=absolute_mouse_coordinate(target_y, top, height),
                    dwFlags=(
                        MOUSEEVENTF_MOVE
                        | MOUSEEVENTF_ABSOLUTE
                        | MOUSEEVENTF_VIRTUALDESK
                    ),
                ),
            )
            restored = self._user32.SendInput(
                1,
                ctypes.byref(movement),
                ctypes.sizeof(_Input),
            ) == 1
            if restored:
                self._cursor_restore_attempts += 1
                positioned = bool(self._user32.SetCursorPos(target_x, target_y))
            else:
                self._last_move_error = int(ctypes.get_last_error())
                return False
        if not positioned:
            self._last_move_error = int(ctypes.get_last_error())
            return False
        final_position = self.position()
        success = bool(
            final_position is not None
            and abs(final_position[0] - target_x) <= 2
            and abs(final_position[1] - target_y) <= 2
        )
        if success:
            self._stuck_move_count = 0
        elif final_position is not None and (
            abs(final_position[0] - target_x) > 2
            or abs(final_position[1] - target_y) > 2
        ):
            self._stuck_move_count += 1
            if self._stuck_move_count >= 2 and self.recover_stale_pointer_mode():
                positioned = bool(self._user32.SetCursorPos(target_x, target_y))
                final_position = self.position() if positioned else None
                success = bool(
                    final_position is not None
                    and abs(final_position[0] - target_x) <= 2
                    and abs(final_position[1] - target_y) <= 2
                )
                if success:
                    self._stuck_move_count = 0
        self._last_move_error = 0 if success else int(ctypes.get_last_error())
        return success

    def recover_stale_pointer_mode(self) -> bool:
        """Wake mouse modality, then cancel stale foreground capture if needed."""
        now = time.monotonic()
        if now - getattr(self, "_last_input_recovery_at", 0.0) < 0.35:
            return False
        self._last_input_recovery_at = now
        self._input_mode_recovery_attempts = (
            getattr(self, "_input_mode_recovery_attempts", 0) + 1
        )

        # A relative, button-free movement is closer to a physical mouse packet
        # than the absolute movement used for cursor placement. It makes
        # Windows leave touch-promoted pointer modality without clicking.
        nudge = _Input(
            type=INPUT_MOUSE,
            mi=_MouseInput(dx=1, dy=0, dwFlags=MOUSEEVENTF_MOVE),
        )
        self._user32.SendInput(1, ctypes.byref(nudge), ctypes.sizeof(_Input))

        foreground = self._user32.GetForegroundWindow()
        if not foreground:
            return True
        process_id = wintypes.DWORD()
        thread_id = self._user32.GetWindowThreadProcessId(
            foreground, ctypes.byref(process_id)
        )
        info = _GuiThreadInfo(cbSize=ctypes.sizeof(_GuiThreadInfo))
        capture = None
        if thread_id and self._user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)):
            capture = info.hwndCapture
        recipient = capture or foreground
        result = ctypes.c_size_t()
        sent = self._user32.SendMessageTimeoutW(
            recipient,
            WM_CANCELMODE,
            0,
            0,
            SMTO_ABORTIFHUNG,
            25,
            ctypes.byref(result),
        )
        if sent:
            self._capture_cancel_attempts = (
                getattr(self, "_capture_cancel_attempts", 0) + 1
            )
        return True

    def clip_rect(self) -> tuple[int, int, int, int] | None:
        if not self.available or self._user32 is None:
            return None
        getter = getattr(self._user32, "GetClipCursor", None)
        if getter is None:
            return None
        rect = _Rect()
        if not getter(ctypes.byref(rect)):
            return None
        return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)

    def release_cursor_clip(self) -> bool:
        if not self.available or self._user32 is None:
            return False
        release = getattr(self._user32, "ClipCursor", None)
        if release is None:
            return False
        return bool(release(None))

    def _send_buttons(self, *flags: int) -> bool:
        if not self.available or self._user32 is None:
            return False
        inputs = (_Input * len(flags))(
            *(
                _Input(type=INPUT_MOUSE, mi=_MouseInput(dwFlags=flag))
                for flag in flags
            )
        )
        sent = self._user32.SendInput(len(flags), inputs, ctypes.sizeof(_Input))
        return sent == len(flags)

    def left_click(self) -> bool:
        return self._send_buttons(MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)

    def left_down(self) -> bool:
        if self._left_held:
            return True
        if not self._send_buttons(MOUSEEVENTF_LEFTDOWN):
            return False
        self._left_held = True
        return True

    def left_up(self) -> bool:
        if not self._left_held:
            return True
        if not self._send_buttons(MOUSEEVENTF_LEFTUP):
            return False
        self._left_held = False
        return True

    @property
    def left_held(self) -> bool:
        return self._left_held

    def double_click(self) -> bool:
        if not self.left_click():
            return False
        # Two separate SendInput calls with a real interval are recognized more
        # reliably by Explorer and desktop apps than one four-event batch.
        time.sleep(0.06)
        return self.left_click()

    def begin_double_click(self, now: float, interval: float = 0.06) -> bool:
        """Send click one and schedule click two without blocking the caller."""
        if not self.left_click():
            return False
        self._second_click_due = float(now) + max(0.01, float(interval))
        return True

    def pump_double_click(self, now: float) -> bool | None:
        """Send a due second click; return None while nothing is due."""
        due = self._second_click_due
        if due is None or float(now) < due:
            return None
        self._second_click_due = None
        return self.left_click()

    @property
    def double_click_pending(self) -> bool:
        return self._second_click_due is not None

    def right_click(self) -> bool:
        return self._send_buttons(MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)

    def position(self) -> tuple[int, int] | None:
        if not self.available or self._user32 is None:
            return None
        point = _Point()
        if not self._user32.GetCursorPos(ctypes.byref(point)):
            return None
        return int(point.x), int(point.y)

    def cursor_info(self) -> tuple[bool, int] | None:
        """Return Windows visibility state and current cursor handle."""
        if not self.available or self._user32 is None:
            return None
        info = _CursorInfo(cbSize=ctypes.sizeof(_CursorInfo))
        if not self._user32.GetCursorInfo(ctypes.byref(info)):
            return None
        return bool(info.flags & CURSOR_SHOWING), int(info.hCursor or 0)

    @property
    def cursor_restore_attempts(self) -> int:
        return self._cursor_restore_attempts

    @property
    def clip_release_attempts(self) -> int:
        return getattr(self, "_clip_release_attempts", 0)

    @property
    def last_move_error(self) -> int:
        return getattr(self, "_last_move_error", 0)

    @property
    def input_mode_recovery_attempts(self) -> int:
        return getattr(self, "_input_mode_recovery_attempts", 0)

    @property
    def capture_cancel_attempts(self) -> int:
        return getattr(self, "_capture_cancel_attempts", 0)
