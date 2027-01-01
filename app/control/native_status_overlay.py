"""Non-blocking native status HUD rendered in an independent process."""

from __future__ import annotations

import ctypes
import multiprocessing
import os
import pickle
import time

from app.control.speed_modes import LABEL_COLORS, RING_COLORS


_SNAPSHOT_CAPACITY = 4096
# A user releasing after one completed wide-mouth ring can produce a handful
# of verified frames just beyond the boundary before the release debounce
# settles.  That is useful to the recognizer, but too small to be meaningful
# visual progress: without hysteresis it makes the next complete-ring stack
# flash for one frame.  Delay only the presentation of a new ring; gesture
# timing and the eventual click/double-click/drag decision are unchanged.
_WIDE_NEXT_RING_VISUAL_THRESHOLD = 0.12


def overlay_width_for_text(
    text_width: int,
    *,
    minimum: int = 176,
    maximum: int = 360,
) -> int:
    """Reserve the ring column plus a DPI-safe margin for the full label."""
    # Tk font measurement can undershoot the painted Chinese glyph extent by
    # a few pixels on scaled Windows displays. A wider trailing safety margin
    # prevents the final character from being clipped.
    requested = 78 + max(0, int(text_width)) + 36
    return max(int(minimum), min(int(maximum), requested))


def _delayed_wide_ring_progress(value: float) -> float:
    """Map a wide-mouth ring through its presentation-only entry deadband."""
    value = max(0.0, min(1.0, float(value)))
    threshold = _WIDE_NEXT_RING_VISUAL_THRESHOLD
    if value <= threshold:
        return 0.0
    return (value - threshold) / (1.0 - threshold)


def _visible_arc_extent(progress: float) -> float:
    """Tk treats an exact 360-degree arc as empty; keep a visible closed ring."""
    return -min(359.9, 360.0 * max(0.0, min(1.0, float(progress))))


def _write_latest_snapshot(
    buffer,
    lengths,
    revision,
    message,
) -> bool:
    """Atomically replace the one complete HUD snapshot.

    There is deliberately no message backlog: a newer complete state replaces
    every older state before the renderer can read it.  This gives the native
    HUD the same stateless rendering model as the camera preview.
    """
    try:
        payload = pickle.dumps(message, protocol=pickle.HIGHEST_PROTOCOL)
    except Exception:
        return False
    slot_capacity = len(buffer) // 2
    if len(payload) > slot_capacity:
        return False
    # The writer owns one of two slots and publishes the revision only after
    # all bytes and its length are complete.  It never waits for the renderer.
    next_revision = (int(revision.value) + 1) & 0xFFFFFFFF
    if next_revision == 0:
        next_revision = 1
    slot = next_revision & 1
    offset = slot * slot_capacity
    for index, value in enumerate(payload):
        buffer[offset + index] = value
    lengths[slot] = len(payload)
    revision.value = next_revision
    return True


def _read_latest_snapshot(
    buffer,
    lengths,
    revision,
    last_revision: int,
):
    """Read one internally consistent snapshot, or None when unchanged."""
    current_revision = int(revision.value)
    if current_revision == int(last_revision):
        return None
    slot_capacity = len(buffer) // 2
    slot = current_revision & 1
    payload_length = int(lengths[slot])
    offset = slot * slot_capacity
    payload = bytes(buffer[offset:offset + payload_length])
    # If the writer published another revision while this copy was in
    # progress, discard the torn read.  The next 16 ms poll reads the newest
    # complete slot.  No lock can ever stall the MediaPipe/control process.
    if int(revision.value) != current_revision:
        return None
    try:
        message = pickle.loads(payload)
    except Exception:
        return None
    return current_revision, message


