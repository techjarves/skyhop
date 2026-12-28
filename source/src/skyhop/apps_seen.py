"""Which app is in front, what has the keyboard, and which windows the AI must not see.

The safety rules need this: Enter in a search field is harmless, and in a chat it sends. Every question here may
fail, as when an app does not answer; then the answer is "not known", and the rules go by the action alone.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from dataclasses import dataclass
from functools import lru_cache

log = logging.getLogger("skyhop.apps_seen")

Rect = tuple[int, int, int, int]  # left, top, right, bottom

# Apps are known by their bundle on macOS, their program on Windows and their window class on Linux, in lower case.
SECRETS = re.compile(r"1password|onepassword|bitwarden|keepass|dashlane|lastpass|proton\W?pass|enpass|nordpass|roboform|strongbox"
                     r"|keeper(?:mac|password)|com\.apple\.(?:passwords|keychainaccess)|seahorse|gnome\.(?:world\.)?secrets")
PROMPTS = re.compile(r"securityagent|usernotificationcenter|coreservicesuiagent|universalaccessauthwarn|authorizationhost"
                     r"|^consent\.exe|credentialuibroker|polkit|gcr-prompter|xdg-desktop-portal")
TERMINALS = re.compile(r"terminal|iterm|konsole|xterm|alacritty|kitty|wezterm|ghostty|\bwarp\b|tilix|^cmd\.exe|powershell|pwsh|conhost|putty")
CHATS = re.compile(r"slack|whatsapp|telegram|discord|mobilesms|\bteams|signal|skype|wechat|messenger|viber|mattermost|beeper"
                   r"|naver\.line|^line\.exe|element-desktop|im\.riot")
MAIL = re.compile(r"com\.apple\.mail|outlook|^olk\.exe|thunderbird|spark|evolution|geary")
EDITORS = re.compile(r"textedit|notepad|com\.apple\.(?:notes|iwork|dt\.xcode)|winword|microsoft\.(?:word|excel|powerpoint|onenote)|^excel|powerpnt"
                     r"|onenote|vscode|^code|codium|cursor|sublime|jetbrains|pycharm|webstorm|studio|gedit|kate|mousepad|text-?editor|libreoffice"
                     r"|soffice|obsidian|\bzed\b|bbedit|emacs|vim|evernote")
FILES = re.compile(r"com\.apple\.finder|^explorer\.exe|nautilus|dolphin|thunar|nemo|pcmanfm")


UNKNOWN = "unknown"  # it was asked, and could not be told: the rules are careful then


@dataclass(frozen=True)
class Place:
    """Where the next key goes."""

    app: str = ""  # "" when nobody asked
    role: str = ""  # "field" for one line, "area" for more; another role, or "" when it is not known
    name: str = ""
    secret: bool = False  # a password field


@dataclass(frozen=True)
class Seen:
    """A window on the screen."""

    app: str
    rect: Rect
    solid: bool = True  # it hides what is behind it


# -- the windows, front to back ------------------------------------------------------


def windows() -> list[Seen]:
    try:
        if sys.platform == "darwin":
            return _windows_mac()
        return _windows_windows() if sys.platform == "win32" else _windows_linux()
    except Exception:
        log.warning("could not list the windows", exc_info=True)
        return []


@lru_cache(maxsize=512)
def _bundle(pid: int, name: str) -> str:
    """`name` is part of the key, since a process id is used again."""
    from AppKit import NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    return str((app.bundleIdentifier() if app is not None else "") or name).lower()


def _windows_mac() -> list[Seen]:
    import Quartz as q

    own = {os.getpid(), os.getppid(), int(os.environ.get("SKYHOP_SHELL_PID") or 0)}
    found = []
    for w in q.CGWindowListCopyWindowInfo(q.kCGWindowListOptionOnScreenOnly | q.kCGWindowListExcludeDesktopElements, q.kCGNullWindowID) or []:
        pid, at = int(w.get("kCGWindowOwnerPID", 0)), w.get("kCGWindowBounds") or {}
        if pid in own or not at or w.get("kCGWindowAlpha", 1) <= 0:
            continue
        left, top = round(at["X"]), round(at["Y"])
        found.append(Seen(_bundle(pid, str(w.get("kCGWindowOwnerName") or "")), (left, top, left + round(at["Width"]), top + round(at["Height"])),
                          w.get("kCGWindowLayer") == 0 and w.get("kCGWindowAlpha", 1) >= 1))
    return found


def _program(pid: int) -> str:
    """The file name of a running Windows program."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    process = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return ""
    try:
        path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        done = kernel.QueryFullProcessImageNameW(wintypes.HANDLE(process), 0, path, ctypes.byref(size))
        return path.value.rsplit("\\", 1)[-1].lower() if done else ""
    finally:
        kernel.CloseHandle(wintypes.HANDLE(process))


