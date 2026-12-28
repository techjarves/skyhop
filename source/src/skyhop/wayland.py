"""Seeing and controlling a Linux desktop that runs on Wayland.

Wayland lets no program look at the screen or press keys by itself. The desktop's portal does it for Skyhop, after the
user said yes in the desktop's own window: ScreenCast gives the picture, as a PipeWire stream that GStreamer reads, and
RemoteDesktop takes the pointer and the keys. GNOME and KDE have both. The desktop remembers the yes by a token, which
stays on this computer, and shows all the while that the screen is shared; stopping that there stops Skyhop.

Everywhere else in Skyhop a point is in the pixels of the X server, which its own windows live in (XWayland) and which
can be larger than the desktop's units.
"""

from __future__ import annotations

import atexit
import ctypes
import logging
import os
import re
import secrets
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue

from PIL import Image

log = logging.getLogger("skyhop.wayland")

Rect = tuple[int, int, int, int]

PORTAL, PORTAL_PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
REMOTE, CAST, SHORTCUTS, CLIPBOARD = (f"org.freedesktop.portal.{name}" for name in ("RemoteDesktop", "ScreenCast", "GlobalShortcuts", "Clipboard"))
REQUEST, SESSION = "org.freedesktop.portal.Request", "org.freedesktop.portal.Session"
PROPERTIES = "org.freedesktop.DBus.Properties"
KEYBOARD, POINTER = 1, 2
MONITOR = 1
HIDDEN_CURSOR = 1
UNTIL_REVOKED = 2
SCALES = (1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5, 3.0, 4.0)

ANSWER_SECONDS = 5.0
USER_SECONDS = 120.0  # to answer the desktop's question
FIRST_PICTURE_SECONDS = 8.0
PASTE_SECONDS = 1.0  # for the app to fetch what is pasted
TEXT = ("text/plain;charset=utf-8", "text/plain", "UTF8_STRING")


