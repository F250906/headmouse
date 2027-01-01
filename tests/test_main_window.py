"""Headless checks for the graphical desktop launcher."""

from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.ui.main_window import (  # noqa: E402
    control_launch_command,
    load_tutorial_text,
    tutorial_launch_command,
)


def test_control_launch_command_uses_project_relative_desktop_entry() -> None:
    command = control_launch_command(Path("project root"), Path("pythonw.exe"))
    assert command[0] == "pythonw.exe"
    assert command[1] == str(Path("project root") / "tools" / "desktop_head_demo.pyw")
    assert command[2:] == ["--control"]


def test_tutorial_launch_command_uses_the_same_camera_controller() -> None:
    command = tutorial_launch_command(
        "speed",
        Path("session.json"),
        Path("result.json"),
        Path("project root"),
        Path("pythonw.exe"),
    )
    assert command[:3] == [
        "pythonw.exe",
        str(Path("project root") / "tools" / "desktop_head_demo.pyw"),
        "--control",
    ]
    assert command[3:] == [
        "--tutorial",
        "speed",
        "--tutorial-session",
        "session.json",
        "--tutorial-result",
        "result.json",
    ]


def test_tutorial_loads_complete_plain_text_guide() -> None:
    text = load_tutorial_text(ROOT)
    assert "快速、中速和慢速" in text
    assert "等待画面" in text
    assert "第一圈：单击" in text
    assert "第一圈：右键" in text
    assert "虚拟键盘" not in text
    assert "教学内容将在后续版本中补充" not in text
    assert "头控鼠标使用说明" in text


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print(f"ok {test.__name__}")

