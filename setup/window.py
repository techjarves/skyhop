"""Skyhop's setup window: the welcome window's look, with one bar for the whole setup.

The scene on the left is a picture taken from the welcome window (scripts/make_setup_art.cjs). What
moves is drawn here, on top of it.

Takes the same arguments as setup.py, which it runs as a separate program so that the window never
freezes. Drawn with tkinter, which comes with the Python that setup fetches first.

Exit codes: 0 ready, 1 failed (and the user has seen why), 130 stopped by the user. Any other code
means that no window could be opened, and the launcher carries on in the terminal.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import os  # noqa: E402
import queue  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from progress import Progress  # noqa: E402

READY, FAILED, NO_WINDOW, STOPPED = 0, 1, 3, 130
WIDTH, HEIGHT = 940, 720  # the same as the welcome window that follows
STAGE = 380  # how wide the scene is
LEFT, RIGHT = STAGE + 44, WIDTH - 44
STRIPS = 0, 196, 456, HEIGHT  # where the scene's three pictures meet, as in make_setup_art.cjs
CARD = 306, 450  # top and bottom of the panel with the bar; inside the middle strip, see hop()
HOP = (36, 158), (92, 4), (214, 139)  # the pointer's way across the little screen, as in setup.html
MAC_FRAME = ("titled", "closable", "miniaturizable", "fullsizecontentview")
ROUND = 4.6  # seconds for one hop there and back
FRAME_MS = 33
LIGHT = {"page": "#fafafa", "card": "#ffffff", "ink": "#191c1e", "muted": "#646c70", "track": "#e2e5e6", "accent": "#0b7468",
         "accent_ink": "#ffffff", "button": "#ffffff", "error": "#b3261e"}
DARK = {"page": "#17191c", "card": "#212529", "ink": "#eef1f2", "muted": "#969fa3", "track": "#33393d", "accent": "#6fd6c5",
        "accent_ink": "#0c2320", "button": "#212529", "error": "#ff9b92"}


def output(*command: str) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def dark(root: Path) -> bool:
    """The theme chosen in Skyhop's settings, else the system's."""
    theme = os.environ.get("SKYHOP_THEME", "")
    try:
        theme = theme or json.loads((root / "data" / "config.json").read_text(encoding="utf-8")).get("theme", "")
    except (OSError, ValueError, AttributeError):
        pass
    if theme in ("light", "dark"):
        return theme == "dark"
    if sys.platform == "darwin":
        return "Dark" in output("/usr/bin/defaults", "read", "-g", "AppleInterfaceStyle")
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
        except OSError:
            return False
    return "dark" in output("gsettings", "get", "org.gnome.desktop.interface", "color-scheme")


class Worker:
    """setup.py running on its own, and what it says."""

    def __init__(self, arguments: list[str]) -> None:
        self.events: queue.Queue[dict] = queue.Queue()
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        self.process = subprocess.Popen([sys.executable, "-I", "-u", str(HERE / "setup.py"), *arguments, "--events"],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, encoding="utf-8", errors="replace", **options)
        self.errors: list[str] = []
        listener = threading.Thread(target=self._errors, daemon=True)
        listener.start()
        threading.Thread(target=self._read, args=(listener,), daemon=True).start()

    def _errors(self) -> None:
        for text in self.process.stderr:
            self.errors = [*self.errors[-20:], text]

    def _read(self, listener: threading.Thread) -> None:
        ended = False
        for text in self.process.stdout:
            try:
                event = json.loads(text)
            except ValueError:
                continue
            if isinstance(event, dict):
                ended = ended or "done" in event or "error" in event
                self.events.put(event)
        self.process.wait()
        listener.join(2)
        if not ended:  # it crashed without a word
            last = next((e.strip() for e in reversed(self.errors) if e.strip()), "")
            self.events.put({"error": f"Setup stopped unexpectedly. {last}"[:300]})

    def stop(self) -> None:
        """End setup and everything it started, such as pip or the disk image tool."""
        if self.process.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(self.process.pid), "/T", "/F"], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            self.process.kill()


def glide(x: float) -> float:
    """Slow, quick, slow, from 0 to 1."""
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def on_the_way(t: float) -> tuple[float, float]:
    """Where the pointer is, t of the way along its hop."""
    return tuple((1 - t) ** 2 * a + 2 * (1 - t) * t * b + t * t * c for a, b, c in zip(*HOP))


class Window:
    def __init__(self, arguments: list[str], root: Path, system: str) -> None:
        import tkinter as tk
        from tkinter import font

        if sys.platform == "win32":
            import ctypes

            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp on high-resolution screens
            except (AttributeError, OSError):
                pass
        self.arguments, self.system = arguments, system
        self.parts = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))["systems"][system]
        self.color = DARK if dark(root) else LIGHT
        self.tk = tk.Tk(className="Skyhop")
        self.tk.withdraw()
        self.tk.title("Skyhop setup")
        # macOS already counts in points; elsewhere the screen's own resolution says how big things are, in
        # the sizes the artwork comes in, and never bigger than the screen.
        self.scale = 1.0
        if sys.platform != "darwin":
            wanted = min(self.tk.winfo_fpixels("1i") / 96, self.tk.winfo_screenheight() * 0.94 / HEIGHT)
            self.scale = max((size for size in (1.0, 1.5, 2.0) if size <= wanted + 0.01), default=1.0)
        self.art = "other"
        if sys.platform == "darwin":
            try:  # no title bar of its own, as in the welcome window, and the buttons follow Skyhop's theme
                self.tk.tk.call("wm", "attributes", ".", "-appearance", "darkaqua" if self.color is DARK else "aqua")
                self.tk.tk.call("wm", "attributes", ".", "-stylemask", MAC_FRAME)
                self.art = "mac"
            except tk.TclError:
                pass
        self.layout = json.loads((HERE / "art" / "layout.json").read_text(encoding="utf-8"))[self.art]
        s = self.scale
        family = font.nametofont("TkDefaultFont").actual("family")
        self.fonts = {name: font.Font(family=family, size=-round(size * s), weight=weight)
                      for name, size, weight in (("title", 30, "bold"), ("lead", 15, "normal"), ("text", 14, "normal"),
                                                 ("small", 13, "normal"), ("button", 14, "bold"), ("share", 38, "bold"))}
        self.canvas = tk.Canvas(self.tk, width=WIDTH * s, height=HEIGHT * s, bg=self.color["page"], highlightthickness=0)
        self.canvas.pack()
        self.icon = tk.PhotoImage(file=str(HERE / "art" / "mark-192.png"))
        self.tk.iconphoto(True, self.icon)
        high = [b - a for a, b in zip(STRIPS, STRIPS[1:])]
        self.top = self.picture(f"top-{self.art}", STAGE, high[0])
        self.scene = self.picture(f"scene-{self.art}", STAGE, high[1])
        self.pointer = self.picture("pointer", 44, 44)
        self.steps = [self.picture(f"steps-{self.art}-{n}", STAGE, high[2]) for n in range(3)]
        self.tk.resizable(False, False)
        self.tk.protocol("WM_DELETE_WINDOW", self.leave)
        self.tk.bind("<Escape>", lambda _: self.leave())
        self.tk.bind("<Return>", lambda _: self.retry() if self.failed else None)
        self.code = STOPPED
        self.failed = False
        self.shown = 0.0
        self.timer: str | None = None
        self.clock = time.monotonic
        self.start()
        self.tk.update_idletasks()
        x = (self.tk.winfo_screenwidth() - round(WIDTH * s)) // 2
        y = (self.tk.winfo_screenheight() - round(HEIGHT * s)) // 2
        place = f"{round(WIDTH * s)}x{round(HEIGHT * s)}+{x}+{y}"
        self.tk.geometry(place)
        if self.art == "mac":  # once more, now that the window has its size: Tk works both out from each other
            self.tk.update_idletasks()
            self.tk.title("")
            self.tk.tk.call("wm", "attributes", ".", "-stylemask", MAC_FRAME)
            self.tk.geometry(place)
        self.tk.deiconify()
        self.tk.lift()
        self.tk.attributes("-topmost", True)  # in front of the terminal once, not forever
        self.tk.after(600, lambda: self.tk.attributes("-topmost", False))
        self.tk.focus_force()

    # -- drawing -----------------------------------------------------------------

    def text(self, x, y, words, style="text", color="ink", anchor="nw", **more):
        s = self.scale
        return self.canvas.create_text(x * s, y * s, text=words, font=self.fonts[style], fill=self.color[color],
                                       anchor=anchor, **more)

    def pill(self, left, y, right, color, thick):
        s = self.scale
        half = thick / 2
        return self.canvas.create_line((left + half) * s, y * s, max(right - half, left + half + 0.01) * s, y * s,
                                       fill=self.color[color], width=thick * s, capstyle="round")

    def panel(self, left, top, right, bottom, color, edge="", corner=10):
        """A rounded rectangle, with a hairline around it when `edge` names a color."""
        s = self.scale
        if edge:
            self.panel(left, top, right, bottom, edge, corner=corner)
            left, top, right, bottom, corner = left + 1, top + 1, right - 1, bottom - 1, corner - 1
        x0, y0, x1, y1 = (v * s for v in (left + corner, top + corner, right - corner, bottom - corner))
        return self.canvas.create_polygon(x0, y0, x1, y0, x1, y1, x0, y1, fill=self.color[color],
                                          outline=self.color[color], width=2 * corner * s, joinstyle="round")

    def picture(self, name, wide, high):
        """A piece of artwork that is `wide` by `high`; on a Mac at the screen's full sharpness."""
        import tkinter as tk

        if sys.platform == "darwin":
            try:
                return self.tk.tk.call("image", "create", "nsimage", "-source", str(HERE / "art" / f"{name}@2x.png"),
                                       "-as", "file", "-width", wide, "-height", high)
            except tk.TclError:  # an older Tk: plain pictures, one pixel for each point
                return tk.PhotoImage(file=str(HERE / "art" / f"{name.replace('-mac', '-other')}@1x.png"))
        return tk.PhotoImage(file=str(HERE / "art" / f"{name}@{self.scale:g}x.png"))

    def button(self, right, words, action, main=False):
        """A rounded button that ends at `right`; returns where it starts."""
        s, top, tag = self.scale, HEIGHT - 64, f"button-{words}"
        wide = self.fonts["button"].measure(words) / s + 40
        before = set(self.canvas.find_all())
        self.panel(right - wide, top, right, top + 40, "accent" if main else "button", "accent" if main else "track")
        self.text(right - wide / 2, top + 20, words, "button", "accent_ink" if main else "ink", "center")
        for item in set(self.canvas.find_all()) - before:
            self.canvas.addtag_withtag(tag, item)
        self.canvas.tag_bind(tag, "<ButtonRelease-1>", lambda _: action())
        self.canvas.tag_bind(tag, "<Enter>", lambda _: self.canvas.configure(cursor="hand2"))
        self.canvas.tag_bind(tag, "<Leave>", lambda _: self.canvas.configure(cursor=""))
        return right - wide

    def head(self, title, lead):
        s = self.scale
        self.canvas.delete("all")
        self.canvas.configure(cursor="")
        self.canvas.create_image(0, 0, image=self.top, anchor="nw")
        self.middle = self.canvas.create_image(0, STRIPS[1] * s, image=self.scene, anchor="nw")
        self.list = self.canvas.create_image(0, STRIPS[2] * s, image=self.steps[0], anchor="nw")
        self.trail = self.canvas.create_line(0, 0, 0, 0, fill="#7fe0d0", width=2.5 * s, capstyle="round", state="hidden")
        self.ring = self.canvas.create_oval(0, 0, 0, 0, outline="#ffb98a", width=2 * s, state="hidden")
        self.arrow = self.canvas.create_image(0, 0, image=self.pointer, anchor="nw")
        self.hop(0)
        self.text(LEFT, 214, title, "title")
        self.text(LEFT, 258, lead, "lead", "muted", width=(RIGHT - LEFT) * s)

    def hop(self, at: float) -> None:
        """The pointer crosses the little screen, presses its button and goes back; `at` runs from 0 to 1."""
        s, (left, top) = self.scale, self.layout
        # Tk on a Mac draws the wrong part of a sharp picture when it repaints only a part of it. So the
        # strip under the pointer is always repainted whole, and nothing that moves reaches the others.
        self.canvas.itemconfigure(self.middle, image=self.scene)
        way = glide((at - 0.10) / 0.28) if at < 0.72 else 1 - glide((at - 0.72) / 0.24)
        x, y = on_the_way(way)
        # the arrow's tip is a little way into its picture
        self.canvas.coords(self.arrow, round((left + x - 11) * s), round((top + y - 10) * s))
        drawn = 0.10 < at < 0.55 and way > 0.02
        if drawn:
            points = [on_the_way(way * n / 24) for n in range(25)]
            self.canvas.coords(self.trail, *(v for px, py in points for v in ((left + px) * s, (top + py) * s)))
        self.canvas.itemconfigure(self.trail, state="normal" if drawn else "hidden")
        spread = (at - 0.40) / 0.16
        if 0 < spread < 1:
            r = 5 + 20 * glide(spread)
            cx, cy = left + HOP[2][0], top + HOP[2][1]
            self.canvas.coords(self.ring, *(v * s for v in (cx - r, cy - r, cx + r, cy + r)))
        self.canvas.itemconfigure(self.ring, state="normal" if 0 < spread < 1 else "hidden")

    # -- what happens ------------------------------------------------------------

    def start(self) -> None:
        self.failed, self.shown = False, 0.0
        self.progress = Progress(self.parts, self.system)
        self.phase = 0
        self.head("Setting up Skyhop", "Skyhop opens by itself as soon as it's ready.")
        top, bottom = CARD
        self.panel(LEFT, top, RIGHT, bottom, "card", "track", 16)
        self.share = self.text(LEFT + 20, top + 14, "0%", "share")
        self.left = self.text(RIGHT - 20, top + 36, "", "text", "muted", "ne")
        self.pill(LEFT + 20, top + 84, RIGHT - 20, "track", 8)
        self.bar = self.pill(LEFT + 20, top + 84, LEFT + 28, "accent", 8)
        self.what = self.text(LEFT + 20, top + 108, "Starting")
        self.detail = self.text(RIGHT - 20, top + 109, "", "small", "muted", "ne")
        self.button(RIGHT, "Cancel", self.leave)
        self.began = self.clock()
        self.worker = Worker(self.arguments)
        self.timer = self.tk.after(FRAME_MS, self.tick)

    def tick(self) -> None:
        self.timer = None
        while True:
            try:
                event = self.worker.events.get_nowait()
            except queue.Empty:
                break
            if "error" in event:
                self.fail(str(event["error"]))
                return
            if "done" in event:
                self.progress.finish()
                self.code = READY
            elif "step" in event:
                self.progress.report(event["step"], float(event["share"]), str(event["label"]))
        target = self.progress.position()
        self.shown += (target - self.shown) * 0.18  # glide rather than jump
        if self.code == READY and self.shown > 0.995:
            self.tk.destroy()
            return
        s, y = self.scale, CARD[0] + 84
        end = LEFT + 28 + (RIGHT - LEFT - 48) * self.shown
        self.canvas.coords(self.bar, (LEFT + 24) * s, y * s, (end - 4 + 0.01) * s, y * s)
        ready = self.code == READY
        self.canvas.itemconfigure(self.what, text=self.progress.label)
        self.canvas.itemconfigure(self.share, text=f"{int(self.shown * 100 + 0.5)}%")
        self.canvas.itemconfigure(self.left, text="" if ready else self.progress.left().capitalize())
        self.canvas.itemconfigure(self.detail, text="" if ready else self.progress.detail())
        if self.progress.phase != self.phase:
            self.phase = self.progress.phase
            self.canvas.itemconfigure(self.list, image=self.steps[self.phase])
        self.hop((self.clock() - self.began) % ROUND / ROUND)
        self.timer = self.tk.after(FRAME_MS, self.tick)

    def fail(self, why: str) -> None:
        self.failed, self.code = True, FAILED
        why = " ".join(why.split())
        self.head("Setup didn't finish", why if len(why) < 330 else why[:330].rstrip() + "…")
        after = self.button(RIGHT, "Try again", self.retry, main=True)
        self.button(after - 10, "Close", self.leave)

    def retry(self) -> None:
        self.code = STOPPED
        self.start()

    def leave(self) -> None:
        if self.timer is not None:
            self.tk.after_cancel(self.timer)
        self.worker.stop()
        self.tk.destroy()

    def run(self) -> int:
        for name in (signal.SIGINT, signal.SIGTERM):
            signal.signal(name, lambda *_: self.leave())
        self.tk.mainloop()
        return self.code


def main() -> int:
    from setup import arguments

    args = arguments()
    try:
        window = Window(sys.argv[1:], args.root, args.system)
    except Exception as e:  # no desktop, or no Tk on this system
        print(f"  (No setup window: {type(e).__name__}. Carrying on here.)", file=sys.stderr)
        return NO_WINDOW
    return window.run()


if __name__ == "__main__":
    raise SystemExit(main())
