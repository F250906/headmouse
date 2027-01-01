"""Shared speed settings for pointer control, tutorial and progress rings."""

from dataclasses import dataclass


# Keep the existing IDs in tutorial session files and diagnostic logs.
FAST = "desktop"
MEDIUM = "keyboard"
SLOW = "precision"


@dataclass(frozen=True)
class SpeedSettings:
    label: str
    debug_name: str
    bgr: tuple[int, int, int]
    expression_radius_px: float
    wide_radius_px: float

    @property
    def color(self) -> str:
        blue, green, red = self.bgr
        return f"#{red:02x}{green:02x}{blue:02x}"


SPEED_MODES = {
    FAST: SpeedSettings("快速", "FAST", (40, 220, 40), 12.0, 18.0),
    MEDIUM: SpeedSettings("中速", "MEDIUM", (0, 149, 255), 9.0, 13.0),
    SLOW: SpeedSettings("慢速", "SLOW", (255, 140, 0), 7.0, 9.0),
}

# From fast, the first completed ring selects medium, then slow, then fast.
SPEED_RING_ORDER = (MEDIUM, SLOW, FAST)
RING_COLORS = tuple(SPEED_MODES[mode].color for mode in SPEED_RING_ORDER)
LABEL_COLORS = {
    label: settings.color
    for mode, settings in SPEED_MODES.items()
    for label in (settings.label, settings.debug_name, mode.upper())
}


def cycled_control_mode(current: str, circles: int) -> str:
    """Advance from the speed that was active when this smile began."""
    index = SPEED_RING_ORDER.index(current)
    return SPEED_RING_ORDER[(index + max(0, int(circles))) % len(SPEED_RING_ORDER)]


def completed_mode_rings_before(target: str) -> int:
    """Return the number of filled inner rings preceding this target."""
    return SPEED_RING_ORDER.index(target)
