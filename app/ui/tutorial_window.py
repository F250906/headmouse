"""Interactive, freely selectable starter lessons."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
import tkinter as tk
from tkinter import scrolledtext

from app.control.speed_modes import FAST, MEDIUM, SLOW, SPEED_MODES
from app.control.tutorial_runtime import (
    tutorial_session_paths,
    write_tutorial_session,
)


FONT = "Microsoft YaHei UI"


class TutorialWindow:
    def __init__(
        self,
        parent: tk.Tk,
        *,
        scale: float,
        start_lesson,
        stop_lesson,
        set_game_click_mode,
        guide_text: str,
        on_closed,
    ) -> None:
        self.parent = parent
        self.scale = scale
        self.start_lesson = start_lesson
        self.stop_lesson = stop_lesson
        self.set_game_click_mode = set_game_click_mode
        self.guide_text = guide_text
        self.on_closed = on_closed
        self.lesson = ""
        self.session_path: Path | None = None
        self.result_path: Path | None = None
        self.last_result_time = 0.0
        self.target_index = 0
        self.dwell_started: float | None = None
        self.speed_phase = ""
        self.camera_ready = False
        self.movement_side = "right"
        self.speed_target: tuple[int, int, int] | None = None
        self.combined_targets: list[tuple[int, int, int]] = []
        self.combined_completed: set[int] = set()
        self.combined_hover: int | None = None
        self.click_feedback = ""
        self.click_phase = "single"
        self.click_targets: list[tuple[int, int, int, str]] = []
        self.click_target_index = 0
        self.right_feedback = ""
        self.game_click_mode = False
        self.game_phase = "enable"
        self.game_feedback = ""
        self.game_mode_panel: tk.Frame | None = None
        self.drag_phase = "hold_start"
        self.drag_feedback = ""
        self.drag_active = False
        self.drag_current_mode = FAST

        self.window = tk.Toplevel(parent)
        self.window.title("头控鼠标 · 新手教学")
        screen_w = self.window.winfo_screenwidth()
        screen_h = self.window.winfo_screenheight()
        width = min(self.p(980), max(self.p(760), screen_w - 390))
        height = min(self.p(720), max(self.p(580), screen_h - 100))
        self.window.geometry(f"{width}x{height}+20+40")
        self.window.minsize(min(width, self.p(760)), min(height, self.p(580)))
        self.window.configure(bg="#080b10")
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", self._on_escape)

        self.header = tk.Frame(self.window, bg="#080b10")
        self.header.pack(fill="x", padx=self.p(30), pady=(self.p(22), self.p(12)))
        self.title = tk.Label(
            self.header,
            text="新手教学",
            bg="#080b10",
            fg="#f4f7f8",
            font=(FONT, 24, "bold"),
        )
        self.title.pack(side="left")
        self.back = tk.Button(
            self.header,
            text="返回目录",
            command=self.show_directory,
            bg="#171d24",
            fg="#dce3e9",
            activebackground="#26313b",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=self.p(18),
            pady=self.p(8),
            font=(FONT, 10, "bold"),
        )
        self.home = tk.Button(
            self.header,
            text="返回主界面",
            command=self.close,
            bg="#171d24",
            fg="#dce3e9",
            activebackground="#26313b",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=self.p(18),
            pady=self.p(8),
            font=(FONT, 10, "bold"),
        )
        self.body = tk.Frame(self.window, bg="#080b10")
        self.body.pack(fill="both", expand=True, padx=self.p(30), pady=(0, self.p(28)))
        self.show_directory()

    def p(self, value: float) -> int:
        return round(value * self.scale)

    def clear(self) -> None:
        for child in self.body.winfo_children():
            child.destroy()

    def show_directory(self) -> None:
        if self.lesson:
            self._restore_daily_mode_after_game_lesson()
            self._request_stop()
        self.lesson = ""
        self.title.configure(text="新手教学")
        self.back.pack_forget()
        self.home.pack(side="right")
        self.clear()
        tk.Label(
            self.body,
            text="选择想练习的内容，不需要按顺序完成。",
            bg="#080b10",
            fg="#9da8b4",
            anchor="w",
            font=(FONT, 12),
        ).pack(fill="x", pady=(0, self.p(18)))

        section = tk.Frame(self.body, bg="#10151b", padx=self.p(22), pady=self.p(20))
        section.pack(fill="x")
        tk.Label(
            section,
            text="基本操作",
            bg="#10151b",
            fg="#43f49a",
            anchor="w",
            font=(FONT, 17, "bold"),
        ).pack(fill="x", pady=(0, self.p(12)))
        row = tk.Frame(section, bg="#10151b")
        row.pack(fill="x")
        self._lesson_button(row, "头部移动", "感受真实系统光标", "movement", 0)
        self._lesson_button(row, "速度切换", "微笑切换速度", "speed", 1)
        self._lesson_button(row, "单击与双击", "连续练习并综合应用", "click", 2)
        self._lesson_button(
            row, "长按与拖拽", "拾取、移动与精细放置", "drag", 0, grid_row=1
        )
        self._lesson_button(
            row, "右键", "吹口哨嘴型完成指定操作", "right", 1, grid_row=1
        )
        self._lesson_button(
            row, "游戏快速点击", "体验更快的游戏单击", "game", 2, grid_row=1
        )

        faq = tk.Frame(self.body, bg="#0d1117", padx=self.p(22), pady=self.p(18))
        faq.pack(fill="x", pady=(self.p(16), 0))
        tk.Label(
            faq,
            text="常见问题",
            bg="#0d1117",
            fg="#43f49a",
            anchor="w",
            font=(FONT, 15, "bold"),
        ).pack(fill="x")
        faq_items = (
            "做动作时光标轻微漂移：先把光标移到目标附近，再切换到更慢的速度模式后尝试操作。",
            "动作进度中途消失：放松嘴部后重新做一次动作即可。",
            (
                "转头或抬头、低头幅度过大时动作无法识别：这种情况通常出现在中速或慢速下。\n"
                "先回到较正的角度并切换到更快的速度，把光标移到目标附近，再切回需要的速度完成操作。"
            ),
            "触屏关闭窗口后光标暂时不动：这是部分触屏电脑的窗口捕获问题，再轻触一次屏幕即可恢复。",
            "摄像头无法启动：关闭其他正在使用摄像头的软件，并检查 Windows 的相机权限。",
            "游戏快速点击不能双击或长按：这是该模式的设计限制，需要这些操作时请切回日常操作。",
        )
        for text in faq_items:
            item = tk.Frame(faq, bg="#0d1117")
            item.pack(fill="x", pady=(self.p(5), 0))
            tk.Label(
                item,
                text="•",
                bg="#0d1117",
                fg="#43f49a",
                anchor="n",
                font=(FONT, 10, "bold"),
            ).pack(side="left", anchor="n", padx=(0, self.p(8)))
            tk.Label(
                item,
                text=text,
                bg="#0d1117",
                fg="#b9c3cc",
                anchor="w",
                justify="left",
                wraplength=self.p(790),
                font=(FONT, 10),
            ).pack(side="left", fill="x", expand=True)

    def _lesson_button(
        self,
        parent,
        title: str,
        subtitle: str,
        lesson: str,
        column: int,
        *,
        grid_row: int = 0,
    ) -> None:
        shell = tk.Frame(
            parent,
            bg="#090d11",
            highlightthickness=self.p(1),
            highlightbackground="#27313a",
        )
        shell.grid(
            row=grid_row,
            column=column,
            padx=(0 if column == 0 else self.p(8), 0),
            pady=(self.p(8) if grid_row else 0, 0),
            sticky="nsew",
        )
        button = tk.Button(
            shell,
            text=f"{title}\n{subtitle}",
            command=lambda: self.begin_lesson(lesson),
            width=20,
            height=4,
            justify="left",
            anchor="w",
            bg="#171e26",
            fg="#f4f7f8",
            activebackground="#244333",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=self.p(16),
            cursor="hand2",
            font=(FONT, 11, "bold"),
        )
        button.pack(
            fill="both",
            expand=True,
            padx=(0, self.p(4)),
            pady=(0, self.p(4)),
        )

        def hover(active: bool) -> None:
            shell.configure(
                bg="#153626" if active else "#090d11",
                highlightbackground="#43f49a" if active else "#27313a",
            )
            button.configure(
                bg="#20382d" if active else "#171e26",
                fg="#ffffff" if active else "#f4f7f8",
            )

        button.bind("<Enter>", lambda _event: hover(True))
        button.bind("<Leave>", lambda _event: hover(False))
        parent.grid_columnconfigure(column, weight=1)
        parent.grid_rowconfigure(grid_row, weight=1)

    def show_guide(self) -> None:
        self.title.configure(text="文字说明")
        self.home.pack_forget()
        self.back.pack(side="right")
        self.clear()
        guide = scrolledtext.ScrolledText(
            self.body,
            wrap="word",
            bg="#10151b",
            fg="#f0f3f5",
            insertbackground="#43f49a",
            relief="flat",
            bd=0,
            padx=self.p(24),
            pady=self.p(20),
            font=(FONT, 11),
            spacing3=self.p(7),
        )
        guide.pack(fill="both", expand=True)
        guide.insert("1.0", self.guide_text)
        guide.configure(state="disabled")

    def begin_lesson(self, lesson: str) -> None:
        self._request_stop()
        if lesson == "game":
            # This lesson deliberately begins in daily mode so the learner
            # personally turns the feature on, then turns it off at the end.
            self.set_game_click_mode(False)
        token = f"{os.getpid()}-{time.time_ns()}"
        self.session_path, self.result_path = tutorial_session_paths(token)
        self.result_path.unlink(missing_ok=True)
        write_tutorial_session(
            self.session_path,
            lesson=lesson,
            game_click_mode=False,
        )
        if not self.start_lesson(lesson, self.session_path, self.result_path):
            self.show_directory()
            return
        self.lesson = lesson
        self.last_result_time = 0.0
        self.target_index = 0
        self.dwell_started = None
        self.speed_phase = "wait_medium"
        self.camera_ready = False
        self.speed_target = None
        self.combined_targets = []
        self.combined_completed = set()
        self.combined_hover = None
        self.click_feedback = ""
        self.click_phase = "single"
        self.click_targets = []
        self.click_target_index = 0
        self.right_feedback = ""
        self.game_click_mode = False
        self.game_phase = "enable"
        self.game_feedback = ""
        self.game_mode_panel = None
        self.drag_phase = "hold_start"
        self.drag_feedback = ""
        self.drag_active = False
        self.drag_current_mode = FAST
        self.title.configure(
            text={
                "movement": "头部移动",
                "speed": "速度切换",
                "click": "单击与双击",
                "drag": "长按与拖拽",
                "right": "右键",
                "game": "游戏快速点击",
            }[lesson]
        )
        self.home.pack_forget()
        self.back.pack(side="right")
        self.clear()
        self.loading_status = tk.StringVar(value="正在启动摄像头和动作识别……")
        tk.Label(
            self.body,
            text="准备教学环境",
            bg="#080b10",
            fg="#f4f7f8",
            font=(FONT, 25, "bold"),
        ).pack(pady=(self.p(150), self.p(18)))
        tk.Label(
            self.body,
            textvariable=self.loading_status,
            bg="#080b10",
            fg="#43f49a",
            font=(FONT, 12),
        ).pack()
        tk.Label(
            self.body,
            text="请正对摄像头、自然闭嘴并保持片刻。校准完成后才会显示练习内容。",
            bg="#080b10",
            fg="#8995a2",
            font=(FONT, 10),
        ).pack(pady=self.p(12))
        self.window.after(100, self._lesson_tick)

    def _show_active_lesson(self) -> None:
        self.clear()
        self.instruction = tk.StringVar()
        self.feedback = tk.StringVar(value="教学已就绪。")
        tk.Label(
            self.body,
            textvariable=self.instruction,
            bg="#080b10",
            fg="#f4f7f8",
            font=(FONT, 16, "bold"),
        ).pack(fill="x", pady=(0, self.p(10)))
        tk.Label(
            self.body,
            textvariable=self.feedback,
            bg="#080b10",
            fg="#8edfb5",
            font=(FONT, 11),
        ).pack(fill="x", pady=(0, self.p(12)))
        self.practice = tk.Canvas(
            self.body,
            bg="#10151b",
            highlightthickness=1,
            highlightbackground="#26313b",
            cursor="crosshair",
        )
        self.practice.pack(fill="both", expand=True)
        self.window.update_idletasks()
        if self.lesson == "game":
            self._build_game_mode_controls()
        if self.lesson == "movement":
            px, _py = self.window.winfo_pointerxy()
            center = self.practice.winfo_rootx() + self.practice.winfo_width() / 2
            self.movement_side = "right" if px < center else "left"

    def _draw_circle(
        self,
        target: tuple[int, int, int],
        *,
        text: str = "移动到这里",
        muted: bool = False,
    ) -> tuple[int, int, int, int]:
        x, y, radius = target
        fill = "#17201c" if muted else "#183c2c"
        outline = "#3d4b44" if muted else "#43f49a"
        self.practice.create_oval(
            x - radius,
            y - radius,
            x + radius,
            y + radius,
            fill=fill,
            outline=outline,
            width=self.p(4),
        )
        if not muted:
            self.practice.create_text(
                x,
                y,
                text=text,
                fill="#ffffff",
                font=(FONT, 10 if radius < self.p(26) else 12, "bold"),
            )
        return x - radius, y - radius, x + radius, y + radius

    def _draw_background_instruction(
        self,
        text: str,
        *,
        target: tuple[int, int, int] | None = None,
    ) -> None:
        """Place readable guidance away from the active green target."""
        width = max(1, self.practice.winfo_width())
        height = max(1, self.practice.winfo_height())
        if target is None:
            y = round(height * 0.16)
        else:
            _target_x, target_y, _radius = target
            y = round(height * (0.22 if target_y >= height / 2 else 0.78))
        self.practice.create_text(
            width // 2,
            y,
            text=text,
            fill="#89949f",
            justify="center",
            width=max(self.p(300), width - self.p(90)),
            font=(FONT, 16, "bold"),
        )

    def _near_pointer_target(self, distance: int, radius: int) -> tuple[int, int, int]:
        width = max(1, self.practice.winfo_width())
        height = max(1, self.practice.winfo_height())
        px, py = self.window.winfo_pointerxy()
        local_x = px - self.practice.winfo_rootx()
        local_y = py - self.practice.winfo_rooty()
        direction = 1 if local_x < width / 2 else -1
        x = max(radius + 15, min(width - radius - 15, local_x + direction * distance))
        y = max(radius + 15, min(height - radius - 15, local_y))
        return round(x), round(y), radius

    def _prepare_click_targets(self) -> None:
        width = max(1, self.practice.winfo_width())
        height = max(1, self.practice.winfo_height())
        self.click_targets = [
            (round(width * 0.20), round(height * 0.57), self.p(25), "click"),
            (round(width * 0.52), round(height * 0.75), self.p(14), "double_click"),
            (round(width * 0.82), round(height * 0.48), self.p(9), "click"),
        ]
        self.click_target_index = 0

    def _draw_click_target(self) -> tuple[int, int, int, int]:
        self.practice.delete("all")
        width = max(1, self.practice.winfo_width())
        height = max(1, self.practice.winfo_height())
        if self.click_phase == "single":
            target = (round(width * 0.50), round(height * 0.56), self.p(64))
            self._draw_background_instruction(
                "把鼠标移到目标后张嘴并保持，让第1圈从空白转到完整\n"
                "看到“松嘴单击”后闭嘴，完成这一次单击\n"
                "张嘴进度每次都从第1圈开始，不会继承上一次的进度",
                target=target,
            )
            self.instruction.set("单击与双击 · 第1步：单击")
            default_feedback = "记住：每次重新张嘴，进度都会从第1圈开始。"
            label = "单击这里"
        elif self.click_phase == "double":
            target = (round(width * 0.62), round(height * 0.57), self.p(58))
            self._draw_background_instruction(
                "把鼠标移到目标后张嘴并保持；第1圈完整后不要闭嘴\n"
                "继续保持到第2圈完整，看到“松嘴双击”后再闭嘴\n"
                "张嘴进度每次都从第1圈开始，不会继承上一次的进度",
                target=target,
            )
            self.instruction.set("单击与双击 · 第2步：双击")
            default_feedback = "同一次张嘴可以继续到第2圈；闭嘴后，下次仍会从第1圈开始。"
            label = "双击这里"
        else:
            if not self.click_targets:
                self._prepare_click_targets()
            self._draw_background_instruction(
                "综合练习：圆圈内会标明“单击”或“双击”\n"
                "微笑进度会接着当前速度继续；张嘴进度每次都从第1圈重新开始\n"
                "提示：先移动到目标附近再切换速度，避免慢速时需要大幅转头\n"
                "最后根据目标文字完成张嘴操作",
            )
            self.instruction.set("单击与双击 · 综合练习")
            default_feedback = "先微笑选择合适速度，再张嘴完成目标要求的单击或双击。"
            for index, (x, y, radius, action) in enumerate(self.click_targets):
                target_item = (x, y, radius)
                action_label = "单击" if action == "click" else "双击"
                if index < self.click_target_index:
                    self._draw_circle(target_item, muted=True)
                    self.practice.create_text(
                        x,
                        y,
                        text="✓",
                        fill="#66736c",
                        font=(FONT, 12, "bold"),
                    )
                elif index == self.click_target_index:
                    self._draw_circle(
                        target_item,
                        text=action_label,
                    )
                else:
                    self._draw_circle(target_item, muted=True)
                    self.practice.create_text(
                        x,
                        y,
                        text=action_label,
                        fill="#66736c",
                        font=(FONT, 9, "bold"),
                    )
            x, y, radius, _action = self.click_targets[self.click_target_index]
            self.feedback.set(self.click_feedback or default_feedback)
            return x - radius, y - radius, x + radius, y + radius
        self.feedback.set(self.click_feedback or default_feedback)
        return self._draw_circle(target, text=label)

    def _draw_right_target(self) -> tuple[int, int, int, int]:
        self.practice.delete("all")
        width = max(1, self.practice.winfo_width())
        height = max(1, self.practice.winfo_height())
        target = (round(width * 0.52), round(height * 0.60), self.p(66))
        self._draw_background_instruction(
            "在绿色区域内，做出吹口哨嘴型并保持。\n"
            "等到进度圈转完、鼠标旁显示“松嘴右键”后，恢复自然嘴型。",
            target=target,
        )
        self.instruction.set(
            "右键教学：在绿色区域内做出吹口哨嘴型，进度圈转完后放松。"
        )
        self.feedback.set(
            self.right_feedback
            or "做出吹口哨嘴型并保持；等到进度圈转完并显示“松嘴右键”后放松。"
        )
        return self._draw_circle(target, text="右键区域")

    def _build_game_mode_controls(self) -> None:
        """Build the same two-option click-mode control used on the home page."""
        panel = tk.Frame(self.practice, bg="#090c11", padx=self.p(18), pady=self.p(12))
        tk.Label(
            panel,
            text="张嘴点击方式",
            bg="#090c11",
            fg="#aab4c0",
            anchor="w",
            font=(FONT, 10, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, self.p(7)))
        self.tutorial_standard_mode_button = tk.Button(
            panel,
            text="日常操作",
            command=lambda: self._set_tutorial_game_click_mode(False),
            width=13,
            height=1,
            relief="flat",
            bd=0,
            cursor="hand2",
            font=(FONT, 10, "bold"),
        )
        self.tutorial_standard_mode_button.grid(row=1, column=0, padx=(0, self.p(4)))
        self.tutorial_game_mode_button = tk.Button(
            panel,
            text="游戏快速点击",
            command=lambda: self._set_tutorial_game_click_mode(True),
            width=13,
            height=1,
            relief="flat",
            bd=0,
            cursor="hand2",
            font=(FONT, 10, "bold"),
        )
        self.tutorial_game_mode_button.grid(row=1, column=1)
        # Reserve the lower-left portion of the practice area for the switch.
        # Game-mode guidance stays above it and the confirmation target uses
        # the lower-right portion, so neither can be hidden by this real Tk
        # control at high Windows scaling factors.
        panel.place(relx=0.27, rely=0.70, anchor="center")
        self.game_mode_panel = panel
        self._refresh_tutorial_game_mode_buttons()

    def _game_confirmation_target(self) -> tuple[int, int, int]:
        """Place Confirm to the right of the real switch without overlap."""
        width = max(1, self.practice.winfo_width())
        height = max(1, self.practice.winfo_height())
        radius = self.p(62)
        x = round(width * 0.76)
        y = round(height * 0.70)
        if self.game_mode_panel is None:
            return x, y, radius

        self.game_mode_panel.update_idletasks()
        panel_right = (
            self.game_mode_panel.winfo_x() + self.game_mode_panel.winfo_width()
        )
        safe_left = panel_right + self.p(28) + radius
        x = max(x, safe_left)
        x = min(x, width - radius - self.p(20))
        # On an unusually narrow practice area, use the upper-right quarter
        # instead of allowing the target to slide underneath the switch.
        if x - radius < panel_right + self.p(20):
            x = round(width * 0.76)
            y = round(height * 0.34)
        return x, y, radius

    def _refresh_tutorial_game_mode_buttons(self) -> None:
        if self.game_mode_panel is None:
            return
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
        self.tutorial_standard_mode_button.configure(
            **(idle if self.game_click_mode else selected)
        )
        self.tutorial_game_mode_button.configure(
            **(selected if self.game_click_mode else idle)
        )

    def _set_tutorial_game_click_mode(self, enabled: bool) -> None:
        if self.lesson != "game":
            return
        enabled = bool(enabled)
        if self.set_game_click_mode(enabled) is False:
            self.game_feedback = "切换没有成功，请重新点击。"
            return
        self.game_click_mode = enabled
        self._refresh_tutorial_game_mode_buttons()
        if enabled:
            self.game_phase = "confirm"
            self.game_feedback = "游戏快速点击已开启。请阅读说明，再快速张嘴点击“确定”。"
        elif self.game_phase == "disable":
            self._complete("你已经学会开启和关闭游戏快速点击；以后可以在主界面随时切换。")
        else:
            self.game_phase = "enable"
            self.game_feedback = "请亲手开启游戏快速点击。"

    def _draw_game_lesson(self) -> tuple[int, int, int, int] | None:
        self.practice.delete("all")
        width = max(1, self.practice.winfo_width())
        height = max(1, self.practice.winfo_height())
        if self.game_phase == "enable":
            self.instruction.set("游戏快速点击 · 第1步：开启模式")
            self.feedback.set(self.game_feedback or "点击下方“游戏快速点击”，亲手开启这个模式。")
            self._draw_background_instruction(
                "点击下方与主界面相同的开关\n开启游戏快速点击",
            )
            return None
        if self.game_phase == "disable":
            self.instruction.set("游戏快速点击 · 第3步：关闭模式")
            self.feedback.set(self.game_feedback or "点击下方“日常操作”，关闭游戏快速点击。")
            self._draw_background_instruction(
                "教学完成前，请点击下方“日常操作”关闭这个模式\n"
                "以后可以在主界面随时切换张嘴点击方式",
            )
            return None

        target = self._game_confirmation_target()
        self.instruction.set("游戏快速点击 · 第2步：了解并确认")
        self.feedback.set(
            self.game_feedback
            or "阅读说明后，把光标移到“确定”，快速张嘴完成一次单击。"
        )
        self._draw_background_instruction(
            "此模式下，张嘴只执行快速单击，没有双击和长按功能\n"
            "单击不会显示张嘴进度圈；微笑切换速度和吹口哨右键均不受影响\n"
            "仅适合即时操作要求不高、且不需要键盘参与的游戏\n"
            "不适合需要快速反应、连续复杂操作或键盘配合的游戏",
        )
        return self._draw_circle(target, text="确定")

    def _consume_game_result(self) -> None:
        result = self._read_result()
        if not result or self.game_phase != "confirm":
            return
        event = result.get("event")
        if event == "click":
            self.game_phase = "disable"
            self.game_feedback = "确认成功。现在亲手关闭游戏快速点击。"
        elif event == "outside":
            self.game_feedback = "已经快速点击，但光标不在“确定”圆圈内，请重新对准。"

    def _consume_right_result(self) -> None:
        result = self._read_result()
        if not result:
            return
        event = result.get("event")
        if event == "right_click":
            self._complete("右键成功。你已经掌握用吹口哨嘴型触发右键。")
        elif event == "outside":
            self.right_feedback = "右键动作完成了，但光标不在绿色目标内；请重新对准。"

    def _local_pointer(self) -> tuple[int, int]:
        px, py = self.window.winfo_pointerxy()
        return px - self.practice.winfo_rootx(), py - self.practice.winfo_rooty()

    @staticmethod
    def _inside_circle(point: tuple[int, int], target: tuple[int, int, int]) -> bool:
        px, py = point
        x, y, radius = target
        return (px - x) ** 2 + (py - y) ** 2 <= radius ** 2

    def _drag_layout(self):
        width = max(1, self.practice.winfo_width())
        height = max(1, self.practice.winfo_height())
        hold_radius = self.p(78) if self.drag_phase == "hold_start" else self.p(54)
        layouts = {
            "hold": ((round(width * 0.50), round(height * 0.58), hold_radius), None),
            "basic": (
                (round(width * 0.22), round(height * 0.62), self.p(60)),
                None,
            ),
            "combined": (
                (round(width * 0.22), round(height * 0.68), self.p(28)),
                (round(width * 0.78), round(height * 0.43), self.p(32)),
            ),
        }
        key = (
            "hold" if self.drag_phase.startswith("hold") else
            "basic" if self.drag_phase.startswith("basic") else
            "combined"
        )
        return layouts[key]

    def _basic_drag_destination(self) -> tuple[int, int, int, int]:
        """The easy full-height destination used by the first drag exercise."""
        width = max(1, self.practice.winfo_width())
        height = max(1, self.practice.winfo_height())
        return round(width * 0.75), 0, width, height

    @staticmethod
    def _inside_rect(
        point: tuple[int, int],
        rect: tuple[int, int, int, int],
    ) -> bool:
        px, py = point
        x1, y1, x2, y2 = rect
        return x1 <= px <= x2 and y1 <= py <= y2

    def _draw_drag_lesson(self) -> tuple[int, int, int, int] | None:
        self.practice.delete("all")
        source, destination = self._drag_layout()
        if (
            self.drag_phase == "combined_prepare_slow"
            and self.drag_current_mode == SLOW
        ):
            self.drag_phase = "combined_pick"
            self.drag_feedback = "已经是慢速，不需要额外切换。现在精确对准左侧小物体。"
        if self.drag_phase == "combined_transport" and destination is not None:
            px, py = self._local_pointer()
            x, y, _radius = destination
            if (px - x) ** 2 + (py - y) ** 2 <= self.p(115) ** 2:
                self.drag_phase = "combined_slow"
                self.drag_feedback = "已经进入目标附近。保持拖拽，微笑切换到慢速。"
        if self.drag_phase == "combined_slow" and self.drag_current_mode == SLOW:
            self.drag_phase = "combined_align"
            self.drag_feedback = "已经切到慢速。让物体中心与小目标重合后，张嘴一圈放下。"
        picking = self.drag_phase in {
            "hold_start",
            "basic_pick",
            "combined_prepare_slow",
            "combined_pick",
        }
        dragging = self.drag_active and self.drag_phase != "hold_start"
        basic_destination = (
            self._basic_drag_destination()
            if self.drag_phase.startswith("basic")
            else None
        )
        if basic_destination is not None:
            x1, y1, x2, y2 = basic_destination
            self.practice.create_rectangle(
                x1,
                y1,
                x2,
                y2,
                fill="#173d2b",
                outline="#43f49a",
                width=self.p(3),
            )
            self.practice.create_text(
                (x1 + x2) // 2,
                (y1 + y2) // 2,
                text="拖到右侧绿色区域",
                fill="#ffffff",
                font=(FONT, 14, "bold"),
                width=max(self.p(120), x2 - x1 - self.p(24)),
            )
        elif destination is not None:
            if self.drag_phase.startswith("combined"):
                x, y, radius = destination
                approach_radius = self.p(115)
                self.practice.create_oval(
                    x - approach_radius,
                    y - approach_radius,
                    x + approach_radius,
                    y + approach_radius,
                    outline="#55616b",
                    width=self.p(2),
                    dash=(self.p(8), self.p(6)),
                )
                self.practice.create_text(
                    x,
                    y + approach_radius + self.p(18),
                    text="快速拖到灰色范围附近，再切慢速精确重合",
                    fill="#7f8b95",
                    font=(FONT, 10),
                )
            self._draw_circle(destination, text="放到这里", muted=False)
        display_source = source
        if dragging:
            px, py = self._local_pointer()
            display_source = (px, py, source[2])
        self._draw_circle(display_source, text="拖拽物体")

        if self.drag_active:
            self.practice.create_text(
                self.practice.winfo_width() // 2,
                self.p(28),
                text="当前状态：拖拽中（鼠标左键仍保持按住）",
                fill="#43f49a",
                font=(FONT, 15, "bold"),
            )

        messages = {
            "hold_start": (
                "第1步：进入长按",
                "把光标移到绿色圆圈，张嘴并保持到三圈全部完成\n第三圈完成后会直接按住鼠标，不需要先闭嘴",
                "三圈完成后，物体会保持被按住的状态。",
            ),
            "hold_release": (
                "第2步：解除长按",
                "现在鼠标仍被按住。重新张嘴，让第1圈完整转完\n完成后程序会松开鼠标，结束这次长按",
                "再完成一圈即可放下，不需要继续到第二圈。",
            ),
            "basic_pick": (
                "第3步：基础拖拽",
                "在左侧物体上张嘴完成三圈，把它长按拾起",
                "拾起后，把它拖到右侧四分之一的绿色区域。",
            ),
            "basic_drag": (
                "第3步：基础拖拽",
                "移动头部，把物体拖进右侧绿色区域\n到达后重新张嘴完成一圈，将物体放下",
                "快速模式只需进入整片绿色区域，不需要瞄准小圆圈。",
            ),
            "combined_prepare_slow": (
                "第4步：慢速拾取与变速拖拽",
                "右侧最终位置和左侧物体都很小。先不要张嘴；微笑切换到慢速，准备精确拾取\n"
                "如果鼠标旁已经显示慢速，则不必多切一次，直接进入下一步",
                "第一阶段：先切到慢速，避免在快速模式下难以对准小物体。",
            ),
            "combined_pick": (
                "第4步：慢速拾取与变速拖拽",
                "当前已经是慢速。把光标移到左侧小物体上，张嘴并保持到第三圈完整\n"
                "看到鼠标旁显示“拖拽中”后放松嘴巴；此时左键仍然保持按住",
                "第二阶段：用慢速精确拾取小物体。不要在第一圈或第二圈提前闭嘴。",
            ),
            "combined_fast": (
                "第4步：慢速拾取与变速拖拽",
                "物体已经拾起，页面上方应显示“当前状态：拖拽中”\n"
                "闭嘴后微笑切换到快速；按提示回正。换速和回正都不会解除拖拽",
                "第三阶段：切到快速，用较小的头部转动完成远距离搬运。",
            ),
            "combined_transport": (
                "第4步：慢速拾取与变速拖拽",
                "当前是快速，移动头部，把物体快速运到右侧小目标外面的灰色范围内\n"
                "途中不要张嘴；拖拽中张嘴完成一圈会立即把物体放下",
                "第四阶段：先快速接近目标，不要求现在就精确重合。",
            ),
            "combined_slow": (
                "第4步：慢速拾取与变速拖拽",
                "已经到达目标附近。保持闭嘴，微笑切换到慢速，并按提示回正\n"
                "如果先切到中速，就再完成一次速度切换，直到鼠标旁显示慢速",
                "第五阶段：接近目标后切回慢速，准备精确放置。",
            ),
            "combined_align": (
                "第4步：慢速拾取与变速拖拽",
                "当前是慢速。轻轻移动头部，让拖拽物体的中心与右侧小目标重合\n"
                "确认重合后张嘴完成第一圈；看到“松嘴结束”后闭嘴，将物体放下",
                "最后阶段：慢速精确重合，再用一圈结束长按。",
            ),
        }
        title, detail, default_feedback = messages[self.drag_phase]
        self.instruction.set(f"长按与拖拽 · {title}")
        self.feedback.set(self.drag_feedback or default_feedback)
        self._draw_background_instruction(
            detail,
            target=(source if basic_destination is not None else destination or source),
        )
        if picking:
            x, y, radius = source
            return x - radius, y - radius, x + radius, y + radius
        return None

    def _consume_drag_result(self) -> None:
        result = self._read_result()
        if not result:
            return
        event = result.get("event")
        mode = result.get("mode")
        if mode in SPEED_MODES:
            self.drag_current_mode = mode
        reported_dragging = result.get("dragging")
        if isinstance(reported_dragging, bool):
            self.drag_active = reported_dragging
        if event == "outside":
            self.drag_feedback = "请先把光标放到绿色物体上，再开始三圈长按。"
            return
        if event == "drag_cancelled":
            self.drag_active = False
            if self.drag_phase == "hold_release":
                self.drag_phase = "hold_start"
            elif self.drag_phase == "basic_drag":
                self.drag_phase = "basic_pick"
            elif self.drag_phase.startswith("combined"):
                self.drag_phase = (
                    "combined_pick"
                    if self.drag_current_mode == SLOW
                    else "combined_prepare_slow"
                )
            self.drag_feedback = "摄像头持续没有识别到人脸，长按已安全解除；请重新拾取。"
            return
        if event in {"click", "double_click"}:
            self.drag_feedback = "保持时间还不够；继续到第三圈完整才会进入长按。"
            return
        if event == "mode":
            if (
                self.drag_phase
                in {"combined_fast", "combined_transport", "combined_slow", "combined_align"}
                and not self.drag_active
            ):
                self.drag_phase = (
                    "combined_pick"
                    if self.drag_current_mode == SLOW
                    else "combined_prepare_slow"
                )
                self.drag_feedback = "检测到长按已经解除，不能继续假装拖拽；请重新拾取物体。"
                return
            if self.drag_phase == "combined_prepare_slow":
                if self.drag_current_mode == SLOW:
                    self.drag_phase = "combined_pick"
                    self.drag_feedback = "慢速已就绪。现在精确对准左侧小物体。"
                else:
                    self.drag_feedback = "当前还不是慢速，请继续微笑切换，直到鼠标旁显示慢速。"
            elif self.drag_phase == "combined_fast":
                if self.drag_current_mode == FAST:
                    self.drag_phase = "combined_transport"
                    self.drag_feedback = "快速已就绪。保持拖拽，把物体运到右侧灰色范围内。"
                else:
                    self.drag_feedback = "当前还不是快速，请继续切换，直到鼠标旁显示快速。"
            elif self.drag_phase == "combined_slow":
                if self.drag_current_mode == SLOW:
                    self.drag_phase = "combined_align"
                    self.drag_feedback = "慢速已就绪。现在把物体与右侧小目标精确重合。"
                else:
                    self.drag_feedback = "当前还不是慢速，请继续切换，直到鼠标旁显示慢速。"
            return
        if event == "drag_start":
            self.drag_active = True
            transitions = {
                "hold_start": "hold_release",
                "basic_pick": "basic_drag",
                "combined_pick": "combined_fast",
            }
            if self.drag_phase in transitions:
                self.drag_phase = transitions[self.drag_phase]
                self.drag_feedback = (
                    "长按已经生效：当前确实处于拖拽中。现在张嘴一圈可以解除长按。"
                    if self.drag_phase == "hold_release"
                    else "物体已被真正按住；保持闭嘴，按照本页下一步操作。"
                )
            return
        if event != "drag_stop":
            return
        self.drag_active = False
        point = self._local_pointer()
        _source, destination = self._drag_layout()
        if self.drag_phase == "hold_release":
            self.drag_phase = "basic_pick"
            self.drag_feedback = "已成功解除长按。接下来练习移动物体。"
        elif self.drag_phase == "basic_drag":
            if self._inside_rect(point, self._basic_drag_destination()):
                self.drag_phase = (
                    "combined_pick"
                    if self.drag_current_mode == SLOW
                    else "combined_prepare_slow"
                )
                self.drag_feedback = "基础拖拽完成。接下来把慢速拾取、快速搬运和慢速放置连起来练习。"
            else:
                self.drag_phase = "basic_pick"
                self.drag_feedback = "放下时物体还未进入右侧绿色区域，请重新拾取。"
        elif self.drag_phase == "combined_align":
            if destination and self._inside_circle(point, destination):
                self._complete("你已经掌握慢速拾取、拖拽中换速、快速搬运和慢速精确放置。")
            else:
                self.drag_phase = (
                    "combined_pick"
                    if self.drag_current_mode == SLOW
                    else "combined_prepare_slow"
                )
                self.drag_feedback = "放下时还没有与小目标重合。请从慢速拾取重新尝试。"
        elif self.drag_phase.startswith("combined"):
            self.drag_phase = (
                "combined_pick"
                if self.drag_current_mode == SLOW
                else "combined_prepare_slow"
            )
            self.drag_feedback = "物体在完成训练前被放下了。请从慢速拾取重新开始。"

    def _screen_rect(self, local: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        ox, oy = self.practice.winfo_rootx(), self.practice.winfo_rooty()
        x1, y1, x2, y2 = local
        return ox + x1, oy + y1, ox + x2, oy + y2

    def _control_rects(self) -> list[tuple[int, int, int, int]]:
        """Screen regions that remain operable throughout a lesson."""
        rects: list[tuple[int, int, int, int]] = []
        if self.back.winfo_ismapped():
            padding = self.p(16)
            rects.append(
                (
                    self.back.winfo_rootx() - padding,
                    self.back.winfo_rooty() - padding,
                    self.back.winfo_rootx() + self.back.winfo_width() + padding,
                    self.back.winfo_rooty() + self.back.winfo_height() + padding,
                )
            )
        if self.lesson == "game" and self.game_mode_panel is not None:
            padding = self.p(10)
            for button in (
                self.tutorial_standard_mode_button,
                self.tutorial_game_mode_button,
            ):
                if button.winfo_ismapped():
                    rects.append(
                        (
                            button.winfo_rootx() - padding,
                            button.winfo_rooty() - padding,
                            button.winfo_rootx() + button.winfo_width() + padding,
                            button.winfo_rooty() + button.winfo_height() + padding,
                        )
                    )
        # The native caption sits just above Tk's client origin.  Restrict the
        # safe strip to the right-hand minimize/maximize/close cluster.
        client_x = self.window.winfo_rootx()
        client_y = self.window.winfo_rooty()
        client_right = client_x + self.window.winfo_width()
        title_top = min(self.window.winfo_y(), client_y - self.p(28))
        rects.append(
            (
                client_right - self.p(200),
                title_top,
                client_right + self.p(8),
                client_y + self.p(16),
            )
        )
        return rects

    def _pointer_inside(self, rect: tuple[int, int, int, int]) -> bool:
        px, py = self.window.winfo_pointerxy()
        x1, y1, x2, y2 = self._screen_rect(rect)
        return x1 <= px <= x2 and y1 <= py <= y2

    def _lesson_tick(self) -> None:
        if not self.lesson or not self.window.winfo_exists():
            return
        if not self.camera_ready:
            result = self._read_result()
            if result and result.get("event") == "ready":
                ready_mode = result.get("mode")
                if ready_mode in SPEED_MODES:
                    self.drag_current_mode = ready_mode
                self.camera_ready = True
                self._show_active_lesson()
                self.feedback.set("校准完成，可以开始练习。")
            self.window.after(100, self._lesson_tick)
            return

        safe_rect = None
        if self.lesson == "movement":
            self._update_movement()
        elif self.lesson == "speed":
            self._update_speed()
        elif self.lesson == "click":
            self._consume_click_result()
            if not self.lesson:
                return
            safe_rect = self._draw_click_target()
        elif self.lesson == "drag":
            self._consume_drag_result()
            if not self.lesson:
                return
            safe_rect = self._draw_drag_lesson()
        elif self.lesson == "right":
            self._consume_right_result()
            if not self.lesson:
                return
            safe_rect = self._draw_right_target()
        elif self.lesson == "game":
            self._consume_game_result()
            if not self.lesson:
                return
            safe_rect = self._draw_game_lesson()
        if not self.lesson:
            return
        write_tutorial_session(
            self.session_path,
            lesson=self.lesson,
            target_rect=(
                self._screen_rect(safe_rect)
                if self.lesson in {"click", "drag", "right", "game"} and safe_rect is not None
                else None
            ),
            control_rects=self._control_rects(),
            game_click_mode=(self.lesson == "game" and self.game_click_mode),
        )
        if self.lesson:
            self.window.after(100, self._lesson_tick)

    def _target_dwell_complete(self, rect, duration: float = 0.45) -> bool:
        now = time.monotonic()
        if self._pointer_inside(rect):
            if self.dwell_started is None:
                self.dwell_started = now
            if now - self.dwell_started >= duration:
                self.dwell_started = None
                return True
        else:
            self.dwell_started = None
        return False

    def _update_movement(self) -> None:
        self.practice.delete("all")
        width = max(1, self.practice.winfo_width())
        height = max(1, self.practice.winfo_height())
        if self.movement_side == "right":
            rect = (round(width * 0.75), 0, width, height)
        else:
            rect = (0, 0, round(width * 0.25), height)
        x1, y1, x2, y2 = rect
        self.practice.create_rectangle(
            x1,
            y1,
            x2,
            y2,
            fill="#173d2b",
            outline="#43f49a",
            width=self.p(3),
        )
        self.practice.create_text(
            (x1 + x2) // 2,
            height // 2,
            text="移动到此处",
            fill="#ffffff",
            font=(FONT, 16, "bold"),
        )
        self.instruction.set("轻轻转头，把真实鼠标移动到窗口边缘的绿色区域。")
        self.feedback.set("这里只练习移动，不需要瞄准小目标，也不会触发任何表情操作。")
        if self._target_dwell_complete(rect, duration=0.30):
            self._complete("很好，你已经感受到头部与真实系统光标的关系。")

    def _read_result(self) -> dict | None:
        try:
            payload = json.loads(self.result_path.read_text(encoding="utf-8"))
            updated = float(payload.get("updated_at", 0.0))
        except (OSError, ValueError, TypeError):
            return None
        if updated <= self.last_result_time:
            return None
        self.last_result_time = updated
        return payload

    def _wait_for_speed_mode(self, expected: str, next_phase: str) -> None:
        label = SPEED_MODES[expected].label
        self.practice.delete("all")
        center_x = self.practice.winfo_width() // 2
        center_y = self.practice.winfo_height() // 2
        explanations = {
            MEDIUM: (
                "目标：完成第1圈，切换到中速",
                "微笑时，鼠标旁会出现速度切换的进度圈。\n"
                "进度圈代表当前速度，并会在切换后保留下来。现在是快速，所以从第1圈开始。\n"
                "微笑并保持，让第1圈从空白开始转动。\n"
                "等第1圈完整闭合、文字显示“松嘴切换到中速”后，再放松嘴角。",
                "速度切换 · 认识第1圈",
            ),
            SLOW: (
                "目标：完成第2圈，切换到慢速",
                "切换到中速后，第1圈的状态被保留下来了，不会重新从空白开始。\n"
                "再次微笑并保持时，第1圈仍然完整，第2圈接着转动；\n"
                "等第2圈闭合并显示“松嘴切换到慢速”后，再放松嘴角。",
                "速度切换 · 认识第2圈",
            ),
            FAST: (
                "目标：完成第3圈，回到快速",
                "当前是慢速，因此前两圈会一直保留。再次微笑并保持时，直接接着转第3圈；\n"
                "等第3圈闭合并显示“松嘴切换到快速”后，再放松嘴角。\n"
                "回到快速后，速度进度也回到起点，下一轮循环重新开始。",
                "速度切换 · 认识第3圈",
            ),
        }
        heading, detail, step_title = explanations[expected]
        self.practice.create_text(
            center_x,
            center_y - self.p(48),
            text=heading,
            fill="#b8c0c8",
            font=(FONT, 20, "bold"),
        )
        self.practice.create_text(
            center_x,
            center_y + self.p(20),
            text=detail,
            fill="#737e89",
            justify="center",
            width=max(self.p(420), self.practice.winfo_width() - self.p(100)),
            font=(FONT, 12),
        )
        self.instruction.set(step_title)
        self.feedback.set("先看清说明再微笑；完成切换后，这段文字会消失并出现移动目标。")
        result = self._read_result()
        if result and result.get("event") == "mode" and result.get("mode") == expected:
            self.speed_phase = next_phase
            self.dwell_started = None
            if expected == MEDIUM:
                self.speed_target = self._near_pointer_target(self.p(145), self.p(28))
            elif expected == SLOW:
                self.speed_target = self._near_pointer_target(self.p(58), self.p(12))
            elif expected == FAST:
                self._prepare_combined_targets()
            self.feedback.set(f"已切换到{label}。记住刚才进度圈完成一圈后的状态提示。")

    def _prepare_combined_targets(self) -> None:
        width = max(1, self.practice.winfo_width())
        height = max(1, self.practice.winfo_height())
        self.combined_targets = [
            (round(width * 0.20), round(height * 0.55), self.p(50)),
            (round(width * 0.55), round(height * 0.76), self.p(30)),
            (round(width * 0.82), round(height * 0.48), self.p(16)),
        ]
        self.combined_completed.clear()
        self.combined_hover = None

    def _update_speed(self) -> None:
        if self.speed_phase == "wait_medium":
            self._wait_for_speed_mode(MEDIUM, "aim_medium")
            return
        if self.speed_phase == "wait_slow":
            self._wait_for_speed_mode(SLOW, "aim_slow")
            return
        if self.speed_phase == "wait_fast":
            self._wait_for_speed_mode(FAST, "combined")
            return
        if self.speed_phase == "combined":
            self._update_combined_speed_practice()
            return

        self.practice.delete("all")
        target = self.speed_target
        if target is None:
            return
        if self.speed_phase == "aim_medium":
            self._draw_background_instruction(
                "已切换到中速\n请把真实鼠标移动到绿色圆圈，感受中速的移动距离",
                target=target,
            )
        elif self.speed_phase == "aim_slow":
            self._draw_background_instruction(
                "已切换到慢速\n请移动到很近的小圆圈，感受慢速的精细控制",
                target=target,
            )
        rect = self._draw_circle(target)
        if self.speed_phase == "aim_medium":
            self.instruction.set("现在是中速：把光标移动到这个软件图标大小的圆圈。")
            self.feedback.set("目标放在当前光标附近；先感受中速，不需要点击。")
            if self._target_dwell_complete(rect):
                self.speed_phase = "wait_slow"
                self.speed_target = None
        elif self.speed_phase == "aim_slow":
            self.instruction.set("现在是慢速：移动到这个只比鼠标稍大的小圆圈。")
            self.feedback.set("小目标离当前光标很近；观察慢速下细小头部动作带来的移动。")
            if self._target_dwell_complete(rect):
                self.speed_phase = "wait_fast"
                self.speed_target = None

    def _update_combined_speed_practice(self) -> None:
        self.practice.delete("all")
        self._draw_background_instruction(
            "综合练习：三个目标的距离和大小不同\n可以随时微笑切换速度，选择最合适的速度完成",
        )
        self.instruction.set("综合练习：用微笑选择合适速度，依次瞄准三个不同大小的圆圈。")
        self.feedback.set("远距离可用快速，小目标可切换中速或慢速；继续观察鼠标旁的圈数和文字状态。")
        pointer = self.window.winfo_pointerxy()
        local_pointer = (
            pointer[0] - self.practice.winfo_rootx(),
            pointer[1] - self.practice.winfo_rooty(),
        )
        hovered = None
        for index, target in enumerate(self.combined_targets):
            self._draw_circle(
                target,
                text=str(index + 1),
                muted=index in self.combined_completed,
            )
            x, y, radius = target
            if (
                index not in self.combined_completed
                and (local_pointer[0] - x) ** 2 + (local_pointer[1] - y) ** 2 <= radius ** 2
            ):
                hovered = index
        now = time.monotonic()
        if hovered is None:
            self.combined_hover = None
            self.dwell_started = None
            return
        if hovered != self.combined_hover:
            self.combined_hover = hovered
            self.dwell_started = now
            return
        if self.dwell_started is not None and now - self.dwell_started >= 0.45:
            self.combined_completed.add(hovered)
            self.combined_hover = None
            self.dwell_started = None
            if len(self.combined_completed) == len(self.combined_targets):
                self._complete("你已经体验了三种速度，并能根据距离和目标大小自行选择。")

    def _consume_click_result(self) -> None:
        result = self._read_result()
        if not result:
            return
        event = result.get("event")
        if event == "outside":
            self.click_feedback = "动作完成了，但光标不在绿色目标内；请重新瞄准。"
        elif event == "too_long":
            self.click_feedback = "张嘴保持得太久，已经进入长按阶段；闭嘴后再试一次。"
        elif self.click_phase == "single":
            if event == "click":
                self.click_phase = "double"
                self.click_feedback = "单击成功。接下来练习双击，请先阅读新的进度圈说明。"
            elif event == "double_click":
                self.click_feedback = "这一步只要求单击：第1圈完成后就应闭嘴。请重新试一次。"
        elif self.click_phase == "double":
            if event == "double_click":
                self.click_phase = "combined"
                self._prepare_click_targets()
                self.click_feedback = "双击成功。现在进入单击与双击综合练习。"
            elif event == "click":
                self.click_feedback = "闭嘴稍早，只完成了第1圈；请重新张嘴，并继续到第2圈完整后再闭嘴。"
        elif self.click_phase == "combined" and event in {"click", "double_click"}:
            if not self.click_targets:
                self._prepare_click_targets()
            expected = self.click_targets[self.click_target_index][3]
            if event != expected:
                expected_label = "单击" if expected == "click" else "双击"
                self.click_feedback = f"这个目标要求{expected_label}，请根据圆圈内的文字重试。"
                return
            self.click_target_index += 1
            self.click_feedback = "完成一个目标，请继续下一个。"
            if self.click_target_index >= len(self.click_targets):
                self._complete("你已经完成单击、双击和速度切换的综合训练。")

    def _complete(self, message: str) -> None:
        self._request_stop()
        self.lesson = ""
        self.clear()
        tk.Label(
            self.body,
            text="练习完成",
            bg="#080b10",
            fg="#43f49a",
            font=(FONT, 28, "bold"),
        ).pack(pady=(self.p(100), self.p(18)))
        tk.Label(
            self.body,
            text=message,
            bg="#080b10",
            fg="#e8edf1",
            font=(FONT, 13),
        ).pack()
        tk.Button(
            self.body,
            text="返回目录",
            command=self.show_directory,
            bg="#43f49a",
            fg="#07100b",
            activebackground="#65ffb2",
            relief="flat",
            bd=0,
            padx=self.p(26),
            pady=self.p(11),
            font=(FONT, 11, "bold"),
        ).pack(pady=self.p(28))

    def camera_stopped(self, exit_code: int) -> None:
        if not self.lesson:
            return
        self._restore_daily_mode_after_game_lesson()
        if exit_code == 0:
            self.lesson = ""
            self.show_directory()
            return
        self.lesson = ""
        message = f"摄像头教学异常结束（代码 {exit_code}），请返回目录重试。"
        if hasattr(self, "feedback") and self.camera_ready:
            self.feedback.set(message)
        elif hasattr(self, "loading_status"):
            self.loading_status.set(message)

    def _request_stop(self) -> None:
        if self.session_path is not None and self.lesson:
            write_tutorial_session(
                self.session_path,
                lesson=self.lesson,
                game_click_mode=(self.lesson == "game" and self.game_click_mode),
                stop=True,
            )
            self.stop_lesson()

    def _restore_daily_mode_after_game_lesson(self) -> None:
        """Never leave an interrupted exercise in its temporary fast mode."""
        if self.lesson == "game" and self.game_click_mode:
            self.set_game_click_mode(False)
            self.game_click_mode = False
            self._refresh_tutorial_game_mode_buttons()

    def close(self) -> None:
        self._restore_daily_mode_after_game_lesson()
        self._request_stop()
        self.window.destroy()
        self.on_closed()

    def _on_escape(self, _event=None) -> str:
        if self.lesson:
            self.show_directory()
        else:
            self.close()
        return "break"
