"""What the user is looking at when they summon Skyhop: active window and selected text."""

from __future__ import annotations

import os
import sys
import time


def active_window_title() -> str | None:
    try:
        import pygetwindow as gw  # ships with pyautogui on Windows and macOS

        window = gw.getActiveWindow()
        title = window if isinstance(window, str) else getattr(window, "title", None)  # macOS gives the title itself
        return (title.strip() or None) if isinstance(title, str) else None
    except Exception:
        return None


def see_through() -> bool:
    """False on a Linux desktop without a compositor: there a transparent window is solid black, and
    Skyhop's overlay would hide the whole screen."""
    if not sys.platform.startswith("linux"):
        return True
    try:
        from Xlib import X, display

        d = display.Display()
        try:
            owner = d.get_selection_owner(d.intern_atom(f"_NET_WM_CM_S{d.get_default_screen()}"))
            return owner != X.NONE
        finally:
            d.close()
    except Exception:
        return False


def foreground_handle() -> int | None:
    if sys.platform != "win32":
        return None
    import ctypes

    return ctypes.windll.user32.GetForegroundWindow() or None


def skyhop_in_front() -> bool:
    """True when one of Skyhop's own windows, such as the bar showing an answer, has the keyboard.

    The desktop shell passes its process id in SKYHOP_SHELL_PID; its windows belong to that process.
    """
    shell, handle = os.environ.get("SKYHOP_SHELL_PID"), foreground_handle()
    if not shell or not handle:
        return False
    import ctypes

    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    return str(pid.value) == shell


def focus_handle(handle: int | None) -> None:
    """Give keyboard focus back to the app the user was working in."""
    if sys.platform != "win32" or not handle:
        return
    import ctypes

    ctypes.windll.user32.SetForegroundWindow(handle)


def grab_selection() -> str | None:
    """Copy the current selection without losing the user's clipboard. Not in a terminal, where Ctrl+C ends what is
    running, nor in a password manager."""
    from skyhop import apps_seen, wayland
    from skyhop.actions import _own_keys

    if wayland.running():  # pressing Ctrl+C there takes the user's permission, which only a task asks for
        return None

    app = apps_seen.front()
    if apps_seen.TERMINALS.search(app) or apps_seen.SECRETS.search(app):
        return None
    try:
        import pyautogui
        import pyperclip
    except Exception:
        return None
    try:
        old = pyperclip.paste()
    except Exception:
        old = None
    sentinel = f"__skyhop_{time.time_ns()}__"
    try:
        pyperclip.copy(sentinel)
        pyautogui.keyUp("alt")
        pyautogui.keyUp("shift")
        own = _own_keys()
        if own is not None:
            own.press(["command" if sys.platform == "darwin" else "ctrl", "c"])
        else:
            pyautogui.hotkey("ctrl", "c")
        time.sleep(0.15)
        text = pyperclip.paste()
    except Exception:
        text = sentinel
    finally:
        if old is not None:
            try:
                pyperclip.copy(old)
            except Exception:
                pass
    if not text or text == sentinel:
        return None
    return text[:4000]