def _windows_windows() -> list[Seen]:
    import ctypes
    from ctypes import wintypes

    user, dwm = ctypes.WinDLL("user32"), ctypes.WinDLL("dwmapi")
    own, found = {os.getpid(), os.getppid(), int(os.environ.get("SKYHOP_SHELL_PID") or 0)}, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def see(hwnd, _):
        if not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd):
            return True
        hidden, rect, pid = ctypes.c_int(0), wintypes.RECT(), wintypes.DWORD()
        dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(hidden), 4)  # DWMWA_CLOAKED: on another desktop, or a suspended app
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if hidden.value or pid.value in own:
            return True
        if dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)):  # DWMWA_EXTENDED_FRAME_BOUNDS
            user.GetWindowRect(hwnd, ctypes.byref(rect))
        see_through = user.GetWindowLongW(hwnd, -20) & (0x80000 | 0x20)  # WS_EX_LAYERED, WS_EX_TRANSPARENT
        found.append(Seen(_program(pid.value), (rect.left, rect.top, rect.right, rect.bottom), not see_through))
        return True

    user.EnumWindows(see, 0)
    return found


def _windows_linux() -> list[Seen]:
    from Xlib import X, display

    d = display.Display()
    try:
        root = d.screen().root
        stack = root.get_full_property(d.intern_atom("_NET_CLIENT_LIST_STACKING"), X.AnyPropertyType)
        found = []
        for xid in reversed(stack.value if stack else []):
            try:
                window = d.create_resource_object("window", int(xid))
                if window.get_attributes().map_state != X.IsViewable:
                    continue
                size, at = window.get_geometry(), window.translate_coords(root, 0, 0)
                left, top = -at.x, -at.y
                see_through = window.get_full_property(d.intern_atom("_NET_WM_WINDOW_OPACITY"), X.AnyPropertyType) is not None
                found.append(Seen(" ".join(window.get_wm_class() or ()).lower(), (left, top, left + size.width, top + size.height), not see_through))
            except Exception:  # it closed meanwhile
                continue
        return found
    finally:
        d.close()


def secret_areas(seen: list[Seen]) -> list[tuple[Rect, bool]]:
    """What to paint over a picture of the screen, in this order: (area, hide it or not). Empty when no password
    manager is open. A window in front of one shows again, unless it can be seen through."""
    if not any(SECRETS.search(w.app) for w in seen):
        return []
    back_to_front = [(w.rect, bool(SECRETS.search(w.app)), w.solid) for w in reversed(seen)]
    return [(rect, hide) for rect, hide, solid in back_to_front if hide or solid]


def prompt_at(x: int, y: int) -> bool:
    """Whether the system asks for a permission or a password at that point."""
    from skyhop import wayland

    if wayland.running():  # nobody says where a window is there: one that asks counts wherever it is
        try:
            return any(app.showing and PROMPTS.search(app.name) for app in wayland.apps())
        except Exception:
            log.warning("could not tell whether the system asks something", exc_info=True)
            return True
    for w in windows():
        if w.rect[0] <= x < w.rect[2] and w.rect[1] <= y < w.rect[3]:
            if PROMPTS.search(w.app):
                return True
            if w.solid:
                return False
    return False