def active_progress(
    click: float,
    double: float,
    drag: float,
    whistle: float,
    dragging: bool,
    mode: float = 0.0,
    mode_label: str = "",
    mode_action_label: str = "",
) -> tuple[float, str, str]:
    if dragging and drag > 0:
        return (
            drag,
            "#00dc00",
            "松嘴结束" if drag >= 1.0 else "松嘴取消",
        )
    # Keep the just-completed ring full while the next stage contains only a
    # few boundary/release-debounce frames.  Recognition still receives the
    # original progress; this is presentation-only hysteresis.
    if drag > 0:
        visual_drag = _delayed_wide_ring_progress(drag)
        if visual_drag <= 0.0:
            return 1.0, "#ff8c00", "松嘴双击"
        if drag >= 1.0:
            return 1.0, "#00dc00", "松嘴长按"
        return visual_drag, "#00dc00", "松嘴双击"
    if double > 0:
        visual_double = _delayed_wide_ring_progress(double)
        if visual_double <= 0.0:
            return 1.0, "#ffe600", "松嘴单击"
        if double >= 1.0:
            return 1.0, "#ff8c00", "松嘴双击"
        return visual_double, "#ff8c00", "松嘴单击"
    if click > 0:
        return (
            click,
            "#ffe600",
            "松嘴单击" if click >= 1.0 else "松嘴取消",
        )
    if whistle > 0:
        return (
            whistle,
            "#ff00ff",
            "松嘴右键" if whistle >= 1.0 else "松嘴取消",
        )
    if mode > 0:
        label = mode_label if mode_label in LABEL_COLORS else "MODE"
        return (
            mode,
            LABEL_COLORS.get(label, "#78d278"),
            mode_action_label or label,
        )
    if dragging:
        return 1.0, "#00dc00", "拖拽中"
    return 0.0, "#78d278", "就绪"


def ring_presentation(
    whistle: float,
    mode: float,
    mode_completed_rings: int,
    click: float = 0.0,
    double: float = 0.0,
    drag: float = 0.0,
    dragging: bool = False,
) -> tuple[str, int]:
    """Choose the ring stack and completed-ring count for the HUD."""
    # When several MediaPipe expression scores overlap, the ring family must
    # use the exact same source priority as active_progress().  Choosing the
    # text and the ring stack independently used to make a complete ring flash.
    if dragging and drag > 0:
        return "single", 0
    if drag > 0:
        if _delayed_wide_ring_progress(drag) <= 0.0:
            return "wide", 1
        return "wide", 2
    if double > 0:
        if _delayed_wide_ring_progress(double) <= 0.0:
            return "wide", 0
        return "wide", 1
    if click > 0:
        return "wide", 0
    if whistle > 0:
        return "single", 0
    if mode > 0:
        return "mode", max(0, min(2, int(mode_completed_rings)))
    if dragging:
        return "single", 0
    return "single", 0


def notice_label_for_state(state: str) -> str:
    """Return a compact explanation when control is intentionally frozen."""
    if state.startswith("CALIBRATING"):
        return "校准中"
    if state.startswith("RESUMING"):
        return "请保持"
    if state.startswith("ARMING"):
        return "启动中"
    if state == "RETURN FORWARD - STABILIZING":
        return "请回正"
    if state == "RETURN FORWARD - LEFT":
        return "向左回正"
    if state == "RETURN FORWARD - RIGHT":
        return "向右回正"
    if state == "RETURN FORWARD - UP":
        return "稍微抬头"
    if state == "RETURN FORWARD - DOWN":
        return "稍微低头"
    if state == "RETURN FORWARD - HOLD":
        return "请保持"
    if state == "OPENING - HOLD FOR CLICK":
        return "动作锁定"
    if state == "PAUSED - NO FACE":
        return "未识别人脸"
    if state == "CAMERA WAIT":
        return "等待画面"
    if state == "GESTURE CANCELLED":
        return "已取消"
    if state == "TUTORIAL TARGET":
        return "请对准目标"
    completed_actions = {
        "CLICK": "已单击",
        "GAME CLICK": "已快速点击",
        "DOUBLE CLICK": "已双击",
        "RIGHT CLICK": "已右键",
        "DRAG START": "长按已开启",
        "DROP": "长按已结束",
        "FAST MODE": "已切换到快速",
        "MEDIUM MODE": "已切换到中速",
        "SLOW MODE": "已切换到慢速",
        "GAME MODE": "游戏快速点击",
        "STANDARD MODE": "日常操作",
    }
    if state in completed_actions:
        return completed_actions[state]
    return ""


