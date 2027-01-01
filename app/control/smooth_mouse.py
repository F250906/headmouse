"""High-rate positional cursor rendering for low-rate camera targets."""

from __future__ import annotations

import ctypes
import math
import multiprocessing
import os
import time

from app.control.windows_mouse import WindowsMouse


class PositionInterpolator:
    """A bounded first-order position interpolator with no overshoot or drift."""

    def __init__(self, x: float, y: float, time_constant: float = 0.012) -> None:
        self.x = float(x)
        self.y = float(y)
        self.target_x = float(x)
        self.target_y = float(y)
        self.time_constant = max(0.001, float(time_constant))
        self._last_time: float | None = None

    def reset(self, x: float, y: float, now: float | None = None) -> None:
        self.x = self.target_x = float(x)
        self.y = self.target_y = float(y)
        self._last_time = now

    def set_target(self, x: float, y: float) -> None:
        self.target_x = float(x)
        self.target_y = float(y)

    def freeze(self) -> tuple[float, float]:
        self.target_x = self.x
        self.target_y = self.y
        return self.x, self.y

    def step(self, now: float) -> tuple[float, float]:
        if self._last_time is None:
            self._last_time = now
            return self.x, self.y
        dt = max(0.0, min(0.05, now - self._last_time))
        self._last_time = now
        dx = self.target_x - self.x
        dy = self.target_y - self.y
        if dx * dx + dy * dy <= 0.75 * 0.75:
            self.x, self.y = self.target_x, self.target_y
            return self.x, self.y
        alpha = 1.0 - math.exp(-dt / self.time_constant)
        self.x += dx * alpha
        self.y += dy * alpha
        return self.x, self.y


