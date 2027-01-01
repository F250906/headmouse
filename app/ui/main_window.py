"""Minimal futuristic home screen for launching hands-free control."""

from __future__ import annotations

import subprocess
import sys
import tkinter as tk
import re
from pathlib import Path
from tkinter import messagebox

from PIL import Image, ImageTk

from app.control.runtime_mode import (
    is_camera_control_running,
    read_game_click_mode,
    write_game_click_mode,
)
from app.ui.tutorial_window import TutorialWindow


PROJECT_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
UI_FONT = "Microsoft YaHei UI"
BRAND_LOGO_PATH = PROJECT_ROOT / "assets" / "handsfree-winged.png"
APP_ICON_PATH = PROJECT_ROOT / "assets" / "handsfree-winged.ico"


def dpi_scale(widget) -> float:
    """Return physical-pixel scale after DPI awareness is enabled."""
    try:
        return max(1.0, min(2.5, float(widget.winfo_fpixels("1i")) / 96.0))
    except (AttributeError, TypeError, ValueError, tk.TclError):
        return 1.0


def tutorial_guide_path(project_root: Path = PROJECT_ROOT) -> Path:
    return Path(project_root) / "docs" / "USER_GUIDE.md"


def load_tutorial_text(project_root: Path = PROJECT_ROOT) -> str:
    """Load the maintained guide and make its Markdown readable in Tk."""
    path = tutorial_guide_path(project_root)
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return "使用说明暂时无法读取。\n\n请确认 docs/USER_GUIDE.md 文件存在。"

    output: list[str] = []
    for raw_line in source.splitlines():
        line = raw_line.strip()
        if re.fullmatch(r"\|?[\s:|-]+\|?", line) and "-" in line:
            continue
        if line.startswith("#"):
            heading = line.lstrip("#").strip()
            if output and output[-1] != "":
                output.append("")
            output.extend((heading, ""))
            continue
        if line.startswith("|") and line.endswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            line = "  ·  ".join(cell for cell in cells if cell)
        line = re.sub(r"\[([^]]+)]\([^)]+\)", r"\1", line)
        line = line.replace("`", "")
        output.append(line)
    return "\n".join(output).strip()


def control_launch_command(
    project_root: Path = PROJECT_ROOT,
    executable: str | Path | None = None,
) -> list[str]:
    """Return the normal desktop command used by the Start button."""
    pythonw = Path(executable or sys.executable)
    if getattr(sys, "frozen", False):
        return [str(pythonw), "--control"]
    launcher = Path(project_root) / "tools" / "desktop_head_demo.pyw"
    return [str(pythonw), str(launcher), "--control"]


def tutorial_launch_command(
    lesson: str,
    session_path: Path,
    result_path: Path,
    project_root: Path = PROJECT_ROOT,
    executable: str | Path | None = None,
) -> list[str]:
    command = control_launch_command(project_root, executable)
    return command + [
        "--tutorial",
        str(lesson),
        "--tutorial-session",
        str(session_path),
        "--tutorial-result",
        str(result_path),
    ]


class FutureButton(tk.Canvas):
    """Large, high-contrast canvas button with a restrained neon hover."""

    def __init__(
        self,
        master,
        *,
        title: str,
        subtitle: str,
        command,
        accent: str,
        width: int = 330,
        height: int = 88,
    ) -> None:
        self._scale = dpi_scale(master)
        scaled_width = round(width * self._scale)
        scaled_height = round(height * self._scale)
        super().__init__(
            master,
            width=scaled_width,
            height=scaled_height,
            bg="#090c11",
            highlightthickness=0,
            cursor="hand2",
            takefocus=True,
        )
        self._width = scaled_width
        self._height = scaled_height
        self._title = title
        self._subtitle = subtitle
        self._command = command
        self._accent = accent
        self._enabled = True
        self._hovered = False
        self.bind("<Enter>", lambda _event: self._set_hover(True))
        self.bind("<Leave>", lambda _event: self._set_hover(False))
        self.bind("<Button-1>", lambda _event: self._invoke())
        self.bind("<Return>", lambda _event: self._invoke())
        self.bind("<space>", lambda _event: self._invoke())
        self._draw()

    def _p(self, value: float) -> int:
        return round(value * self._scale)

    def _set_hover(self, hovered: bool) -> None:
        self._hovered = bool(hovered and self._enabled)
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.configure(cursor="hand2" if self._enabled else "arrow")
        self._draw()

    def _invoke(self) -> None:
        if self._enabled:
            self._command()

    def _draw(self) -> None:
        self.delete("all")
        edge = self._accent if self._hovered else "#59616d"
        fill = "#151b22" if self._hovered else "#10151b"
        text = "#ffffff" if self._enabled else "#707782"
        muted = "#b9c3cf" if self._enabled else "#59616d"
        if self._hovered:
            self.create_rectangle(
                self._p(5),
                self._p(5),
                self._width - self._p(5),
                self._height - self._p(5),
                outline="#173b2d",
                width=self._p(6),
            )
        self.create_rectangle(
            self._p(9),
            self._p(9),
            self._width - self._p(9),
            self._height - self._p(9),
            fill=fill,
            outline=edge,
            width=self._p(2),
        )
        self.create_line(
            self._p(10), self._p(10), self._p(52), self._p(10),
            fill=self._accent, width=self._p(3),
        )
        self.create_line(
            self._p(10), self._p(10), self._p(10), self._p(36),
            fill=self._accent, width=self._p(3),
        )
        self.create_text(
            self._p(30),
            self._p(34),
            text=self._title,
            fill=text,
            anchor="w",
            font=(UI_FONT, 18, "bold"),
        )
        self.create_text(
            self._p(31),
            self._p(61),
            text=self._subtitle,
            fill=muted,
            anchor="w",
            font=(UI_FONT, 10),
        )
        self.create_text(
            self._width - self._p(31),
            self._height // 2,
            text="›",
            fill=self._accent if self._enabled else "#59616d",
            font=("Segoe UI", 27),
        )