def overlay_position(
    cursor_x: float,
    cursor_y: float,
    screen_w: int,
    screen_h: int,
    width: int = 176,
    height: int = 72,
) -> tuple[int, int]:
    x = int(cursor_x) - width // 2
    x = max(10, min(max(10, int(screen_w) - width - 10), x))
    below = int(cursor_y) + 30
    if below + height <= int(screen_h) - 18:
        y = below
    else:
        y = int(cursor_y) - height - 30
    return x, max(10, min(max(10, int(screen_h) - height - 18), y))


def _apply_no_activate_click_through(root) -> None:
    if os.name != "nt":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    hwnd = int(root.winfo_id())
    user32.GetParent.argtypes = [ctypes.c_void_p]
    user32.GetParent.restype = ctypes.c_void_p
    parent = user32.GetParent(hwnd)
    if parent:
        hwnd = int(parent)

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
    hwnd_topmost = ctypes.c_void_p(-1 & ((1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1))
    swp_nosize = 0x0001
    swp_nomove = 0x0002
    swp_noactivate = 0x0010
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
    user32.SetWindowPos(
        ctypes.c_void_p(hwnd),
        hwnd_topmost,
        0,
        0,
        0,
        0,
        swp_nosize | swp_nomove | swp_noactivate,
    )


def _overlay_process_main(
    snapshot_buffer,
    snapshot_lengths,
    snapshot_revision,
    applied_revision,
    close_event,
    screen_w: int,
    screen_h: int,
) -> None:
    # Import GUI code only in the dedicated child process.
    import tkinter as tk
    import tkinter.font as tkfont

    from app.control.smooth_mouse import _enable_process_dpi_awareness

    _enable_process_dpi_awareness()
    base_width, height = 176, 72
    width = base_width
    root = tk.Tk()
    root.withdraw()
    root.title("头控鼠标状态")
    root.overrideredirect(True)
    root.configure(bg="#181818")
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.92)
    x, y = overlay_position(screen_w / 2, screen_h / 2, screen_w, screen_h)
    root.geometry(f"{width}x{height}+{x}+{y}")

    canvas = tk.Canvas(root, bg="#181818", highlightthickness=0)
    canvas.place(x=0, y=0, width=width, height=height)
    label_font = tkfont.Font(
        root=root,
        family="Microsoft YaHei UI",
        size=10,
        weight="bold",
    )
    root.update_idletasks()
    _apply_no_activate_click_through(root)

    def draw(message) -> None:
        kind = message[0]
        if kind == "hide":
            canvas.delete("all")
            root.withdraw()
            return
        if kind != "show":
            return
        (
            _,
            _state,
            progress,
            color,
            label,
            cursor_x,
            cursor_y,
            mode_completed_rings,
            ring_style,
            completed_rings,
        ) = message
        canvas.delete("all")
        progress = max(0.0, min(1.0, float(progress)))
        # One completed ring means medium speed, two mean precision, and the
        # third green ring completes the cycle back to zero/desktop.
        display_label = label
        if ring_style == "mode":
            ring_boxes = ((20, 20, 52, 52), (12, 12, 60, 60), (4, 4, 68, 68))
            current_ring = max(0, min(2, int(mode_completed_rings)))
            display_label = f"{current_ring + 1}/3  {label}"
            for ring_index, box in enumerate(ring_boxes):
                canvas.create_oval(*box, outline="#454545", width=5)
                if ring_index < current_ring:
                    canvas.create_arc(
                        *box,
                        start=90,
                        extent=-359.9,
                        style="arc",
                        outline=RING_COLORS[ring_index],
                        width=5,
                    )
            if progress > 0:
                canvas.create_arc(
                    *ring_boxes[current_ring],
                    start=90,
                    extent=_visible_arc_extent(progress),
                    style="arc",
                    outline=color,
                    width=5,
                )
        elif ring_style == "wide":
            ring_boxes = ((20, 20, 52, 52), (12, 12, 60, 60), (4, 4, 68, 68))
            ring_colors = ("#ffe600", "#ff8c00", "#00dc00")
            current_ring = max(0, min(2, int(completed_rings)))
            display_label = f"{current_ring + 1}/3  {label}"
            for ring_index, box in enumerate(ring_boxes):
                canvas.create_oval(*box, outline="#454545", width=5)
                if ring_index < current_ring:
                    canvas.create_arc(
                        *box,
                        start=90,
                        extent=-359.9,
                        style="arc",
                        outline=ring_colors[ring_index],
                        width=5,
                    )
            if progress > 0:
                canvas.create_arc(
                    *ring_boxes[current_ring],
                    start=90,
                    extent=_visible_arc_extent(progress),
                    style="arc",
                    outline=ring_colors[current_ring],
                    width=5,
                )
        elif ring_style == "notice":
            # A pause glyph explains an intentional freeze without drawing a
            # fake progress ring that could be mistaken for a gesture.
            canvas.create_oval(8, 8, 64, 64, outline="#4b6470", width=4)
            canvas.create_rectangle(27, 22, 33, 50, fill=color, outline="")
            canvas.create_rectangle(39, 22, 45, 50, fill=color, outline="")
        else:
            canvas.create_oval(8, 8, 64, 64, outline="#555555", width=5)
            if progress > 0:
                canvas.create_arc(
                    8,
                    8,
                    64,
                    64,
                    start=90,
                    extent=_visible_arc_extent(progress),
                    style="arc",
                    outline=color,
                    width=5,
                )
        current_width = overlay_width_for_text(
            label_font.measure(display_label),
            minimum=base_width,
        )
        window_x, window_y = overlay_position(
            cursor_x,
            cursor_y,
            screen_w,
            screen_h,
            current_width,
            height,
        )
        root.geometry(f"{current_width}x{height}+{window_x}+{window_y}")
        canvas.place_configure(width=current_width, height=height)
        canvas.create_text(
            78,
            36,
            text=display_label,
            fill="#ffffff",
            anchor="w",
            font=label_font,
        )
        root.deiconify()
        root.lift()
        _apply_no_activate_click_through(root)

    last_revision = 0

    def poll() -> None:
        nonlocal last_revision
        if close_event.is_set():
            root.destroy()
            return
        latest = _read_latest_snapshot(
            snapshot_buffer,
            snapshot_lengths,
            snapshot_revision,
            last_revision,
        )
        if latest is not None:
            last_revision, message = latest
            # draw() always clears the entire canvas.  Together with the
            # single shared snapshot, an old gesture can neither arrive late
            # nor leave any of its rings beneath the current gesture.
            draw(message)
            applied_revision.value = last_revision
        # Poll at display cadence so a just-finished gesture is cleared before
        # the first visible frame of the next gesture.  This does not redraw
        # when the snapshot is unchanged and runs only in the HUD process.
        root.after(16, poll)

    root.after(0, poll)
    root.mainloop()


