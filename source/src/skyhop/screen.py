"""Screen capture and the mapping between screenshot pixels and real screen pixels.

The model always sees a downscaled screenshot. Every coordinate it returns is in
that image's pixel space, so we keep the scale and monitor offset to map back.
"""

from __future__ import annotations

import base64
import io
import sys
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw

from skyhop import apps_seen, wayland

JPEG_QUALITY = 70
VISIBLE = 24  # a pixel brighter or darker than this, 0..255, has changed


@dataclass
class Screenshot:
    image: Image.Image
    scale: float  # real pixels per image pixel
    left: int  # monitor origin in real pixels
    top: int

    @property
    def width(self) -> int:
        return self.image.width

    @property
    def height(self) -> int:
        return self.image.height

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        x = min(max(x, 0), self.width - 1)
        y = min(max(y, 0), self.height - 1)
        return self.left + round(x * self.scale), self.top + round(y * self.scale)

    def jpeg(self) -> bytes:
        """JPEG at quality 70: a third of the PNG's size and encoded in a tenth of the time, measured."""
        buf = io.BytesIO()
        self.image.convert("RGB").save(buf, "JPEG", quality=JPEG_QUALITY)
        return buf.getvalue()

    def data_url(self) -> str:
        return "data:image/jpeg;base64," + base64.b64encode(self.jpeg()).decode("ascii")


def changed_share(a: Image.Image, b: Image.Image) -> float:
    """The share of pixels, 0..1, that look different in two screenshots."""
    if a.size != b.size:
        return 1.0
    diff = ImageChops.difference(a.convert("L"), b.convert("L"))
    return diff.point(lambda v: 255 if v > VISIBLE else 0).histogram()[255] / (a.width * a.height)


def enable_dpi_awareness() -> None:
    """Make Windows report physical pixels everywhere (capture, mouse, overlay)."""
    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def fit(image: Image.Image, max_width: int, left: int = 0, top: int = 0) -> Screenshot:
    scale = 1.0
    if image.width > max_width:
        scale = image.width / max_width
        image = image.resize((max_width, round(image.height / scale)), Image.BILINEAR)
    return Screenshot(image=image, scale=scale, left=left, top=top)


def draw_grid(image: Image.Image, step: int = 100) -> Image.Image:
    """Overlay a faint labelled grid. Vision models place clicks far better with it."""
    img = image.convert("RGB").copy()
    draw = ImageDraw.Draw(img, "RGBA")
    for x in range(step, img.width, step):
        draw.line([(x, 0), (x, img.height)], fill=(255, 0, 80, 60), width=1)
        draw.text((x + 2, 2), str(x), fill=(255, 0, 80, 200))
    for y in range(step, img.height, step):
        draw.line([(0, y), (img.width, y)], fill=(255, 0, 80, 60), width=1)
        draw.text((2, y + 2), str(y), fill=(255, 0, 80, 200))
    return img


def _mss():
    import mss

    return (getattr(mss, "MSS", None) or mss.mss)()  # mss >= 10 renamed the class


def _primary(sct) -> dict:
    # monitors[0] is the union of all screens; [1] is the primary one.
    return sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]


def primary_display() -> tuple[int, int, int, int]:
    """Left, top, right and bottom of the display `capture` shows."""
    if wayland.running() and (area := wayland.desktop().area) is not None:
        return area.rect
    with _mss() as sct:
        mon = _primary(sct)
    return mon["left"], mon["top"], mon["left"] + mon["width"], mon["top"] + mon["height"]


def cover(image: Image.Image, areas: list, left: int, top: int, scale: float) -> Image.Image:
    """Black out what the AI must not see. `areas`: (rectangle on the screen, hide it or not), the front one last."""
    if not areas:
        return image
    mask = Image.new("1", image.size)
    draw = ImageDraw.Draw(mask)
    for (x1, y1, x2, y2), hide in areas:
        if x2 > x1 and y2 > y1:
            draw.rectangle([round((x1 - left) * scale), round((y1 - top) * scale), round((x2 - left) * scale) - 1, round((y2 - top) * scale) - 1],
                           fill=int(hide))
    image.paste((0, 0, 0), mask=mask)
    return image


def capture(max_width: int = 1280, grid: bool = True, hide_secrets: bool = True) -> Screenshot:
    if wayland.running():
        image, (left, top, right, _) = wayland.desktop().picture()
        if hide_secrets and wayland.passwords_showing(apps_seen.SECRETS):  # asked after the picture: one that opened just now counts
            raise wayland.PasswordsOpen()
        width = right - left
    else:
        with _mss() as sct:
            mon = _primary(sct)
            raw = sct.grab(mon)
        image, left, top, width = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX"), mon["left"], mon["top"], mon["width"]
    if hide_secrets:
        image = cover(image, apps_seen.secret_areas(apps_seen.windows()), left, top, image.width / width)
    pixels = image.width
    shot = fit(image, max_width, left, top)
    if wayland.running():  # the desktop's picture can have other pixels than the X server
        shot.scale *= width / pixels
    if grid:
        shot.image = draw_grid(shot.image)
    return shot
