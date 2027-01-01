"""Lightweight in-frame skin for the OpenCV camera preview."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


GREEN = (154, 244, 67)  # BGR counterpart of the app's #43f49a accent.
WHITE = (245, 247, 248)
MUTED = (178, 186, 194)
AMBER = (80, 190, 255)
RED = (90, 105, 255)


def _font_path(bold: bool) -> str | None:
    candidates = (
        (Path("C:/Windows/Fonts/msyhbd.ttc"), Path("C:/Windows/Fonts/msyh.ttc"))
        if bold
        else (Path("C:/Windows/Fonts/msyh.ttc"), Path("C:/Windows/Fonts/msyhbd.ttc"))
    )
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


@lru_cache(maxsize=64)
def _text_bitmap(
    text: str,
    size: int,
    rgb: tuple[int, int, int],
    bold: bool,
) -> np.ndarray:
    path = _font_path(bold)
    font = ImageFont.truetype(path, size) if path else ImageFont.load_default()
    probe = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    draw = ImageDraw.Draw(probe)
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    width = max(1, right - left + 2)
    height = max(1, bottom - top + 2)
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.text((1 - left, 1 - top), text, font=font, fill=(*rgb, 255))
    return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGBA2BGRA)


def alpha_blit(frame: np.ndarray, image: np.ndarray | None, x: int, y: int) -> None:
    """Alpha blend a BGRA image into a BGR frame with clipping."""
    if image is None or image.ndim != 3 or image.shape[2] != 4:
        return
    frame_h, frame_w = frame.shape[:2]
    image_h, image_w = image.shape[:2]
    x1, y1 = max(0, int(x)), max(0, int(y))
    x2, y2 = min(frame_w, int(x) + image_w), min(frame_h, int(y) + image_h)
    if x1 >= x2 or y1 >= y2:
        return
    src = image[y1 - int(y):y2 - int(y), x1 - int(x):x2 - int(x)]
    dst = frame[y1:y2, x1:x2]
    alpha = src[:, :, 3:4].astype(np.float32) / 255.0
    dst[:] = (src[:, :, :3] * alpha + dst * (1.0 - alpha)).astype(np.uint8)


class CameraSkin:
    """Compose a borderless chrome around an untouched camera frame."""

    header_height = 82
    footer_height = 48
    side_width = 34
    button_width = 50

    def __init__(self, logo_path: Path | str | None = None) -> None:
        self.logo = None
        self._mask_cache: dict[tuple[int, int, int], np.ndarray] = {}
        self._shade_cache: dict[tuple[int, int, int], np.ndarray] = {}
        self._texture_cache: dict[tuple[int, int], np.ndarray] = {}
        if logo_path:
            # 由 Python 读取文件，避免 Windows 下中文目录导致 OpenCV 找不到图标。
            try:
                data = np.frombuffer(Path(logo_path).read_bytes(), dtype=np.uint8)
                loaded = cv2.imdecode(data, cv2.IMREAD_UNCHANGED) if data.size else None
            except (OSError, cv2.error):
                loaded = None
            if loaded is not None and loaded.ndim == 3 and loaded.shape[2] == 4:
                target_h = 58
                target_w = max(1, round(loaded.shape[1] * target_h / loaded.shape[0]))
                self.logo = cv2.resize(
                    loaded,
                    (target_w, target_h),
                    interpolation=cv2.INTER_AREA,
                )

    @staticmethod
    def _draw_finder_corners(frame: np.ndarray) -> None:
        h, w = frame.shape[:2]
        inset, length, thickness = 12, 20, 2
        color = (94, 150, 116)
        for x, sx in ((inset, 1), (w - inset, -1)):
            cv2.line(frame, (x, inset), (x + sx * length, inset), color, thickness)
            cv2.line(frame, (x, inset), (x, inset + length), color, thickness)
            cv2.line(frame, (x, h - inset), (x + sx * length, h - inset), color, thickness)
            cv2.line(frame, (x, h - inset), (x, h - inset - length), color, thickness)

    @staticmethod
    def _label(frame: np.ndarray, text: str, x: int, y: int, *, color=WHITE, size=14, bold=False) -> int:
        # The cache key uses RGB while the rest of this module exposes BGR.
        bitmap = _text_bitmap(text, size, tuple(reversed(color)), bold)
        alpha_blit(frame, bitmap, x, y)
        return bitmap.shape[1]

    @staticmethod
    def _vertical_gradient(
        frame: np.ndarray,
        y1: int,
        y2: int,
        top: tuple[int, int, int],
        bottom: tuple[int, int, int],
    ) -> None:
        y1 = max(0, int(y1))
        y2 = min(frame.shape[0], int(y2))
        span = max(1, y2 - y1 - 1)
        for y in range(y1, y2):
            mix = (y - y1) / span
            frame[y, :, :] = tuple(
                round(top[channel] * (1.0 - mix) + bottom[channel] * mix)
                for channel in range(3)
            )

    def _rounded_mask(self, width: int, height: int, radius: int) -> np.ndarray:
        key = (int(width), int(height), int(radius))
        cached = self._mask_cache.get(key)
        if cached is not None:
            return cached
        mask = np.zeros((height, width), dtype=np.uint8)
        cv2.rectangle(mask, (radius, 0), (width - radius - 1, height - 1), 255, -1)
        cv2.rectangle(mask, (0, radius), (width - 1, height - radius - 1), 255, -1)
        for center in (
            (radius, radius),
            (width - radius - 1, radius),
            (radius, height - radius - 1),
            (width - radius - 1, height - radius - 1),
        ):
            cv2.circle(mask, center, radius, 255, -1, cv2.LINE_AA)
        self._mask_cache[key] = mask
        return mask

    def _edge_shade(self, width: int, height: int, depth: int) -> np.ndarray:
        key = (int(width), int(height), int(depth))
        cached = self._shade_cache.get(key)
        if cached is not None:
            return cached
        yy, xx = np.indices((height, width))
        distance = np.minimum.reduce((xx, yy, width - 1 - xx, height - 1 - yy))
        transition = np.clip(distance.astype(np.float32) / max(1, depth), 0.0, 1.0)
        shade = 0.68 + 0.32 * transition
        self._shade_cache[key] = shade[:, :, None]
        return self._shade_cache[key]

    def _metal_texture(self, width: int, height: int) -> np.ndarray:
        """Return deterministic fine grain so the shell never flickers."""
        key = (int(width), int(height))
        cached = self._texture_cache.get(key)
        if cached is not None:
            return cached
        yy, xx = np.indices((height, width), dtype=np.int32)
        grain = (((xx * 17 + yy * 29 + (xx // 7) * 5) % 19) - 9).astype(np.int16)
        grain = np.clip(grain // 3, -2, 2)[:, :, None]
        self._texture_cache[key] = grain
        return grain

    @staticmethod
    def _rounded_border(
        frame: np.ndarray,
        x: int,
        y: int,
        width: int,
        height: int,
        radius: int,
        color: tuple[int, int, int],
        thickness: int,
    ) -> None:
        right, bottom = x + width - 1, y + height - 1
        cv2.line(frame, (x + radius, y), (right - radius, y), color, thickness, cv2.LINE_AA)
        cv2.line(frame, (x + radius, bottom), (right - radius, bottom), color, thickness, cv2.LINE_AA)
        cv2.line(frame, (x, y + radius), (x, bottom - radius), color, thickness, cv2.LINE_AA)
        cv2.line(frame, (right, y + radius), (right, bottom - radius), color, thickness, cv2.LINE_AA)
        cv2.ellipse(frame, (x + radius, y + radius), (radius, radius), 0, 180, 270, color, thickness, cv2.LINE_AA)
        cv2.ellipse(frame, (right - radius, y + radius), (radius, radius), 0, 270, 360, color, thickness, cv2.LINE_AA)
        cv2.ellipse(frame, (x + radius, bottom - radius), (radius, radius), 0, 90, 180, color, thickness, cv2.LINE_AA)
        cv2.ellipse(frame, (right - radius, bottom - radius), (radius, radius), 0, 0, 90, color, thickness, cv2.LINE_AA)

    @classmethod
    def output_size(cls, video_width: int, video_height: int) -> tuple[int, int]:
        return (
            int(video_width) + cls.side_width * 2,
            int(video_height) + cls.header_height + cls.footer_height,
        )

    @classmethod
    def hit_test(cls, x: float, y: float, width: int, height: int) -> str:
        """Return the custom-chrome zone at image coordinates."""
        del height
        if y < 0 or x < 0 or x >= width:
            return "outside"
        if y >= cls.header_height:
            return "client"
        if x >= width - cls.button_width:
            return "close"
        if x >= width - cls.button_width * 2:
            return "minimize"
        return "caption"

    def compose(
        self,
        video: np.ndarray,
        *,
        status: str,
        status_kind: str,
        speed: str,
        click_mode: str,
        hover_zone: str | None = None,
    ) -> np.ndarray:
        # Status remains available to callers and logs, but the user-facing
        # camera chrome is intentionally icon-only.
        del status, status_kind, speed, click_mode
        video_h, video_w = video.shape[:2]
        if video_h < 120 or video_w < 240:
            return video
        out_w, out_h = self.output_size(video_w, video_h)
        frame = np.full((out_h, out_w, 3), (43, 43, 40), dtype=np.uint8)
        self._vertical_gradient(frame, 0, self.header_height, (82, 67, 49), (48, 46, 42))
        self._vertical_gradient(
            frame,
            self.header_height + video_h,
            out_h,
            (48, 46, 42),
            (68, 58, 47),
        )
        frame[:] = np.clip(
            frame.astype(np.int16) + self._metal_texture(out_w, out_h),
            0,
            255,
        ).astype(np.uint8)
        video_x = self.side_width
        video_y = self.header_height
        frame[video_y:video_y + video_h, video_x:video_x + video_w] = video

        # One large chamfered upper armor plate replaces a black empty title
        # bar.  Mechanical depth comes from broad surfaces, not small decals.
        controls_left = out_w - self.button_width * 2
        top_plate = np.asarray(
            ((5, 5), (out_w - 6, 5), (out_w - 6, self.header_height - 18),
             (out_w - 18, self.header_height - 5), (18, self.header_height - 5),
             (5, self.header_height - 18)),
            dtype=np.int32,
        )
        cv2.fillPoly(frame, [top_plate], (57, 55, 50), cv2.LINE_AA)
        cv2.polylines(frame, [top_plate], True, (93, 89, 79), 2, cv2.LINE_AA)
        cv2.line(frame, (20, 10), (out_w - 20, 10), (113, 103, 88), 1, cv2.LINE_AA)
        cv2.rectangle(frame, (0, 0), (out_w - 1, out_h - 1), (91, 82, 69), 2)
        # A raised central spine and recessed lower channel make the header a
        # structural beam rather than a flat painted strip.
        spine = np.asarray(
            ((154, 14), (controls_left - 24, 14),
             (controls_left - 10, 28), (controls_left - 18, 45),
             (160, 45), (146, 30)),
            dtype=np.int32,
        )
        cv2.fillPoly(frame, [spine], (67, 66, 62), cv2.LINE_AA)
        cv2.polylines(frame, [spine], True, (105, 103, 94), 2, cv2.LINE_AA)
        cv2.line(frame, (166, 21), (controls_left - 31, 21), (127, 122, 108), 1, cv2.LINE_AA)
        cv2.line(frame, (172, 38), (controls_left - 28, 38), (38, 41, 42), 2, cv2.LINE_AA)
        radius = 18
        video_mask = self._rounded_mask(video_w, video_h, radius)
        shaded_video = (
            video.astype(np.float32) * self._edge_shade(video_w, video_h, 16)
        ).astype(np.uint8)
        video_region = frame[video_y:video_y + video_h, video_x:video_x + video_w]
        np.copyto(video_region, shaded_video, where=video_mask[:, :, None].astype(bool))
        # The metallic lip deliberately overlaps the picture, like a photo or
        # avatar frame, rather than leaving a black gap between two rectangles.
        self._rounded_border(
            frame,
            video_x - 2,
            video_y - 2,
            video_w + 4,
            video_h + 4,
            radius + 2,
            (17, 20, 23),
            5,
        )
        self._rounded_border(
            frame,
            video_x,
            video_y,
            video_w,
            video_h,
            radius,
            (81, 91, 91),
            2,
        )
        self._rounded_border(
            frame,
            video_x + 3,
            video_y + 3,
            video_w - 6,
            video_h - 6,
            radius - 3,
            (48, 75, 48),
            7,
        )
        self._rounded_border(
            frame,
            video_x + 4,
            video_y + 4,
            video_w - 8,
            video_h - 8,
            radius - 4,
            (108, 190, 68),
            3,
        )
        center = out_w // 2

        # Broad continuous side armor makes the frame read as one cockpit
        # structure.  There are deliberately no point-like status lamps.
        video_bottom = video_y + video_h
        left_rail = np.asarray(
            ((3, video_y + 26), (video_x - 5, video_y + 9),
             (video_x - 5, video_bottom - 9), (3, video_bottom - 26)),
            dtype=np.int32,
        )
        right_rail = np.asarray(
            ((out_w - 4, video_y + 26), (video_x + video_w + 4, video_y + 9),
             (video_x + video_w + 4, video_bottom - 9), (out_w - 4, video_bottom - 26)),
            dtype=np.int32,
        )
        for rail in (left_rail, right_rail):
            cv2.fillPoly(frame, [rail], (50, 51, 49), cv2.LINE_AA)
            cv2.polylines(frame, [rail], True, (91, 94, 88), 2, cv2.LINE_AA)
        cv2.line(frame, (9, video_y + 42), (9, video_bottom - 42), (73, 79, 75), 4, cv2.LINE_AA)
        cv2.line(frame, (out_w - 10, video_y + 42), (out_w - 10, video_bottom - 42), (73, 79, 75), 4, cv2.LINE_AA)
        # Three diagonal load ribs on each side visually connect top and lower
        # armor.  They occupy the frame, not the camera image.
        rib_color = (101, 99, 89)
        rib_shadow = (29, 33, 35)
        for rail_x, direction in ((5, 1), (out_w - 6, -1)):
            for ratio in (0.24, 0.50, 0.76):
                rib_y = video_y + round(video_h * ratio)
                cv2.line(
                    frame,
                    (rail_x, rib_y - 15),
                    (rail_x + direction * 20, rib_y + 5),
                    rib_shadow,
                    7,
                    cv2.LINE_AA,
                )
                cv2.line(
                    frame,
                    (rail_x, rib_y - 17),
                    (rail_x + direction * 20, rib_y + 3),
                    rib_color,
                    3,
                    cv2.LINE_AA,
                )

        # Corner gussets overlap the lip slightly, like a physical retaining
        # bracket.  Their large surfaces add depth without visual confetti.
        gussets = (
            ((2, video_y + 8), (video_x + 28, video_y + 8), (video_x + 8, video_y + 28), (2, video_y + 46)),
            ((out_w - 3, video_y + 8), (video_x + video_w - 29, video_y + 8),
             (video_x + video_w - 9, video_y + 28), (out_w - 3, video_y + 46)),
            ((2, video_bottom - 9), (video_x + 28, video_bottom - 9),
             (video_x + 8, video_bottom - 29), (2, video_bottom - 47)),
            ((out_w - 3, video_bottom - 9), (video_x + video_w - 29, video_bottom - 9),
             (video_x + video_w - 9, video_bottom - 29), (out_w - 3, video_bottom - 47)),
        )
        for points in gussets:
            plate = np.asarray(points, dtype=np.int32)
            cv2.fillPoly(frame, [plate], (61, 62, 59), cv2.LINE_AA)
            cv2.polylines(frame, [plate], True, (111, 106, 94), 2, cv2.LINE_AA)

        # Recessed fasteners use light/shadow pairs so they read as hardware,
        # not additional indicator dots.
        for bolt_x in (13, out_w - 14):
            for bolt_y in (video_y + 62, video_bottom - 62):
                cv2.circle(frame, (bolt_x + 1, bolt_y + 1), 5, (23, 27, 29), -1, cv2.LINE_AA)
                cv2.circle(frame, (bolt_x, bolt_y), 4, (88, 89, 84), -1, cv2.LINE_AA)
                cv2.line(frame, (bolt_x - 2, bolt_y), (bolt_x + 2, bolt_y), (35, 38, 39), 1, cv2.LINE_AA)

        # The logo becomes a corner badge that crosses the frame/image seam.
        if self.logo is not None:
            logo_x = 14
            logo_y = self.header_height - self.logo.shape[0] + 9
            badge_center = (
                logo_x + self.logo.shape[1] // 2,
                logo_y + self.logo.shape[0] // 2,
            )
            badge_w = self.logo.shape[1] + 24
            badge_h = self.logo.shape[0] + 14
            bx = badge_center[0] - badge_w // 2
            by = badge_center[1] - badge_h // 2
            cut = 9
            badge = np.asarray(
                ((bx + cut, by), (bx + badge_w - cut, by),
                 (bx + badge_w, by + cut), (bx + badge_w, by + badge_h - cut),
                 (bx + badge_w - cut, by + badge_h), (bx + cut, by + badge_h),
                 (bx, by + badge_h - cut), (bx, by + cut)),
                dtype=np.int32,
            )
            cv2.fillPoly(frame, [badge], (27, 30, 31), cv2.LINE_AA)
            cv2.polylines(frame, [badge], True, (72, 139, 98), 2, cv2.LINE_AA)
            inner_badge = badge.copy()
            inner_badge[:, 0] = badge_center[0] + ((inner_badge[:, 0] - badge_center[0]) * 0.91).astype(np.int32)
            inner_badge[:, 1] = badge_center[1] + ((inner_badge[:, 1] - badge_center[1]) * 0.82).astype(np.int32)
            cv2.polylines(frame, [inner_badge], True, (58, 66, 64), 1, cv2.LINE_AA)
            for bolt_x in (bx + 11, bx + badge_w - 11):
                cv2.circle(frame, (bolt_x, badge_center[1]), 3, (99, 98, 90), -1, cv2.LINE_AA)
                cv2.circle(frame, (bolt_x, badge_center[1]), 1, (27, 31, 33), -1, cv2.LINE_AA)
            alpha_blit(frame, self.logo, logo_x, logo_y)
            energy_x1 = badge_center[0] + self.logo.shape[1] // 2 + 17
            energy_x2 = controls_left - 18
            energy_y = self.header_height - 9
            cv2.line(frame, (energy_x1, energy_y), (energy_x2, energy_y), (43, 70, 45), 9, cv2.LINE_AA)
            cv2.line(frame, (energy_x1, energy_y), (energy_x2, energy_y), (105, 188, 67), 4, cv2.LINE_AA)

        # Bottom center status lamp echoes the green ring in the logo.
        lamp_y = out_h - 16
        lamp_housing = np.asarray(
            ((center - 48, lamp_y - 8), (center + 48, lamp_y - 8),
             (center + 39, lamp_y + 8), (center - 39, lamp_y + 8)),
            dtype=np.int32,
        )
        cv2.fillPoly(frame, [lamp_housing], (29, 31, 31), cv2.LINE_AA)
        cv2.polylines(frame, [lamp_housing], True, (65, 69, 67), 1, cv2.LINE_AA)
        cv2.line(frame, (center - 118, lamp_y), (center - 48, lamp_y), (62, 65, 63), 1, cv2.LINE_AA)
        cv2.line(frame, (center + 48, lamp_y), (center + 118, lamp_y), (62, 65, 63), 1, cv2.LINE_AA)
        cv2.rectangle(frame, (center - 46, lamp_y - 3), (center + 46, lamp_y + 3), (42, 70, 46), -1)
        cv2.rectangle(frame, (center - 38, lamp_y - 2), (center + 38, lamp_y + 2), (104, 187, 66), -1)

        # Paired exhaust banks anchor the lower deck and balance the control
        # pod above.  The slots share one angle and spacing as a real assembly.
        for vent_center in (center - 174, center + 174):
            for offset in (-24, -12, 0, 12, 24):
                x = vent_center + offset
                cv2.line(frame, (x - 5, lamp_y - 5), (x + 3, lamp_y + 4), (24, 29, 31), 5, cv2.LINE_AA)
                cv2.line(frame, (x - 5, lamp_y - 6), (x + 3, lamp_y + 3), (86, 87, 82), 1, cv2.LINE_AA)

        # The caption controls are individual armored switches inside one
        # control pod.  Their large rectangular hit areas remain unchanged.
        control_pod = np.asarray(
            ((controls_left - 14, 7), (out_w - 5, 7),
             (out_w - 5, self.header_height - 9),
             (out_w - 17, self.header_height - 3),
             (controls_left - 14, self.header_height - 3),
             (controls_left - 25, self.header_height - 17),
             (controls_left - 25, 22)),
            dtype=np.int32,
        )
        cv2.fillPoly(frame, [control_pod], (39, 43, 45), cv2.LINE_AA)
        cv2.polylines(frame, [control_pod], True, (103, 101, 92), 2, cv2.LINE_AA)

        button_top = 16
        button_bottom = self.header_height - 16
        button_polys = []
        for index in range(2):
            x1 = controls_left + index * self.button_width + 5
            x2 = controls_left + (index + 1) * self.button_width - 5
            cut = 7
            poly = np.asarray(
                ((x1 + cut, button_top), (x2 - cut, button_top),
                 (x2, button_top + cut), (x2, button_bottom - cut),
                 (x2 - cut, button_bottom), (x1 + cut, button_bottom),
                 (x1, button_bottom - cut), (x1, button_top + cut)),
                dtype=np.int32,
            )
            button_polys.append(poly)
        for index, poly in enumerate(button_polys):
            zone = "minimize" if index == 0 else "close"
            if hover_zone == zone:
                fill = (69, 91, 78) if zone == "minimize" else (66, 70, 151)
                outline = (123, 205, 151) if zone == "minimize" else (118, 126, 241)
            else:
                fill = (54, 57, 56)
                outline = (91, 93, 88)
            cv2.fillPoly(frame, [poly], fill, cv2.LINE_AA)
            cv2.polylines(frame, [poly], True, outline, 2, cv2.LINE_AA)
            inner = poly.copy()
            center_x = controls_left + index * self.button_width + self.button_width // 2
            center_y = self.header_height // 2
            inner[:, 0] = center_x + ((inner[:, 0] - center_x) * 0.78).astype(np.int32)
            inner[:, 1] = center_y + ((inner[:, 1] - center_y) * 0.72).astype(np.int32)
            cv2.polylines(frame, [inner], True, (37, 42, 43), 1, cv2.LINE_AA)

        min_cx = out_w - self.button_width - self.button_width // 2
        close_cx = out_w - self.button_width // 2
        glyph_y = self.header_height // 2
        glyph_color = (178, 185, 182) if hover_zone != "minimize" else (220, 245, 228)
        # Familiar minimize dash with a subtle recessed shadow that still
        # fits the mechanical control pod.
        cv2.line(frame, (min_cx - 9, glyph_y + 4), (min_cx + 9, glyph_y + 4), glyph_color, 3, cv2.LINE_AA)
        cv2.line(frame, (min_cx - 8, glyph_y + 8), (min_cx + 8, glyph_y + 8), (70, 78, 76), 2, cv2.LINE_AA)
        close_color = (145, 148, 151) if hover_zone != "close" else (242, 245, 247)
        cv2.line(frame, (close_cx - 7, glyph_y - 7), (close_cx + 7, glyph_y + 7), close_color, 3, cv2.LINE_AA)
        cv2.line(frame, (close_cx + 7, glyph_y - 7), (close_cx - 7, glyph_y + 7), close_color, 3, cv2.LINE_AA)
        return frame