# -- the app in front, and the keyboard ------------------------------------------------


def front(reader=None) -> str:
    """The app in front, "" when that is not known."""
    try:
        if sys.platform == "darwin":
            pid = reader.front() if reader is not None else None
            if pid is None:
                from AppKit import NSWorkspace

                app = NSWorkspace.sharedWorkspace().frontmostApplication()
                return str((app.bundleIdentifier() if app is not None else "") or "").lower()
            return _bundle(pid, "")
        if sys.platform == "win32":
            import ctypes

            pid = ctypes.c_ulong()
            ctypes.windll.user32.GetWindowThreadProcessId(ctypes.windll.user32.GetForegroundWindow(), ctypes.byref(pid))
            return _program(pid.value)
        from skyhop import wayland

        from Xlib import X, display

        d = display.Display()
        try:
            active = d.screen().root.get_full_property(d.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
            window = d.create_resource_object("window", int(active.value[0])) if active and active.value[0] else None
            app = " ".join(window.get_wm_class() or ()).lower() if window is not None else ""
            return app or (wayland.front_app() if wayland.running() else "")  # the X server doesn't know the Wayland ones
        finally:
            d.close()
    except Exception:
        log.debug("could not tell which app is in front", exc_info=True)
        return ""


def _focus_mac(reader) -> tuple[str, str, bool]:
    app = reader.ax.AXUIElementCreateApplication(reader.front())
    ref = reader._get(app, "AXFocusedUIElement")
    if ref is None:
        return "", "", False
    role, subrole = str(reader._get(ref, "AXRole") or ""), str(reader._get(ref, "AXSubrole") or "")
    names = [reader._get(ref, a) for a in ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp")]
    label = reader._get(ref, "AXTitleUIElement")
    if label is not None:
        names.append(reader._get(label, "AXValue") or reader._get(label, "AXTitle"))
    if subrole == "AXSearchField":
        names.insert(0, "search")  # first, so that a field called "Chats" is not taken for one that sends
    kind = {"AXTextField": "field", "AXTextArea": "area", "AXComboBox": "combobox"}.get(role, role.removeprefix("AX").lower())
    return kind, " ".join(str(n) for n in names if isinstance(n, str) and n), subrole == "AXSecureTextField"


def _focus_windows(reader) -> tuple[str, str, bool]:
    from skyhop.elements import ROLES

    found = reader._state()[0].GetFocusedElement()
    kind = found.CurrentControlType
    role = "area" if kind == 50030 else ROLES.get(kind, "other")  # a document
    return role, str(found.CurrentName or ""), bool(found.CurrentIsPassword)


def place(reader=None, page=None) -> Place:
    """Where the next key goes. `page` is what the reader said last, for a system that does not say it directly."""
    app = front(reader) or UNKNOWN
    try:
        if reader is not None and sys.platform in ("darwin", "win32"):
            role, name, secret = (_focus_mac if sys.platform == "darwin" else _focus_windows)(reader)
            if role:  # a browser says nothing until it has been read once
                return Place(app, role, " ".join(name.split())[:200], secret)
        elif reader is not None and hasattr(reader, "focused"):  # Linux: never the last page, the keyboard may have moved since
            role, name, secret = reader.focused()
            return Place(app, role, " ".join(name.split())[:200], secret or not role and page is not None and page.secret)
    except Exception:
        log.debug("could not tell what has the keyboard", exc_info=True)
    if page is not None:
        if page.secret:
            return Place(app, "field", "", True)
        for el in page.elements:
            if "has the keyboard" in el.state:
                return Place(app, "area" if el.role == "document" else el.role, el.name)
    return Place(app)
