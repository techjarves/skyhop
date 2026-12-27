"""Draw Skyhop's icons from the same shapes as desktop/src/logo.svg. Run after changing the mark."""
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "desktop" / "assets"
SETUP_ART = REPO.parent / "setup" / "art"


def curve(p0, p1, p2, p3, n=400):
    for i in range(n + 1):
        t = i / n
        yield tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t**2 * c + t**3 * d
                    for a, b, c, d in zip(p0, p1, p2, p3))


def mark(size: int, tile: bool, arc, near, far) -> Image.Image:
    k = 4 * size / 256  # drawn four times too big, then smoothed down
    image = Image.new("RGBA", (4 * size, 4 * size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def dot(x, y, r, color):
        draw.ellipse([(x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k], fill=color)

    if tile:
        draw.rounded_rectangle([12 * k, 12 * k, 244 * k, 244 * k], 56 * k, fill="#12312f")
        for x, y in curve((70, 164), (76, 92), (172, 72), (186, 146)):
            dot(x, y, 9, arc)
        dot(70, 172, 17, near)
        dot(187, 172, 25, far)
    else:  # for the menu bar and taskbar: no tile, thicker
        for x, y in curve((44, 160), (52, 56), (184, 40), (200, 128)):
            dot(x, y, 13, arc)
        dot(44, 184, 27, near)
        dot(200, 184, 38, far)
    return image.resize((size, size), Image.LANCZOS)


def dock(size: int, opened: bool = False) -> Image.Image:
    """The Mac icon, on Apple's grid so it is as big as its neighbours: Skyhop's hop at dusk, or an arrow while the bar is open."""
    big, k = 1024, 1024 / 256
    tile = Image.new("L", (2 * big, 2 * big), 0)
    ImageDraw.Draw(tile).rounded_rectangle([200, 200, 1848, 1848], 370, fill=255)
    tile = tile.resize((big, big), Image.LANCZOS)

    face = Image.new("RGB", (1, big))
    top, bottom = (31, 112, 107), (8, 34, 40)
    for y in range(big):
        t = min(max((y - 100) / 824, 0), 1)
        face.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)))
    face = face.resize((big, big)).convert("RGBA")

    def glow(box, color, blur):
        light = Image.new("RGBA", (big, big), color[:3] + (0,))
        ImageDraw.Draw(light).ellipse(box, fill=color)
        face.alpha_composite(light.filter(ImageFilter.GaussianBlur(blur)))

    glow([430, 760, 1080, 1160], (255, 170, 120, 215), 90)
    glow([80, -60, 620, 260], (160, 240, 226, 90), 90)

    art = Image.new("RGBA", (2 * big, 2 * big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(art)

    def dot(x, y, r, color):
        draw.ellipse([(x - r) * 2 * k, (y - r) * 2 * k, (x + r) * 2 * k, (y + r) * 2 * k], fill=color)

    if opened:
        for a, b in (((88, 112), (128, 152)), ((128, 152), (168, 112))):
            for i in range(401):
                dot(a[0] + (b[0] - a[0]) * i / 400, a[1] + (b[1] - a[1]) * i / 400, 9, "#ffffff")
    else:
        for x, y in curve((78, 155), (83, 92), (163, 76), (174, 140)):
            dot(x, y, 8, "#7fe0d0")
        dot(78, 161, 14.5, "#7fe0d0")
        dot(175, 161, 21.5, "#ffffff")
    art = art.resize((big, big), Image.LANCZOS)
    shade = Image.new("RGBA", (big, big), (4, 20, 24, 0))
    shade.putalpha(art.getchannel("A").filter(ImageFilter.GaussianBlur(16)).point(lambda a: a // 2))
    face.alpha_composite(shade, (0, 10))
    face.alpha_composite(art)

    # a thin lit edge, brighter at the top
    inner = tile.filter(ImageFilter.MinFilter(7))
    edge = ImageChops.subtract(tile, inner).point(lambda a: a * 90 // 255)
    face.alpha_composite(Image.merge("RGBA", [Image.new("L", (big, big), 255)] * 3 + [edge]))

    icon = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    shadow.putalpha(tile.filter(ImageFilter.GaussianBlur(12)).point(lambda a: a * 3 // 10))
    icon.alpha_composite(shadow.crop((0, 0, big, big - 10)), (0, 10))
    face.putalpha(tile)
    icon.alpha_composite(face)
    return icon.resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    app = lambda n: mark(n, True, "#7fe0d0", "#7fe0d0", "#ffffff")
    app(512).save(OUT / "icon.png")
    app(256).save(OUT / "icon.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    app(32).save(OUT / "tray.png")
    dock(512).save(OUT / "dock.png")
    dock(512, opened=True).save(OUT / "dock-open.png")
    for n, name in ((18, "trayTemplate.png"), (36, "trayTemplate@2x.png")):
        mark(n, False, "#000000", "#000000", "#000000").save(OUT / name)
    SETUP_ART.mkdir(parents=True, exist_ok=True)
    app(192).save(SETUP_ART / "mark-192.png")
    with tempfile.TemporaryDirectory() as folder:
        iconset = Path(folder) / "skyhop.iconset"
        iconset.mkdir()
        for n in (16, 32, 128, 256, 512):
            dock(n).save(iconset / f"icon_{n}x{n}.png")
            dock(2 * n).save(iconset / f"icon_{n}x{n}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(OUT / "skyhop.icns")], check=True)


if __name__ == "__main__":
    main()