class MainWindow:
    """Home screen whose single controller continues in its own process."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.ui_scale = dpi_scale(root)
        self.control_process: subprocess.Popen | None = None
        self.tutorial_window: TutorialWindow | None = None
        self.game_click_mode = read_game_click_mode(False)
        self._camera_guard_active = False
        self.root.title("头控鼠标")
        self.root.minsize(self._p(820), self._p(520))
        self.root.configure(bg="#07090d")
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        try:
            self.root.iconbitmap(default=str(APP_ICON_PATH))
        except tk.TclError:
            pass
        self._center_window()

        self.canvas = tk.Canvas(
            root,
            bg="#07090d",
            highlightthickness=0,
        )
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._draw_background)

        self.content = tk.Frame(self.canvas, bg="#090c11")
        self.content_window = self.canvas.create_window(
            0,
            0,
            anchor="center",
            window=self.content,
        )

        logo = Image.open(BRAND_LOGO_PATH).convert("RGBA")
        logo.thumbnail(
            (self._p(280), self._p(146)),
            Image.Resampling.LANCZOS,
        )
        self.brand_logo = ImageTk.PhotoImage(logo, master=self.root)
        brand = tk.Label(
            self.content,
            image=self.brand_logo,
            bg="#090c11",
            borderwidth=0,
            highlightthickness=0,
        )
        brand.grid(
            row=0, column=0, rowspan=6,
            padx=(self._p(2), self._p(38)), sticky="n",
        )

        tk.Label(
            self.content,
            text="头控鼠标",
            bg="#090c11",
            fg="#f4f7f8",
            anchor="w",
            font=(UI_FONT, 31, "bold"),
        ).grid(row=0, column=1, sticky="w")
        tk.Label(
            self.content,
            text="MEDIAPIPE ACCESS INTERFACE",
            bg="#090c11",
            fg="#43f49a",
            anchor="w",
            font=("Segoe UI", 11, "bold"),
        ).grid(row=1, column=1, sticky="w", pady=(0, 28))

        mode_panel = tk.Frame(self.content, bg="#090c11")
        mode_panel.grid(row=2, column=1, sticky="w", pady=(0, 18))
        tk.Label(
            mode_panel,
            text="张嘴点击方式",
            bg="#090c11",
            fg="#aab4c0",
            anchor="w",
            font=(UI_FONT, 10, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 7))
        self.standard_mode_button = tk.Button(
            mode_panel,
            text="日常操作",
            command=lambda: self._set_game_click_mode(False),
            width=13,
            height=1,
            relief="flat",
            bd=0,
            cursor="hand2",
            font=(UI_FONT, 10, "bold"),
        )
        self.standard_mode_button.grid(row=1, column=0, padx=(0, 4))
        self.game_mode_button = tk.Button(
            mode_panel,
            text="游戏快速点击",
            command=lambda: self._set_game_click_mode(True),
            width=13,
            height=1,
            relief="flat",
            bd=0,
            cursor="hand2",
            font=(UI_FONT, 10, "bold"),
        )
        self.game_mode_button.grid(row=1, column=1)
        self._refresh_click_mode_buttons()

        self.start_button = FutureButton(
            self.content,
            title="启动控制",
            subtitle="开启摄像头、校准并进入头控鼠标",
            command=self._start_control,
            accent="#43f49a",
        )
        self.start_button.grid(row=3, column=1, sticky="w", pady=(0, 12))

        self.tutorial_button = FutureButton(
            self.content,
            title="使用教学",
            subtitle="查看操作方式与手势说明",
            command=self._show_tutorial,
            accent="#7aa7ff",
        )
        self.tutorial_button.grid(row=4, column=1, sticky="w")

        self.status = tk.StringVar(value="系统待机 · 摄像头将在启动后开启")
        tk.Label(
            self.content,
            textvariable=self.status,
            bg="#090c11",
            fg="#7f8996",
            anchor="w",
            font=(UI_FONT, 10),
        ).grid(row=5, column=1, sticky="w", pady=(24, 0))
        self.root.after(250, self._poll_camera_guard)

    def _p(self, value: float) -> int:
        return round(value * self.ui_scale)

    def _center_window(self) -> None:
        self.root.update_idletasks()
        width, height = self._p(920), self._p(580)
        x = max(0, (self.root.winfo_screenwidth() - width) // 2)
        y = max(0, (self.root.winfo_screenheight() - height) // 2)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _draw_background(self, event) -> None:
        width, height = max(1, event.width), max(1, event.height)
        self.canvas.delete("background")
        grid_step = self._p(80)
        for x in range(0, width + grid_step, grid_step):
            self.canvas.create_line(
                x,
                0,
                x - self._p(220),
                height,
                fill="#0e151b",
                width=1,
                tags="background",
            )
        self.canvas.create_line(
            0,
            height - self._p(42),
            width,
            height - self._p(42),
            fill="#173126",
            width=1,
            tags="background",
        )
        self.canvas.create_line(
            self._p(34),
            0,
            self._p(34),
            height,
            fill="#10231b",
            width=2,
            tags="background",
        )
        self.canvas.coords(self.content_window, width // 2, height // 2)
        self.canvas.tag_lower("background")

    def _refresh_click_mode_buttons(self) -> None:
        selected = {
            "bg": "#43f49a",
            "fg": "#07100b",
            "activebackground": "#65ffb2",
            "activeforeground": "#07100b",
        }
        idle = {
            "bg": "#171d24",
            "fg": "#c4ccd5",
            "activebackground": "#26313b",
            "activeforeground": "#ffffff",
        }
        self.standard_mode_button.configure(
            **(idle if self.game_click_mode else selected)
        )
        self.game_mode_button.configure(
            **(selected if self.game_click_mode else idle)
        )

    def _set_game_click_mode(self, enabled: bool) -> bool:
        enabled = bool(enabled)
        if not write_game_click_mode(enabled):
            messagebox.showerror("无法切换", "无法保存点击方式，请稍后重试。")
            return False
        self.game_click_mode = enabled
        self._refresh_click_mode_buttons()
        process_running = self._own_control_running() or is_camera_control_running()
        mode_name = "游戏快速点击" if enabled else "日常操作"
        self.status.set(
            f"控制运行中 · 已切换为{mode_name}"
            if process_running
            else f"已选择{mode_name} · 摄像头尚未启动"
        )
        return True

    def _own_control_running(self) -> bool:
        return (
            self.control_process is not None
            and self.control_process.poll() is None
        )

    def _poll_camera_guard(self) -> None:
        """Disable every camera entry while any controller owns the camera."""
        own_running = self._own_control_running()
        camera_active = own_running or is_camera_control_running()
        self.start_button.set_enabled(not camera_active)
        self.tutorial_button.set_enabled(not camera_active)
        if camera_active and not self._camera_guard_active and not own_running:
            self.status.set("控制已在运行 · 不会重复启动摄像头")
        elif (
            not camera_active
            and self._camera_guard_active
            and self.control_process is None
        ):
            self.status.set("控制已结束 · 可以重新启动")
        self._camera_guard_active = camera_active
        self.root.after(350, self._poll_camera_guard)

    def _start_control(self) -> None:
        if self._own_control_running():
            return
        if is_camera_control_running():
            self.start_button.set_enabled(False)
            self.tutorial_button.set_enabled(False)
            self.status.set("控制已在运行 · 不会重复启动摄像头")
            return
        if not write_game_click_mode(self.game_click_mode):
            messagebox.showerror("无法启动", "无法保存点击方式，请稍后重试。")
            return
        launcher = PROJECT_ROOT / "tools" / "desktop_head_demo.pyw"
        if not getattr(sys, "frozen", False) and not launcher.exists():
            messagebox.showerror("无法启动", f"找不到控制入口：\n{launcher}")
            return
        try:
            self.control_process = subprocess.Popen(
                control_launch_command(),
                cwd=PROJECT_ROOT,
            )
        except OSError as exc:
            messagebox.showerror("无法启动", f"启动控制程序失败：\n{exc}")
            return
        self.status.set("控制运行中 · 可从任务栏返回并切换点击方式")
        self.start_button.set_enabled(False)
        self.tutorial_button.set_enabled(False)
        self.root.after(220, self._wait_for_control)
        # Keep a taskbar entry so the user can return to the home screen and
        # switch game clicking live.  Start and Tutorial stay disabled for the
        # entire lifetime of this camera process.
        self.root.iconify()

    def _wait_for_control(self) -> None:
        process = self.control_process
        if process is not None and process.poll() is None:
            self.root.after(350, self._wait_for_control)
            return
        exit_code = process.returncode if process is not None else 1
        self.control_process = None
        self.start_button.set_enabled(True)
        self.tutorial_button.set_enabled(True)
        self.status.set(
            "控制已结束 · 可以重新启动"
            if exit_code == 0
            else f"控制异常结束（代码 {exit_code}）· 请查看日志"
        )
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _show_tutorial(self) -> None:
        if self._own_control_running() or is_camera_control_running():
            self.status.set("摄像头正在使用中 · 请先结束当前控制")
            return
        if self.tutorial_window is not None:
            self.root.withdraw()
            self.tutorial_window.window.deiconify()
            self.tutorial_window.window.lift()
            self.tutorial_window.window.focus_force()
            return
        self.tutorial_window = TutorialWindow(
            self.root,
            scale=self.ui_scale,
            start_lesson=self._start_tutorial_lesson,
            stop_lesson=self._stop_tutorial_lesson,
            set_game_click_mode=self._set_game_click_mode,
            guide_text=load_tutorial_text(),
            on_closed=self._tutorial_closed,
        )
        # Present the tutorial as the next page of the application: only one
        # main window is visible at a time, while the same process owns both.
        self.root.withdraw()
        self.tutorial_window.window.lift()
        self.tutorial_window.window.focus_force()

    def _start_tutorial_lesson(
        self,
        lesson: str,
        session_path: Path,
        result_path: Path,
    ) -> bool:
        if self._own_control_running() or is_camera_control_running():
            messagebox.showwarning("摄像头正在使用", "请先结束当前控制或教学。")
            return False
        try:
            self.control_process = subprocess.Popen(
                tutorial_launch_command(lesson, session_path, result_path),
                cwd=PROJECT_ROOT,
            )
        except OSError as exc:
            messagebox.showerror("无法启动教学", f"摄像头教学启动失败：\n{exc}")
            self.control_process = None
            return False
        self.start_button.set_enabled(False)
        self.tutorial_button.set_enabled(False)
        self.status.set("教学摄像头运行中 · 不会启动第二个摄像头")
        self.root.after(250, self._wait_for_tutorial_process)
        return True

    def _stop_tutorial_lesson(self) -> None:
        # The tutorial window writes a cooperative stop request.  Do not
        # terminate the camera process abruptly; its normal shutdown releases
        # mouse buttons, workers and the shared camera mutex safely.
        self.status.set("正在结束教学摄像头……")

    def _wait_for_tutorial_process(self) -> None:
        process = self.control_process
        if process is not None and process.poll() is None:
            self.root.after(250, self._wait_for_tutorial_process)
            return
        exit_code = process.returncode if process is not None else 1
        self.control_process = None
        if self.tutorial_window is not None:
            self.tutorial_window.camera_stopped(exit_code)
        camera_active = is_camera_control_running()
        self.start_button.set_enabled(not camera_active)
        self.tutorial_button.set_enabled(not camera_active)
        self.status.set(
            "教学已结束 · 可以选择其他内容"
            if exit_code == 0
            else f"教学异常结束（代码 {exit_code}）· 请查看日志"
        )

    def _tutorial_closed(self) -> None:
        self.tutorial_window = None
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _close(self) -> None:
        process = self.control_process
        if process is not None and process.poll() is None:
            # Closing the home screen while control is active only minimizes
            # it.  This preserves the one controller process and its camera;
            # it also leaves the live click-mode switch reachable via taskbar.
            self.root.iconify()
            return
        self.root.destroy()


def run_main_window() -> int:
    # The controller and HUD already opt into Per-Monitor DPI V2.
    # The home screen must do so before Tk creates its first HWND as well;
    # otherwise Windows bitmap-scales the whole interface on high-DPI panels.
    from app.control.smooth_mouse import _enable_process_dpi_awareness

    _enable_process_dpi_awareness()
    root = tk.Tk()
    MainWindow(root)
    root.mainloop()
    return 0

