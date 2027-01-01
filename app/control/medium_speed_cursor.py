"""Dedicated head-pointer mapping for the global medium-speed mode."""

from __future__ import annotations

import math
import statistics
from collections import deque
from dataclasses import dataclass, field


Bounds = tuple[int, int, int, int]


@dataclass(frozen=True)
class MediumSpeedCursorConfig:
    # The orange medium-speed gear is global, so its gain must not inherit any
    # window's aspect ratio. Fixed angular gains keep horizontal and vertical
    # motion balanced across applications.
    pixels_per_radian_x: float = 2250.0
    pixels_per_radian_y: float = 1875.0
    stick_radius_px: float = 3.0
    median_window: int = 3


@dataclass
class MediumSpeedCursor:
    config: MediumSpeedCursorConfig = field(default_factory=MediumSpeedCursorConfig)
    active: bool = False
    x: float = 0.0
    y: float = 0.0
    _neutral: tuple[float, float] = (0.0, 0.0)
    _origin: tuple[float, float] = (0.0, 0.0)
    _history_x: deque[float] = field(default_factory=deque)
    _history_y: deque[float] = field(default_factory=deque)

    def __post_init__(self) -> None:
        window = max(1, int(self.config.median_window))
        self._history_x = deque(maxlen=window)
        self._history_y = deque(maxlen=window)

    def enter(
        self,
        yaw: float,
        pitch: float,
        x: float,
        y: float,
    ) -> None:
        self.active = True
        self.x, self.y = float(x), float(y)
        self._neutral = (float(yaw), float(pitch))
        self._origin = (self.x, self.y)
        self._history_x.clear()
        self._history_y.clear()

    def exit(self) -> tuple[float, float]:
        self.active = False
        self._history_x.clear()
        self._history_y.clear()
        return self.x, self.y

    def update(
        self,
        yaw: float,
        pitch: float,
        *,
        screen_bounds: Bounds | None = None,
    ) -> tuple[float, float]:
        if not self.active:
            return self.x, self.y
        scale_x = max(1.0, float(self.config.pixels_per_radian_x))
        scale_y = max(1.0, float(self.config.pixels_per_radian_y))
        raw_x = self._origin[0] + (float(yaw) - self._neutral[0]) * scale_x
        raw_y = self._origin[1] + (float(pitch) - self._neutral[1]) * scale_y
        if screen_bounds is not None:
            limit_left, limit_top, limit_right, limit_bottom = screen_bounds
            raw_x = max(limit_left, min(limit_right, raw_x))
            raw_y = max(limit_top, min(limit_bottom, raw_y))
        self._history_x.append(raw_x)
        self._history_y.append(raw_y)
        target_x = float(statistics.median(self._history_x))
        target_y = float(statistics.median(self._history_y))
        if math.hypot(target_x - self.x, target_y - self.y) <= self.config.stick_radius_px:
            return self.x, self.y
        self.x, self.y = target_x, target_y
        return self.x, self.y