def _enable_process_dpi_awareness() -> int:
    """Return -1 off Windows, 0 unaware, 1 system-aware, or 2 per-monitor."""
    if os.name != "nt":
        return -1

    user32 = ctypes.WinDLL("user32", use_last_error=True)

    def current_awareness() -> int:
        try:
            get_context = user32.GetThreadDpiAwarenessContext
            get_context.argtypes = []
            get_context.restype = ctypes.c_void_p
            get_awareness = user32.GetAwarenessFromDpiAwarenessContext
            get_awareness.argtypes = [ctypes.c_void_p]
            get_awareness.restype = ctypes.c_int
            value = int(get_awareness(get_context()))
            return value if value in (0, 1, 2) else 0
        except (AttributeError, OSError):
            return 0

    # A spawned process does not inherit its parent's DPI-awareness mode.
    # Set this before constructing WindowsMouse or calling any coordinate API.
    try:
        set_context = user32.SetProcessDpiAwarenessContext
        set_context.argtypes = [ctypes.c_void_p]
        set_context.restype = ctypes.c_bool
        per_monitor_v2 = ctypes.c_void_p(-4 & ((1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1))
        if set_context(per_monitor_v2):
            awareness = current_awareness()
            return awareness if awareness > 0 else 2
    except (AttributeError, OSError):
        pass

    awareness = current_awareness()
    if awareness > 0:
        return awareness

    try:
        set_aware = user32.SetProcessDPIAware
        set_aware.argtypes = []
        set_aware.restype = ctypes.c_bool
        if set_aware():
            awareness = current_awareness()
            return awareness if awareness > 0 else 1
    except (AttributeError, OSError):
        pass
    return current_awareness()


def _raise_mouse_process_priority() -> int:
    """Use ABOVE_NORMAL priority and return the effective Win32 class."""
    if os.name != "nt":
        return -1
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        kernel32.SetPriorityClass.restype = ctypes.c_bool
        kernel32.GetPriorityClass.argtypes = [ctypes.c_void_p]
        kernel32.GetPriorityClass.restype = ctypes.c_uint
        process = kernel32.GetCurrentProcess()
        above_normal_priority_class = 0x00008000
        kernel32.SetPriorityClass(process, above_normal_priority_class)
        return int(kernel32.GetPriorityClass(process))
    except (AttributeError, OSError):
        return 0

def _mouse_process_main(shared, lock, stop, rate_hz: float, mouse_factory) -> None:
    """Run interpolation outside MediaPipe's Python process/GIL."""
    dpi_awareness = _enable_process_dpi_awareness()
    priority_class = _raise_mouse_process_priority()
    with lock:
        shared[9] = float(dpi_awareness)
        shared[10] = float(priority_class)
        if os.name == "nt" and dpi_awareness <= 0:
            # Do not silently emit virtualized coordinates.  The parent sees
            # both the failure flag and process exit, then uses its DPI-aware
            # camera-rate SetCursorPos fallback.
            shared[6] = 1.0
            return
    mouse = mouse_factory()
    with lock:
        start_x, start_y = float(shared[0]), float(shared[1])
        command_serial = int(shared[4])
    interpolator = PositionInterpolator(start_x, start_y)
    interpolator.reset(start_x, start_y, time.monotonic())
    period = 1.0 / max(30.0, rate_hz)
    deadline = time.perf_counter()

    while not stop.is_set():
        now = time.monotonic()
        with lock:
            parent_owns_output = bool(shared[11])
            target_x, target_y = float(shared[2]), float(shared[3])
            new_serial = int(shared[4])
            if new_serial != command_serial:
                interpolator.reset(float(shared[0]), float(shared[1]), now)
                command_serial = new_serial
            interpolator.set_target(target_x, target_y)
            if parent_owns_output:
                # Keep the child heartbeat alive while the camera process owns
                # output. It may resume only after the parent atomically clears
                # this flag and increments the reset serial.
                shared[5] = now
        if parent_owns_output:
            deadline += period
            delay = deadline - time.perf_counter()
            if delay > 0:
                stop.wait(delay)
            else:
                deadline = time.perf_counter()
            continue
        before = (interpolator.x, interpolator.y)
        x, y = interpolator.step(now)
        moved = abs(x - before[0]) >= 0.25 or abs(y - before[1]) >= 0.25
        if moved:
            output_ok = mouse.move_to(x, y)
        else:
            output_ok = True
        with lock:
            shared[0], shared[1] = x, y
            shared[5] = time.monotonic()
            shared[6] = 0.0 if output_ok else 1.0
            if moved:
                shared[7] += 1.0
                if output_ok:
                    shared[8] += 1.0
            shared[12] = float(mouse.cursor_restore_attempts)
            shared[13] = float(mouse.clip_release_attempts)
            shared[14] = float(mouse.last_move_error)
            shared[15] = float(mouse.input_mode_recovery_attempts)
            shared[16] = float(mouse.capture_cancel_attempts)

        deadline += period
        delay = deadline - time.perf_counter()
        if delay > 0:
            stop.wait(delay)
        else:
            deadline = time.perf_counter()


class SmoothMouseMover:
    """Render camera-rate targets in a GIL-independent 120 Hz process."""

    def __init__(
        self, mouse: WindowsMouse, rate_hz: float = 120.0, *, mouse_factory=WindowsMouse
    ) -> None:
        # A spawned worker creates its own output device, including in tests.
        self._mouse_factory = mouse_factory
        self.mouse = mouse
        start = mouse.position() or (0, 0)
        context = multiprocessing.get_context("spawn")
        self._context = context
        self._rate_hz = float(rate_hz)
        self._fallback_failures = 0
        self._restart_count = 0
        self._last_restart_at = 0.0
        self._actual_mismatch_since: float | None = None
        self._external_rebound_recoveries = 0
        self._external_rebound_active = False
        self._external_match_since: float | None = None
        # current x/y, target x/y, command serial, heartbeat, output failure,
        # SetCursorPos attempts/successful calls, DPI-awareness, priority class,
        # output owner (0 child / 1 parent fallback), cursor restore attempts,
        # ClipCursor releases, last Win32 movement error
        self._shared = context.Array(
            "d",
            [
                float(start[0]),
                float(start[1]),
                float(start[0]),
                float(start[1]),
                0.0,
                time.monotonic(),
                0.0,
                0.0,
                0.0,
                -9.0,
                -9.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
            ],
            lock=False,
        )
        self._lock = context.Lock()
        self._stop = context.Event()
        self._process = self._new_process()
        self._process.start()

    def _new_process(self):
        return self._context.Process(
            target=_mouse_process_main,
            args=(self._shared, self._lock, self._stop, self._rate_hz, self._mouse_factory),
            name="smooth-mouse",
            daemon=True,
        )

    def _restart_output_process(self, x: float, y: float) -> None:
        """Recreate a live-but-unusable Win32 output worker."""
        now = time.monotonic()
        if now - self._last_restart_at < 1.0:
            return
        self._last_restart_at = now
        old_process = self._process
        old_stop = self._stop
        old_stop.set()
        old_process.join(timeout=0.15)
        if old_process.is_alive():
            old_process.terminate()
            old_process.join(timeout=0.15)
        self._stop = self._context.Event()
        with self._lock:
            self._shared[0] = self._shared[2] = float(x)
            self._shared[1] = self._shared[3] = float(y)
            self._shared[4] += 1.0
            self._shared[5] = now
            self._shared[6] = 0.0
            self._shared[11] = 0.0
            self._shared[14] = 0.0
        self._process = self._new_process()
        self._process.start()
        self._restart_count += 1
        self._fallback_failures = 0

    def _reset_shared(
        self,
        x: float,
        y: float,
        *,
        parent_owns_output: bool | None = None,
    ) -> None:
        with self._lock:
            self._shared[0] = self._shared[2] = float(x)
            self._shared[1] = self._shared[3] = float(y)
            self._shared[4] += 1.0
            if parent_owns_output is not None:
                self._shared[11] = 1.0 if parent_owns_output else 0.0

    def reset(self, x: float, y: float) -> None:
        self._actual_mismatch_since = None
        self._reset_shared(x, y)

    def set_target(self, x: float, y: float) -> None:
        now = time.monotonic()
        with self._lock:
            heartbeat = float(self._shared[5])
            output_failed = bool(self._shared[6])
            expected = (float(self._shared[0]), float(self._shared[1]))

        # A stale touch/pointer sequence can accept SetCursorPos and then put
        # the cursor back after move_to() has already verified success. Detect
        # that rebound across frames instead of trusting one immediate read.
        actual = self.mouse.position()
        actual_mismatch = bool(
            actual is not None
            and math.hypot(actual[0] - expected[0], actual[1] - expected[1]) > 12.0
        )
        if actual_mismatch:
            if self._actual_mismatch_since is None:
                self._actual_mismatch_since = now
        else:
            self._actual_mismatch_since = None
        external_rebound = bool(
            self._actual_mismatch_since is not None
            and now - self._actual_mismatch_since >= 0.12
        )
        if external_rebound:
            self._external_rebound_active = True
        if self._external_rebound_active:
            self._reset_shared(x, y, parent_owns_output=True)
            with self._lock:
                # A stale touch sequence is external to the worker. Keep the
                # healthy child paused instead of restarting it repeatedly.
                self._shared[6] = 0.0
            if actual_mismatch:
                self._external_match_since = None
                recover = getattr(self.mouse, "recover_stale_pointer_mode", None)
                if recover is not None and recover():
                    self._external_rebound_recoveries += 1
                self.mouse.move_to(x, y)
            else:
                parent_ok = self.mouse.move_to(x, y)
                if parent_ok:
                    if self._external_match_since is None:
                        self._external_match_since = now
                    elif now - self._external_match_since >= 0.18:
                        with self._lock:
                            self._shared[11] = 0.0
                        self._external_rebound_active = False
                        self._external_match_since = None
                        self._actual_mismatch_since = None
                else:
                    self._external_match_since = None
            return

        process_stalled = now - heartbeat > 0.20
        if not self._process.is_alive() or process_stalled or output_failed:
            # Transfer ownership before using the reliable camera-rate fallback
            # so a recovering child cannot race the parent with stale output.
            self._reset_shared(x, y, parent_owns_output=True)
            fallback_ok = self.mouse.move_to(x, y)
            if fallback_ok:
                self._fallback_failures = 0
                # A single child SetCursorPos failure used to remain latched
                # forever: the parent could recover the cursor but shared[6]
                # stayed true, so every later frame remained in fallback.
                # Clear the latch after a verified parent write. If the child
                # is already responsive, atomically hand output back now;
                # otherwise its paused heartbeat will make the next frame do
                # the existing safe handoff below.
                with self._lock:
                    self._shared[6] = 0.0
                    if self._process.is_alive() and not process_stalled:
                        self._shared[11] = 0.0
            else:
                self._fallback_failures += 1
                if self._fallback_failures >= 3:
                    self._restart_output_process(x, y)
            return
        with self._lock:
            if bool(self._shared[11]):
                # The child has resumed its heartbeat while paused. Hand it the
                # exact fallback position and target in one atomic transition.
                self._shared[0] = self._shared[2] = float(x)
                self._shared[1] = self._shared[3] = float(y)
                self._shared[4] += 1.0
                self._shared[11] = 0.0
            else:
                self._shared[2], self._shared[3] = float(x), float(y)

    def freeze(self) -> tuple[float, float]:
        with self._lock:
            x, y = float(self._shared[0]), float(self._shared[1])
        self._reset_shared(x, y)
        return x, y

    def position(self) -> tuple[float, float]:
        with self._lock:
            return float(self._shared[0]), float(self._shared[1])

    @property
    def healthy(self) -> bool:
        with self._lock:
            heartbeat = float(self._shared[5])
            output_failed = bool(self._shared[6])
            dpi_awareness = int(self._shared[9])
        dpi_ready = dpi_awareness in (1, 2) if os.name == "nt" else dpi_awareness == -1
        return (
            self._process.is_alive()
            and time.monotonic() - heartbeat <= 0.20
            and not output_failed
            and dpi_ready
        )

    def diagnostics(self) -> dict[str, object]:
        """Return a read-only snapshot; this does not alter cursor behavior."""
        now = time.monotonic()
        with self._lock:
            current = (float(self._shared[0]), float(self._shared[1]))
            target = (float(self._shared[2]), float(self._shared[3]))
            heartbeat_age = max(0.0, now - float(self._shared[5]))
            output_failed = bool(self._shared[6])
            attempts = int(self._shared[7])
            successes = int(self._shared[8])
            dpi_awareness = int(self._shared[9])
            priority_class = int(self._shared[10])
            parent_owns_output = bool(self._shared[11])
            child_cursor_restores = int(self._shared[12])
            child_clip_releases = int(self._shared[13])
            child_move_error = int(self._shared[14])
            child_input_recoveries = int(self._shared[15])
            child_capture_cancels = int(self._shared[16])
        cursor_info_reader = getattr(self.mouse, "cursor_info", None)
        cursor_info = cursor_info_reader() if cursor_info_reader is not None else None
        parent_cursor_restores = int(
            getattr(self.mouse, "cursor_restore_attempts", 0)
        )
        parent_clip_releases = int(
            getattr(self.mouse, "clip_release_attempts", 0)
        )
        parent_move_error = int(getattr(self.mouse, "last_move_error", 0))
        return {
            "alive": self._process.is_alive(),
            "pid": self._process.pid,
            "exitcode": self._process.exitcode,
            "heartbeat_age": heartbeat_age,
            "output_failed": output_failed,
            "attempts": attempts,
            "successes": successes,
            "dpi_awareness": dpi_awareness,
            "priority_class": priority_class,
            "output_owner": "parent" if parent_owns_output else "child",
            "current": current,
            "target": target,
            "actual": self.mouse.position(),
            "cursor_visible": None if cursor_info is None else cursor_info[0],
            "cursor_handle": None if cursor_info is None else cursor_info[1],
            "cursor_restores": (
                child_cursor_restores + parent_cursor_restores
            ),
            "clip_releases": child_clip_releases + parent_clip_releases,
            "move_error": parent_move_error or child_move_error,
            "clip_rect": getattr(self.mouse, "clip_rect", lambda: None)(),
            "output_restarts": self._restart_count,
            "external_rebounds": self._external_rebound_recoveries,
            "input_recoveries": child_input_recoveries + int(
                getattr(self.mouse, "input_mode_recovery_attempts", 0)
            ),
            "capture_cancels": child_capture_cancels + int(
                getattr(self.mouse, "capture_cancel_attempts", 0)
            ),
        }

    def close(self) -> None:
        self._stop.set()
        self._process.join(timeout=0.75)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(timeout=0.25)