class NativeStatusOverlay:
    """Publish complete HUD snapshots to a non-blocking native GUI process."""

    def __init__(self, screen_w: int, screen_h: int) -> None:
        context = multiprocessing.get_context("spawn")
        self._snapshot_buffer = context.RawArray("B", _SNAPSHOT_CAPACITY * 2)
        self._snapshot_lengths = context.RawArray("I", 2)
        # A naturally aligned 32-bit publication counter is atomic on the
        # supported Windows target.  The two payload slots form a seqlock-like
        # handoff without any cross-process waiting.
        self._snapshot_revision = context.RawValue("I", 0)
        self._applied_revision = context.RawValue("I", 0)
        self._close_event = context.Event()
        self._process = context.Process(
            target=_overlay_process_main,
            args=(
                self._snapshot_buffer,
                self._snapshot_lengths,
                self._snapshot_revision,
                self._applied_revision,
                self._close_event,
                int(screen_w),
                int(screen_h),
            ),
            name="control-status-hud",
            daemon=True,
        )
        self._process.start()
        self.visible = False
        self._last_signature: tuple[str, str, str, bool, int, int, int, int, int] | None = None
        self._last_sent_at = 0.0
        self.snapshot_updates = 0
        self.send_failures = 0
        self._diagnostic_transitions: list[str] = []

    def _send(self, message) -> bool:
        if not self._process.is_alive():
            self.send_failures += 1
            return False
        sent = _write_latest_snapshot(
            self._snapshot_buffer,
            self._snapshot_lengths,
            self._snapshot_revision,
            message,
        )
        if sent:
            self.snapshot_updates += 1
            return True
        self.send_failures += 1
        return False

    def show(
        self,
        state: str,
        *,
        click_progress: float = 0.0,
        double_progress: float = 0.0,
        drag_progress: float = 0.0,
        whistle_progress: float = 0.0,
        mode_progress: float = 0.0,
        mode_label: str = "",
        mode_action_label: str = "",
        mode_completed_rings: int = 0,
        dragging: bool = False,
        cursor_x: float = 0.0,
        cursor_y: float = 0.0,
    ) -> None:
        progress, color, label = active_progress(
            click_progress,
            double_progress,
            drag_progress,
            whistle_progress,
            dragging,
            mode_progress,
            mode_label,
            mode_action_label,
        )
        ring_style, completed_rings = ring_presentation(
            whistle_progress,
            mode_progress,
            mode_completed_rings,
            click_progress,
            double_progress,
            drag_progress,
            dragging,
        )
        notice_label = notice_label_for_state(state)
        if label == "就绪" and notice_label:
            label = notice_label
            color = "#9fdcff"
            ring_style = "notice"
        if label == "就绪" and progress <= 0.0 and not dragging:
            self.hide()
            return
        bucket = int(max(0.0, min(1.0, progress)) * 16.0 + 1e-9)
        signature = (
            state,
            label,
            ring_style,
            dragging,
            bucket,
            int(cursor_x) // 12,
            int(cursor_y) // 12,
            int(mode_completed_rings),
            completed_rings,
        )
        now = time.monotonic()
        if self.visible and signature == self._last_signature:
            return
        stage_changed = (
            self._last_signature is None
            or signature[1] != self._last_signature[1]
            or signature[2] != self._last_signature[2]
            or signature[8] != self._last_signature[8]
        )
        if self.visible and not stage_changed and now - self._last_sent_at < 0.05:
            return
        sent = self._send(
            (
                "show",
                state,
                progress,
                color,
                label,
                cursor_x,
                cursor_y,
                int(mode_completed_rings),
                ring_style,
                completed_rings,
            )
        )
        if not sent:
            return
        # Record every state actually published to the renderer, including
        # progress-bucket changes.  This makes a genuine 0 -> 100% jump
        # distinguishable from a harmless stage-label transition in logs.
        self._diagnostic_transitions.append(
            f"r{self.snapshot_revision}:{label}/{ring_style}/"
            f"{completed_rings}/b{bucket}"
        )
        if len(self._diagnostic_transitions) > 96:
            del self._diagnostic_transitions[:-96]
        self.visible = True
        self._last_signature = signature
        self._last_sent_at = now

    def hide(self) -> None:
        if self.visible:
            if not self._send(("hide",)):
                return
            self.visible = False
            self._last_signature = None
            self._last_sent_at = 0.0
            self._diagnostic_transitions.append(
                f"r{self.snapshot_revision}:HIDDEN"
            )
            if len(self._diagnostic_transitions) > 32:
                del self._diagnostic_transitions[:-32]

    @property
    def healthy(self) -> bool:
        return self._process.is_alive()

    @property
    def snapshot_revision(self) -> int:
        return int(self._snapshot_revision.value)

    @property
    def applied_revision(self) -> int:
        return int(self._applied_revision.value)

    def drain_diagnostic_transitions(self) -> list[str]:
        transitions = self._diagnostic_transitions
        self._diagnostic_transitions = []
        return transitions

    def close(self) -> None:
        self._close_event.set()
        self._process.join(timeout=0.75)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(timeout=0.25)
