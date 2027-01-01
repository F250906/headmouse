"""Small file-based bridge between the tutorial UI and camera process."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
import tempfile
import time


TUTORIAL_LESSONS = ("movement", "speed", "click", "drag", "right", "game")


@dataclass(frozen=True)
class TutorialPolicy:
    allow_wide: bool = False
    allow_smile: bool = False
    allow_whistle: bool = False
    allow_system_click: bool = False


TUTORIAL_POLICIES = {
    "movement": TutorialPolicy(),
    "speed": TutorialPolicy(allow_smile=True),
    "click": TutorialPolicy(
        allow_wide=True,
        allow_smile=True,
        allow_system_click=True,
    ),
    "drag": TutorialPolicy(
        allow_wide=True,
        allow_smile=True,
        allow_system_click=True,
    ),
    "right": TutorialPolicy(
        allow_whistle=True,
        allow_system_click=True,
    ),
    "game": TutorialPolicy(
        allow_wide=True,
        allow_smile=True,
        allow_whistle=True,
        allow_system_click=True,
    ),
}


def tutorial_session_paths(token: str) -> tuple[Path, Path]:
    base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir())
    directory = base / "HandsFreeControl" / "tutorial"
    return directory / f"{token}.json", directory / f"{token}.result.json"


def _atomic_json_write(path: Path, payload: dict) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        temporary.replace(path)
        return True
    except (OSError, TypeError, ValueError):
        return False


def write_tutorial_session(
    path: Path,
    *,
    lesson: str,
    target_rect: tuple[int, int, int, int] | None = None,
    control_rects: list[tuple[int, int, int, int]] | None = None,
    game_click_mode: bool = False,
    stop: bool = False,
) -> bool:
    if lesson not in TUTORIAL_POLICIES:
        raise ValueError(f"unknown tutorial lesson: {lesson}")
    return _atomic_json_write(
        Path(path),
        {
            "lesson": lesson,
            "target_rect": list(target_rect) if target_rect is not None else None,
            "control_rects": [list(rect) for rect in (control_rects or [])],
            "game_click_mode": bool(game_click_mode),
            "stop": bool(stop),
            "updated_at": time.time(),
        },
    )


def write_tutorial_result(
    path: Path,
    *,
    event: str,
    mode: str = "",
    dragging: bool | None = None,
) -> bool:
    payload = {
        "event": str(event),
        "mode": str(mode),
        "updated_at": time.time(),
    }
    if dragging is not None:
        payload["dragging"] = bool(dragging)
    return _atomic_json_write(
        Path(path),
        payload,
    )


class TutorialSessionReader:
    def __init__(self, path: Path, *, interval_seconds: float = 0.05) -> None:
        self.path = Path(path)
        self.interval_seconds = max(0.02, float(interval_seconds))
        self._next_poll_at = 0.0
        self.lesson = "movement"
        self.target_rect: tuple[int, int, int, int] | None = None
        self.control_rects: tuple[tuple[int, int, int, int], ...] = ()
        self.game_click_mode = False
        self.stop_requested = False
        self.last_ui_update_at = 0.0
        self.update(force=True)

    @property
    def policy(self) -> TutorialPolicy:
        return TUTORIAL_POLICIES[self.lesson]

    def update(self, now: float | None = None, *, force: bool = False) -> None:
        current = time.monotonic() if now is None else float(now)
        if not force and current < self._next_poll_at:
            return
        self._next_poll_at = current + self.interval_seconds
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return
        lesson = payload.get("lesson")
        if lesson in TUTORIAL_POLICIES:
            self.lesson = lesson
        rect = payload.get("target_rect")
        if isinstance(rect, list) and len(rect) == 4:
            try:
                x1, y1, x2, y2 = (int(value) for value in rect)
                self.target_rect = (x1, y1, x2, y2)
            except (TypeError, ValueError):
                self.target_rect = None
        else:
            self.target_rect = None
        parsed_controls = []
        raw_controls = payload.get("control_rects", [])
        if not isinstance(raw_controls, list):
            raw_controls = []
        for item in raw_controls:
            if not isinstance(item, list) or len(item) != 4:
                continue
            try:
                parsed_controls.append(tuple(int(value) for value in item))
            except (TypeError, ValueError):
                continue
        self.control_rects = tuple(parsed_controls)
        self.game_click_mode = bool(payload.get("game_click_mode", False))
        self.stop_requested = bool(payload.get("stop", False))
        try:
            self.last_ui_update_at = float(payload.get("updated_at", 0.0))
        except (TypeError, ValueError):
            self.last_ui_update_at = 0.0

    def _is_live(self) -> bool:
        # Expire stale regions quickly if the lesson was moved or closed.
        return time.time() - self.last_ui_update_at <= 0.50

    @staticmethod
    def _point_in_rect(
        point: tuple[int, int] | None,
        rect: tuple[int, int, int, int] | None,
    ) -> bool:
        if point is None or rect is None:
            return False
        x, y = point
        x1, y1, x2, y2 = rect
        return x1 <= int(x) <= x2 and y1 <= int(y) <= y2

    def point_is_target(self, point: tuple[int, int] | None) -> bool:
        return self._is_live() and self._point_in_rect(point, self.target_rect)

    def point_is_control(self, point: tuple[int, int] | None) -> bool:
        return self._is_live() and any(
            self._point_in_rect(point, rect) for rect in self.control_rects
        )

    def point_is_safe(self, point: tuple[int, int] | None) -> bool:
        return self.point_is_target(point) or self.point_is_control(point)