def running() -> bool:
    return sys.platform.startswith("linux") and (
        os.environ.get("XDG_SESSION_TYPE") == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY")))


class NotAllowed(RuntimeError):
    """Skyhop may not, or can't, see and control this desktop; says why in words for the user."""


NO_PORTAL = ("This desktop doesn't let apps control it on Wayland. GNOME and KDE Plasma do; on others, "
             "choose an X11 (Xorg) session when you log in.")
SAID_NO = "Skyhop needs your permission to see and control the screen. Start the task again, and choose Share when your desktop asks."
NO_ANSWER = "Your desktop asked whether Skyhop may see and control the screen, and got no answer. Start the task again."
HALF_YES = "Skyhop may see the screen but not control it. Start the task again, and also turn on “Allow Remote Interaction”."
NO_GSTREAMER = ("Skyhop needs GStreamer with its PipeWire plugin to see the screen on Wayland. "
                "On Debian or Ubuntu: sudo apt install gstreamer1.0-pipewire gstreamer1.0-plugins-base")


# -- the picture ---------------------------------------------------------------------


class _Gst:
    """The few functions of GStreamer that are needed, from the computer's own copy of it."""

    def __init__(self) -> None:
        p, i, u64 = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint64
        try:
            gst, app = ctypes.CDLL("libgstreamer-1.0.so.0"), ctypes.CDLL("libgstapp-1.0.so.0")
            glib = ctypes.CDLL("libglib-2.0.so.0")
        except OSError as e:
            raise NotAllowed(NO_GSTREAMER) from e
        for lib, name, result, *arguments in (
                (gst, "gst_init_check", i, p, p, p), (gst, "gst_parse_launch", p, ctypes.c_char_p, p),
                (gst, "gst_bin_get_by_name", p, p, ctypes.c_char_p), (gst, "gst_element_set_state", i, p, i),
                (gst, "gst_object_unref", None, p), (gst, "gst_mini_object_unref", None, p),
                (gst, "gst_sample_get_caps", p, p), (gst, "gst_sample_get_buffer", p, p),
                (gst, "gst_caps_get_structure", p, p, ctypes.c_uint),
                (gst, "gst_structure_get_int", i, p, ctypes.c_char_p, ctypes.POINTER(i)),
                (gst, "gst_buffer_get_size", ctypes.c_size_t, p),
                (gst, "gst_buffer_extract", ctypes.c_size_t, p, ctypes.c_size_t, p, ctypes.c_size_t),
                (app, "gst_app_sink_try_pull_sample", p, p, u64), (glib, "g_error_free", None, p)):
            function = getattr(lib, name)
            function.restype, function.argtypes = result, arguments
            setattr(self, name.removeprefix("gst_"), function)
        if not self.init_check(None, None, None):
            raise NotAllowed(NO_GSTREAMER)


class Stream:
    """The newest picture of the shared screen."""

    PLAYING, NULL = 4, 1

    def __init__(self, fd: int, node: int) -> None:
        self.gst = _Gst()
        # The desktop sends a picture only when something changed. Only the newest is kept, and only the ones asked for are copied.
        line = (f"pipewiresrc fd={fd} path={node} do-timestamp=true ! videoconvert ! video/x-raw,format=BGRx "
                "! appsink name=out sync=false max-buffers=1 drop=true")
        error = ctypes.c_void_p()
        self.pipeline = self.gst.parse_launch(line.encode(), ctypes.byref(error))
        if error:
            self.gst.g_error_free(error)
        self.sink = self.gst.bin_get_by_name(self.pipeline, b"out") if self.pipeline else None
        if not self.sink:
            if self.pipeline:
                self.gst.object_unref(self.pipeline)
                self.pipeline = None
            raise NotAllowed(NO_GSTREAMER)
        self.last: Image.Image | None = None
        self.gst.element_set_state(self.pipeline, self.PLAYING)

    def picture(self, first: float = FIRST_PICTURE_SECONDS) -> Image.Image:
        wait = 0.0 if self.last is not None else first
        sample = self.gst.app_sink_try_pull_sample(self.sink, int(wait * 1e9))
        if sample:
            try:
                self.last = self._image(sample)
            finally:
                self.gst.mini_object_unref(sample)
        if self.last is None:
            raise RuntimeError("the desktop sent no picture of the screen")
        return self.last

    def _image(self, sample) -> Image.Image:
        shape = self.gst.caps_get_structure(self.gst.sample_get_caps(sample), 0)
        width, height = ctypes.c_int(), ctypes.c_int()
        self.gst.structure_get_int(shape, b"width", ctypes.byref(width))
        self.gst.structure_get_int(shape, b"height", ctypes.byref(height))
        buffer = self.gst.sample_get_buffer(sample)
        size = self.gst.buffer_get_size(buffer)
        if size < width.value * height.value * 4 or not size:
            raise RuntimeError("the desktop sent a picture that can't be read")
        data = ctypes.create_string_buffer(size)
        self.gst.buffer_extract(buffer, 0, data, size)
        return Image.frombuffer("RGB", (width.value, height.value), data, "raw", "BGRX", 0, 1).copy()

    def close(self) -> None:
        if self.pipeline:
            self.gst.element_set_state(self.pipeline, self.NULL)
            self.gst.object_unref(self.sink)
            self.gst.object_unref(self.pipeline)
            self.pipeline = self.sink = None


# -- the portal ----------------------------------------------------------------------


class Portal:
    """One connection to the desktop's portal."""

    def __init__(self) -> None:
        from jeepney.io.threading import DBusRouter, open_dbus_connection

        self.link = open_dbus_connection("SESSION", enable_fds=True)
        self.router = DBusRouter(self.link)
        self.name = self.router.unique_name.lstrip(":").replace(".", "_")

    def call(self, interface: str, method: str, signature: str, body: tuple, path: str = PORTAL_PATH,
             seconds: float = ANSWER_SECONDS, to: str = PORTAL) -> tuple:
        from jeepney import DBusAddress, MessageType, new_method_call

        message = new_method_call(DBusAddress(path, to, interface), method, signature or None, body)
        reply = self.router.send_and_get_reply(message, timeout=seconds)
        if reply.header.message_type is MessageType.error:
            raise RuntimeError(f"{method}: {' '.join(str(part) for part in reply.body or ())}")
        return reply.body

    def version(self, interface: str) -> int:
        """0 when the desktop does not have it."""
        try:
            return int(self.call(PROPERTIES, "Get", "ss", (interface, "version"))[0][1])
        except (RuntimeError, OSError, TimeoutError):
            return 0

    def listen(self, interface: str, signal: str, path: str, queue: Queue):
        """Put these signals in `queue`, until the returned filter is closed."""
        from jeepney import MatchRule

        rule = MatchRule(type="signal", interface=interface, member=signal, path=path)
        caught = self.router.filter(rule, queue=queue)
        try:
            self.call("org.freedesktop.DBus", "AddMatch", "s", (rule.serialise(),), "/org/freedesktop/DBus", to="org.freedesktop.DBus")
        except BaseException:
            caught.close()
            raise
        return caught

    def request(self, interface: str, method: str, signature: str, body: tuple, options: dict, seconds: float = ANSWER_SECONDS) -> tuple[int, dict]:
        """A question the desktop answers later, with a signal: 0 and the results, or 1 when the user said no."""
        token = f"skyhop{secrets.token_hex(8)}"
        answers: Queue = Queue()
        caught = self.listen(REQUEST, "Response", f"{PORTAL_PATH}/request/{self.name}/{token}", answers)
        try:
            self.call(interface, method, signature, (*body, {**options, "handle_token": ("s", token)}))
            code, results = answers.get(timeout=seconds).body
            return code, {key: value[1] for key, value in results.items()}
        except Empty:
            try:
                self.call(REQUEST, "Close", "", (), f"{PORTAL_PATH}/request/{self.name}/{token}")
            except Exception:
                log.debug("could not take the question back", exc_info=True)
            raise TimeoutError(method) from None
        finally:
            caught.close()

    def session(self, interface: str) -> str:
        code, results = self.request(interface, "CreateSession", "a{sv}", (), {"session_handle_token": ("s", f"skyhop{secrets.token_hex(8)}")})
        if code or not results.get("session_handle"):
            raise NotAllowed(NO_PORTAL)
        return results["session_handle"]

    def close(self) -> None:
        self.router.close()
        self.link.close()


def _token_file() -> Path:
    """On this computer, not on the drive: the yes was given to Skyhop here."""
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "skyhop" / "screen-permission"


def _shortcut_file() -> Path:
    return _token_file().with_name("shortcut")


def shortcut_allowed(hotkey: str) -> bool:
    try:
        return _shortcut_file().read_text(encoding="utf-8") == hotkey
    except OSError:
        return False


def _keep_shortcut(hotkey: str) -> None:
    try:
        _shortcut_file().parent.mkdir(parents=True, exist_ok=True)
        _shortcut_file().write_text(hotkey, encoding="utf-8")
    except OSError:
        log.warning("could not note the answer about the shortcut", exc_info=True)


def _saved_token() -> str:
    try:
        return _token_file().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _save_token(token: str) -> None:
    file = _token_file()
    try:
        file.unlink(missing_ok=True)  # each token works once
        if token:
            file.parent.mkdir(parents=True, exist_ok=True)
            with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
                out.write(token)
    except OSError:
        log.warning("the desktop will ask again next time", exc_info=True)


@dataclass(frozen=True)
class Area:
    """The shared screen: `rect` in the pixels of the X server, `size` in what the desktop counts the pointer in."""

    rect: Rect
    size: tuple[int, int]
    limit: tuple[int, int] | None = None  # the desktop's units, where those are others: no point beyond them is taken

    def units(self, x: float, y: float) -> tuple[float, float]:
        left, top, right, bottom = self.rect
        w, h = self.size
        return (min(max((x - left) * w / (right - left), 0.0), w - 1.0), min(max((y - top) * h / (bottom - top), 0.0), h - 1.0))

    def way(self, x: int, y: int) -> tuple[tuple[float, float], tuple[float, float]]:
        """The point to go to, and how far on from there. On a scaled screen GNOME's portal refuses points that its
        desktop would take: it compares pixels with units. A step from where the pointer is has no such limit."""
        px, py = self.units(x, y)
        if self.limit is None:
            return (px, py), (0.0, 0.0)
        (w, h), (most_x, most_y) = self.size, self.limit
        near = min(px, most_x - 1.0), min(py, most_y - 1.0)
        return near, ((px - near[0]) * most_x / w, (py - near[1]) * most_y / h)

    def step(self, a: tuple[int, int], b: tuple[int, int]) -> tuple[float, float]:
        """From a to b, in the desktop's units."""
        left, top, right, bottom = self.rect
        w, h = self.limit or self.size
        return (b[0] - a[0]) * w / (right - left), (b[1] - a[1]) * h / (bottom - top)


def pointer_size(portal: Portal, size: tuple[int, int], pixels: tuple[int, int]) -> tuple[int, int]:
    """GNOME counts the pointer in the pixels of the picture, others in the desktop's units, as the portal's
    description says. The two differ on a scaled screen."""
    bus = "org.freedesktop.DBus"
    gnome = portal.call(bus, "NameHasOwner", "s", ("org.gnome.Mutter.ScreenCast",), "/org/freedesktop/DBus", to=bus)[0]
    return pixels if gnome else size


def match_screen(position: tuple[int, int] | None, size: tuple[int, int], monitors: list[Rect]) -> Area:
    """Which of the X server's screens is the shared one. X may count in larger numbers than the desktop."""
    if len(monitors) == 1:
        return Area(monitors[0], size)
    x, y = position or (0, 0)
    for scale in SCALES:
        for left, top, right, bottom in monitors:
            if (abs(left - x * scale) <= 2 and abs(top - y * scale) <= 2
                    and abs(right - left - size[0] * scale) <= 2 and abs(bottom - top - size[1] * scale) <= 2):
                return Area((left, top, right, bottom), size)
    raise NotAllowed("Skyhop could not tell which of your screens is shared. Share a whole screen, not a window.")


def _x_screens() -> list[Rect]:
    from skyhop.screen import _mss

    with _mss() as sct:
        found = sct.monitors[1:] or sct.monitors
    return [(m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"]) for m in found]


class Desktop:
    """The user's permission while it lasts, with the picture and the input that come with it."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.portal: Portal | None = None
        self.handle = ""
        self.stream: Stream | None = None
        self.node = 0
        self.area: Area | None = None
        self.held = False
        self.at: tuple[int, int] | None = None  # where the pointer was put last
        self.ended: Queue = Queue()
        self.can_paste = False
        self.copied = b""  # what Skyhop put on the clipboard
        self.fetched = threading.Event()
        self.on_end: Callable[[], None] = lambda: None  # the user stopped sharing the screen
        atexit.register(self.close)

    def is_open(self) -> bool:
        return self.area is not None

    def open(self, parent: str = "") -> None:
        """Ask for the permission, unless there is one. The desktop shows its question only when it does not remember."""
        with self.lock:
            if self.area is not None:
                return
            try:
                self._start(parent)
            except BaseException:
                self.close()
                raise

    def _start(self, parent: str = "") -> None:
        self.portal = portal = Portal()
        version = portal.version(REMOTE)
        if not version or not portal.version(CAST):
            raise NotAllowed(NO_PORTAL)
        _Gst()  # before the user is asked for something that can't work
        self.handle = handle = portal.session(REMOTE)
        devices: dict = {"types": ("u", KEYBOARD | POINTER)}
        if version >= 2:
            devices["persist_mode"] = ("u", UNTIL_REVOKED)
            if token := _saved_token():
                devices["restore_token"] = ("s", token)
        self._ok(portal.request(REMOTE, "SelectDevices", "oa{sv}", (handle,), devices))
        self._ok(portal.request(CAST, "SelectSources", "oa{sv}", (handle,), {
            "types": ("u", MONITOR), "multiple": ("b", False), "cursor_mode": ("u", HIDDEN_CURSOR)}))
        if portal.version(CLIPBOARD):  # for letters the keyboard doesn't have
            portal.call(CLIPBOARD, "RequestClipboard", "oa{sv}", (handle, {}))
        try:
            answer = portal.request(REMOTE, "Start", "osa{sv}", (handle, parent), {}, USER_SECONDS)
        except TimeoutError:
            raise NotAllowed(NO_ANSWER) from None
        results = self._ok(answer)
        _save_token(results.get("restore_token", ""))
        streams = results.get("streams") or []
        if not streams:
            raise NotAllowed(SAID_NO)
        if results.get("devices", 0) & (KEYBOARD | POINTER) != KEYBOARD | POINTER:
            _save_token("")  # ask again, or it stays half a yes
            raise NotAllowed(HALF_YES)
        self.node, facts = streams[0]
        facts = {key: value[1] for key, value in facts.items()}
        fd = portal.call(CAST, "OpenPipeWireRemote", "oa{sv}", (handle, {}))[0].to_raw_fd()
        self.stream = Stream(fd, self.node)
        picture = self.stream.picture()
        size = tuple(facts.get("size") or picture.size)
        area = match_screen(facts.get("position"), size, _x_screens())
        counted = pointer_size(portal, size, picture.size)
        area = Area(area.rect, counted, size if counted != size else None)
        self.can_paste = bool(results.get("clipboard_enabled"))
        if self.can_paste:
            wanted: Queue = Queue()
            portal.listen(CLIPBOARD, "SelectionTransfer", PORTAL_PATH, wanted)
            threading.Thread(target=self._serve, args=(portal, handle, wanted), daemon=True).start()
            self.wanted = wanted
        ended: Queue = Queue()
        portal.listen(SESSION, "Closed", handle, ended)
        self.ended = ended
        self.area = area
        threading.Thread(target=self._watch, args=(ended,), daemon=True).start()

    @staticmethod
    def _ok(answer: tuple[int, dict]) -> dict:
        if answer[0]:
            raise NotAllowed(SAID_NO)
        return answer[1]

    def _watch(self, ended: Queue) -> None:
        """Sharing was stopped from the desktop: that is a No to everything Skyhop is doing."""
        if ended.get() is None:  # Skyhop closed it itself
            return
        log.info("the desktop stopped sharing the screen")
        _save_token("")
        with self.lock:
            if self.ended is ended:
                self.close()
        self.on_end()

    def close(self) -> None:
        with self.lock:
            self.area = None
            self.ended.put(None)
            if self.can_paste:
                self.can_paste = False
                self.wanted.put(None)
            if self.stream is not None:
                self.stream.close()
                self.stream = None
            portal, self.portal, handle, self.handle = self.portal, None, self.handle, ""
            if portal is not None:
                try:
                    if handle:
                        portal.call(SESSION, "Close", "", (), handle, 1.0)
                except Exception:  # it is gone already
                    log.debug("could not close the session", exc_info=True)
                try:
                    portal.close()
                except Exception:
                    log.debug("could not close the connection", exc_info=True)

    def _serve(self, portal: Portal, handle: str, wanted: Queue) -> None:
        """Hand what Skyhop copied to the apps that ask for it."""
        while (signal := wanted.get()) is not None:
            session, _, serial = signal.body
            if session != handle:
                continue
            done = False
            try:
                fd = portal.call(CLIPBOARD, "SelectionWrite", "ou", (handle, serial))[0].to_raw_fd()
                with os.fdopen(fd, "wb") as out:
                    out.write(self.copied)
                done = True
            except Exception:
                log.warning("could not hand over what was copied", exc_info=True)
            try:
                portal.call(CLIPBOARD, "SelectionWriteDone", "oub", (handle, serial, done))
            except Exception:
                log.debug("the session ended meanwhile", exc_info=True)
            if done:
                self.fetched.set()

    def _copy(self, data: bytes) -> None:
        self.copied = data
        self.portal.call(CLIPBOARD, "SetSelection", "oa{sv}", (self.handle, {"mime_types": ("as", list(TEXT))}))

    def _copied(self) -> bytes | None:
        """The text on the clipboard; None when it holds something else."""
        for kind in TEXT[:2]:
            try:
                fd = self.portal.call(CLIPBOARD, "SelectionRead", "os", (self.handle, kind), seconds=1.0)[0].to_raw_fd()
            except (RuntimeError, TimeoutError):
                continue
            os.set_blocking(fd, False)
            data, until = b"", time.monotonic() + 1.0
            try:
                while time.monotonic() < until:
                    try:
                        part = os.read(fd, 65536)
                    except BlockingIOError:
                        time.sleep(0.01)
                        continue
                    if not part:
                        return data
                    data += part
            finally:
                os.close(fd)
        return None

    def paste(self, text: str, press: Callable[[], None]) -> bool:
        """Type `text` through the clipboard, and put back the text that was on it. False when Skyhop may not use it."""
        with self.lock:
            self.open()
            if not self.can_paste:
                return False
            old = self._copied()
            self.fetched.clear()
            self._copy(text.encode())
            press()
        self.fetched.wait(PASTE_SECONDS)
        time.sleep(0.15)  # an app may ask twice
        if old is not None:
            with self.lock:
                if self.portal is not None:
                    self._copy(old)
        return True

    def picture(self) -> tuple[Image.Image, Rect]:
        with self.lock:
            self.open()
            return self.stream.picture(), self.area.rect

    def _tell(self, method: str, signature: str, *body) -> None:
        with self.lock:
            self.open()
            self.portal.call(REMOTE, method, "oa{sv}" + signature, (self.handle, {}, *body))

    def move(self, x: int, y: int) -> None:
        with self.lock:
            self.open()
            near, on = self.area.way(x, y)
            if self.held and on != (0.0, 0.0) and self.at is not None:  # a drag must not go by way of that point
                self._tell("NotifyPointerMotion", "dd", *self.area.step(self.at, (x, y)))
            else:
                self._tell("NotifyPointerMotionAbsolute", "udd", self.node, *near)
                if on != (0.0, 0.0):
                    self._tell("NotifyPointerMotion", "dd", *on)
            self.at = (x, y)

    def button(self, code: int, down: bool) -> None:
        self.held = down
        self._tell("NotifyPointerButton", "iu", code, int(down))

    def wheel(self, steps: int) -> None:
        """Up is more than 0, as in pyautogui; the portal counts the other way."""
        self._tell("NotifyPointerAxisDiscrete", "ui", 0, -steps)

    def key(self, keysym: int, down: bool) -> None:
        """A key by X's name for it, or by its place on the keyboard: less than 0, the kernel's number."""
        if keysym < 0:
            self._tell("NotifyKeyboardKeycode", "iu", -keysym, int(down))
        else:
            self._tell("NotifyKeyboardKeysym", "iu", keysym, int(down))


_desktop: Desktop | None = None


def desktop() -> Desktop:
    global _desktop
    if _desktop is None:
        _desktop = Desktop()
    return _desktop


def allowed() -> bool:
    """Whether the user said yes, so that no task has to wait for them."""
    return desktop().is_open() or bool(_saved_token())


def ask(parent: str = "") -> str:
    """Have the desktop ask now, in front of the window `parent`. Returns what is in the way, or "" after a yes."""
    if desktop().is_open():
        return ""
    try:
        desktop().open(parent)
    except NotAllowed as e:
        return str(e).replace("Start the task again", "Press Allow again")
    if _saved_token():  # it is remembered, so the screen need not stay shared until the first task
        desktop().close()
    return ""


# -- pointer and keys ----------------------------------------------------------------

BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}  # the kernel's numbers
AFTER_EVENT = 0.012
PAUSE = 0.03


class Pointer:
    """pyautogui's pointer functions, as far as Skyhop uses them."""

    def __init__(self, to: Desktop) -> None:
        self.to = to

    def position(self) -> tuple[int, int]:
        """Where Skyhop put the pointer last: Wayland does not say where it is."""
        if self.to.at is not None:
            return self.to.at
        if self.to.area is None:
            raise RuntimeError("Wayland does not say where the pointer is")
        left, top, right, bottom = self.to.area.rect
        return (left + right) // 2, (top + bottom) // 2

    def moveTo(self, x: int, y: int, _pause: bool = True) -> None:
        self.to.move(x, y)
        if _pause:
            time.sleep(PAUSE)

    def click(self, x: int, y: int, clicks: int = 1, interval: float = 0.0, button: str = "left") -> None:
        self.moveTo(x, y)
        for _ in range(clicks):
            self.to.button(BUTTONS[button], True)
            try:
                time.sleep(AFTER_EVENT)
            finally:
                self.to.button(BUTTONS[button], False)
            time.sleep(interval)

    def dragTo(self, x: int, y: int, duration: float = 0.3, button: str = "left") -> None:
        x0, y0 = self.position()
        self.to.button(BUTTONS[button], True)
        try:
            start = time.monotonic()
            while (part := (time.monotonic() - start) / max(duration, 0.01)) < 1:
                self.to.move(round(x0 + (x - x0) * part), round(y0 + (y - y0) * part))
                time.sleep(AFTER_EVENT)
            self.moveTo(x, y)
        finally:
            self.to.button(BUTTONS[button], False)

    def scroll(self, amount: int) -> None:
        for _ in range(abs(amount)):
            self.to.wheel(1 if amount > 0 else -1)
            time.sleep(AFTER_EVENT)


# X's names for the keys that are not a character, by pyautogui's names
NAMED = {
    "enter": 0xFF0D, "tab": 0xFF09, "esc": 0xFF1B, "backspace": 0xFF08, "delete": 0xFFFF, "insert": 0xFF63, "space": 0x20,
    "home": 0xFF50, "end": 0xFF57, "pageup": 0xFF55, "pagedown": 0xFF56, "pgup": 0xFF55, "pgdn": 0xFF56,
    "left": 0xFF51, "up": 0xFF52, "right": 0xFF53, "down": 0xFF54,
    "ctrl": 0xFFE3, "ctrlleft": 0xFFE3, "ctrlright": 0xFFE4, "shift": 0xFFE1, "shiftleft": 0xFFE1, "shiftright": 0xFFE2,
    "alt": 0xFFE9, "altleft": 0xFFE9, "altright": 0xFFEA, "win": 0xFFEB, "winleft": 0xFFEB, "winright": 0xFFEC, "command": 0xFFEB,
    "capslock": 0xFFE5, "numlock": 0xFF7F, "scrolllock": 0xFF14, "printscreen": 0xFF61, "prtsc": 0xFF61, "pause": 0xFF13, "menu": 0xFF67, "apps": 0xFF67,
    "volumeup": 0x1008FF13, "volumedown": 0x1008FF11, "volumemute": 0x1008FF12,
    "playpause": 0x1008FF14, "stop": 0x1008FF15, "prevtrack": 0x1008FF16, "nexttrack": 0x1008FF17,
    **{f"f{n}": 0xFFBD + n for n in range(1, 25)},
}


def keysym(letter: str) -> int:
    from skyhop.keys_x11 import _name

    return _name(letter)


class Keys:
    """What keys_x11 does on X11. The desktop finds the key for each character in the layout in use."""

    def __init__(self, to: Desktop) -> None:
        self.to = to

    def _send(self, codes: list[int]) -> None:
        down = []
        try:
            for code in codes:
                self.to.key(code, True)
                down.append(code)
                time.sleep(AFTER_EVENT / 4)
        finally:  # nothing may stay held, whatever happens
            for code in reversed(down):
                self.to.key(code, False)

    @staticmethod
    def _missing(letters: set[str]) -> set[str]:
        """What the keyboard has no key for: the desktop leaves it out without a word. With two layouts, what only one
        of them has counts as missing too, since the one in use can't be told from here."""
        from skyhop import keys_x11

        display, _, _ = keys_x11._ready()
        return {letter for letter in letters if not all(keys_x11._keys(display, layout, False, letter) for layout in (0, 1))}

    def type_text(self, text: str) -> bool:
        text = text.replace("\r\n", "\n")
        if missing := self._missing(set(text)):
            if not self.to.paste(text, lambda: self.press(["ctrl", "v"])):
                raise ValueError(f"this keyboard has no {' '.join(sorted(missing))}, and Skyhop may not use the clipboard")
            return True
        for letter in text:
            self._send([keysym(letter)])
            time.sleep(AFTER_EVENT / 4)
        return True

    def press(self, keys: list[str]) -> bool:
        from skyhop.keys_x11 import AMERICAN

        missing = self._missing({key for key in keys if len(key) == 1})
        codes = [NAMED.get(key, 0) if len(key) > 1 else keysym(key) if key not in missing
                 else 8 - AMERICAN[key] if key in AMERICAN else 0 for key in keys]  # X counts keys from 8
        if not all(codes):
            return False
        self._send(codes)
        return True


# -- the windows ---------------------------------------------------------------------


class PasswordsOpen(RuntimeError):
    """On Wayland nobody says where a window is, so a password manager can't be painted over."""

    def __init__(self) -> None:
        super().__init__("A password manager is open, and on Wayland Skyhop can't hide only its window from the AI. "
                         "Close it and try again, or turn off hiding password managers under Privacy.")


@dataclass(frozen=True)
class App:
    """A program on the accessibility bus."""

    pid: int
    name: str  # what it calls itself, and its program, in lower case
    showing: bool
    active: bool  # its window has the keyboard, it says
    chromium: bool = False


def _comm(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _identity(pid: int) -> str:
    """Its program, and the name its sandbox or launcher gave it, such as com.bitwarden.desktop."""
    names = [_comm(pid)]
    try:
        names.append(os.path.basename(os.readlink(f"/proc/{pid}/exe")))
    except OSError:
        pass
    try:
        group = Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8", errors="replace").strip().rsplit("/", 1)[-1]
        if group.startswith("app-") and not group.startswith("app-org.gnome.Terminal"):
            names.append(re.sub(r"\\x2d", "-", group).removeprefix("app-"))
    except OSError:
        pass
    return " ".join(names)


class Apps:
    """The programs with a window, from the accessibility bus: the one list that has the Wayland ones too."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.bus = None

    def _connect(self):
        from skyhop.elements_linux import A11Y, Bus

        address = os.environ.get("AT_SPI_BUS_ADDRESS", "")
        if not address:
            session = Bus("SESSION")
            try:
                address = session.ask([(A11Y, "org.a11y.Bus", "GetAddress", "", ())], ANSWER_SECONDS)[0][0]
            finally:
                session.close()
        return Bus(address)

    def _ask(self, calls: list) -> list:
        if self.bus is None:
            self.bus = self._connect()
        try:
            return self.bus.ask(calls, 1.0)
        except (OSError, EOFError):  # the bus was restarted
            self.bus = self._connect()
            return self.bus.ask(calls, 1.0)

    def listed(self) -> list[App]:
        from skyhop import elements_linux as e

        own = e.Reader._own()
        with self.lock:
            answer = self._ask([(e.REGISTRY, e.ACCESSIBLE, "GetChildren", "", ())])[0]
            if not isinstance(answer, tuple):
                raise RuntimeError("the accessibility bus does not answer")
            refs = [tuple(ref) for ref in answer[0]]
            pids = self._ask([((e.DBUS, "/org/freedesktop/DBus"), e.DBUS, "GetConnectionUnixProcessID", "s", (ref[0],)) for ref in refs])
            apps = [(ref, pid[0]) for ref, pid in zip(refs, pids) if isinstance(pid, tuple) and pid[0] not in own]
            names = self._ask([e.Reader._name(ref) for ref, _ in apps])
            toolkits = self._ask([(ref, e.PROPERTIES, "Get", "ss", (e.APP, "ToolkitName")) for ref, _ in apps])
            children = self._ask([(ref, e.ACCESSIBLE, "GetChildren", "", ()) for ref, _ in apps])
            tops = [(n, tuple(ref)) for n, answer in enumerate(children) if isinstance(answer, tuple) for ref in answer[0] if ref[1] != e.NOTHING]
            states = self._ask([(ref, e.ACCESSIBLE, "GetState", "", ()) for _, ref in tops])
        showing, active = set(), set()
        for (n, _), state in zip(tops, states):
            if isinstance(state, tuple):
                showing |= {n} if e._has(state[0], e.SHOWING) else set()
                active |= {n} if e._has(state[0], e.ACTIVE) else set()
        found = []
        for n, ((_, pid), name, toolkit, windows) in enumerate(zip(apps, names, toolkits, children)):
            said = str(name[0][1]) if isinstance(name, tuple) else ""
            # One that does not answer may well show a window.
            found.append(App(pid, f"{said} {_identity(pid)}".lower(), n in showing or not isinstance(windows, tuple), n in active,
                             isinstance(toolkit, tuple) and "chrom" in str(toolkit[0][1]).lower()))
        return found


_apps = Apps()


def apps() -> list[App]:
    return _apps.listed()


def front_app() -> str:
    """The app whose window has the keyboard, "" when that is not known. Chrome and Electron apps go on saying that
    they have it when another app does, so of those it is never known."""
    active = [app for app in apps() if app.active and not app.chromium and "gnome-shell" not in app.name]
    return active[0].name if len(active) == 1 else ""


def _x_owners() -> set[int]:
    from skyhop.elements_linux import Screen

    screen = Screen()
    try:
        return screen.owners()
    finally:
        screen.display.close()


def passwords_showing(pattern: re.Pattern) -> bool:
    """Whether a password manager may be on the screen. When that can't be told of one that runs, it may."""
    running = {}
    for entry in os.listdir("/proc"):
        if entry.isdigit() and pattern.search(name := _comm(int(entry)).lower()):
            running[int(entry)] = name
    try:
        listed = apps()
    except Exception:
        log.warning("could not list the apps", exc_info=True)
        return bool(running)
    if any(app.showing and pattern.search(app.name) for app in listed):
        return True
    # A program has helpers of the same name; one of them speaking for it is enough.
    known = {_comm(app.pid).lower() for app in listed}
    unheard = {pid: name for pid, name in running.items() if name not in known}
    if not unheard:
        return False
    owners = _x_owners()  # these windows can be placed, and are painted over
    in_x = {name for pid, name in unheard.items() if pid in owners}
    return bool(set(unheard.values()) - in_x)


# -- the user ------------------------------------------------------------------------


class Watcher:
    """The shortcut, and whether the user moves the mouse or types: only the desktop knows either on Wayland."""

    LOOK_EVERY = 0.1
    AFTER_OWN = 0.15  # seconds; the desktop counts Skyhop's own input as the user's

    def __init__(self, hotkey: str, executor, on_hotkey: Callable[[], None], on_user: Callable[[], None], armed: Callable[[], bool]) -> None:
        self.hotkey, self.executor, self.on_hotkey, self.on_user, self.armed = hotkey, executor, on_hotkey, on_user, armed
        self.done = threading.Event()
        self.pressed: Queue = Queue()

    def start(self) -> None:
        threading.Thread(target=self._idle, daemon=True).start()
        if shortcut_allowed(self.hotkey):
            threading.Thread(target=self.allow, daemon=True).start()

    def stop(self) -> None:
        self.done.set()
        self.pressed.put(None)

    def _idle(self) -> None:
        """GNOME says how long ago the last input was. Other desktops have no such question for apps."""
        portal = None
        own_until = 0.0
        while not self.done.wait(self.LOOK_EVERY):
            if not self.armed():
                continue
            try:
                portal = portal or Portal()
                quiet = portal.call("org.gnome.Mutter.IdleMonitor", "GetIdletime", "", (), "/org/gnome/Mutter/IdleMonitor/Core",
                                    1.0, "org.gnome.Mutter.IdleMonitor")[0] / 1000
            except Exception:
                log.info("this desktop does not say when the user is active")
                return
            now = time.monotonic()
            if self.executor.agent_is_busy():
                own_until = now
            own_until = max(own_until, min(self.executor.busy_until, now))
            if quiet < 1.0 and now - quiet > own_until + self.AFTER_OWN:
                self.on_user()

    def allow(self) -> bool:
        """Have the desktop send the shortcut. It asks the user about each new one, in a window that stays open also when
        Skyhop is gone, so this is called at a start only when they said yes before, and otherwise when they press Allow."""
        portal = None
        try:
            portal = Portal()
            if not portal.version(SHORTCUTS):
                raise RuntimeError("this desktop has no global shortcuts for apps")
            handle = portal.session(SHORTCUTS)
            portal.listen(SHORTCUTS, "Activated", PORTAL_PATH, self.pressed)
            code, _ = portal.request(SHORTCUTS, "BindShortcuts", "oa(sa{sv})sa{sv}", (handle, [("summon", {
                "description": ("s", "Talk to Skyhop, or stop it"), "preferred_trigger": ("s", trigger(self.hotkey))})], ""), {}, USER_SECONDS)
            if code:
                raise RuntimeError("the shortcut was not allowed")
        except Exception as e:
            log.warning("no shortcut on this desktop: %s", e)
            _keep_shortcut("")
            if portal is not None:
                portal.close()
            return False
        _keep_shortcut(self.hotkey)
        threading.Thread(target=self._listen, args=(portal, handle), daemon=True).start()
        return True

    def _listen(self, portal: Portal, handle: str) -> None:
        while (signal := self.pressed.get()) is not None and not self.done.is_set():
            if signal.body[0] == handle:
                self.on_hotkey()
        portal.close()


def trigger(hotkey: str) -> str:
    """A shortcut in pynput's form, such as <ctrl>+<alt>+<space>, in the portal's: CTRL+ALT+space."""
    names = {"<ctrl>": "CTRL", "<alt>": "ALT", "<shift>": "SHIFT", "<cmd>": "LOGO", "<enter>": "Return", "<esc>": "Escape",
             "<page_up>": "Prior", "<page_down>": "Next"}
    return "+".join(names.get(part, part.strip("<>") if not re.fullmatch(r"<f\d+>", part) else part.strip("<>").upper())
                    for part in hotkey.split("+"))
