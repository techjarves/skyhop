"""The controls on screen, read through macOS Accessibility.

The Mac counterpart of the Windows reader in elements.py: the same numbered list, from the window the user
is working in, its app's menu bar and any open menu. It uses the Accessibility permission Skyhop already has.
Everything read becomes an elements.Node, so the rules about what is listed are shared with Windows.

Positions are in points from the top left of the main display, which is what the screenshots and the mouse use.

Privacy: only the front app is read, never the value of a field, nothing of a password field or anything
inside one, and only controls the screenshot shows.
"""

from __future__ import annotations

import atexit
import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any

from skyhop import elements
from skyhop.elements import FIELDS, MAX_DEPTH, MAX_WORDS, Element, Node, Page, NoKeyboard, Stale, _text

log = logging.getLogger("skyhop.elements")

Rect = tuple[int, int, int, int]  # left, top, right, bottom

BUTTON, CHECKBOX, COMBOBOX, FIELD, LINK, MENUITEM, RADIO, SLIDER, TAB, CELL, ROW, OTHER = (
    50000, 50002, 50003, 50004, 50005, 50011, 50013, 50015, 50019, 50029, 50007, 0)
# AXRole -> the UI Automation control type that elements.ROLES gives a name to.
ROLES = {
    "AXButton": BUTTON, "AXMenuButton": BUTTON, "AXDisclosureTriangle": BUTTON, "AXIncrementor": SLIDER,
    "AXCheckBox": CHECKBOX, "AXRadioButton": RADIO, "AXPopUpButton": COMBOBOX, "AXComboBox": COMBOBOX,
    "AXTextField": FIELD, "AXTextArea": FIELD, "AXLink": LINK, "AXSlider": SLIDER, "AXMenuBarItem": MENUITEM,
    "AXMenuItem": MENUITEM, "AXRow": ROW, "AXCell": CELL,
}
STATES = {FIELD, COMBOBOX, CHECKBOX, RADIO, TAB, ROW}  # these show more than their name
WINDOW_BUTTONS = {"AXCloseButton": "Close", "AXMinimizeButton": "Minimize", "AXZoomButton": "Zoom",
                  "AXFullScreenButton": "Full screen"}  # they have no name of their own
PRESSABLE = {"AXImage", "AXGroup"}  # a control only when it has a name and can be pressed
TYPED_IN = {"AXTextField", "AXTextArea", "AXComboBox"}  # what is inside is the user's text, never a name
POPS_OUT = {"AXMenu", "AXPopover", "AXSheet"}  # these can reach past the window they belong to
CLIPS = {"AXScrollArea", "AXWebArea", "AXWindow", "AXSheet"}  # what scrolls or ends here hides what lies outside
ATTRIBUTES = ("AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXPosition", "AXSize", "AXEnabled", "AXChildren")

NODES = 12000  # a long page is walked from its top, past everything scrolled away; READ_SECONDS is the real limit
SLIVER = 4  # Chromium keeps what is scrolled away as a line of 1 point at the edge
READ_SECONDS = 0.8  # one read never takes longer; what was found by then is the list
ANSWER_SECONDS = 1.0  # how long one question to an app may take
SULK_SECONDS = 5.0  # an app that did not answer is left alone this long
FOCUS_SECONDS = 0.4

OK, INVALID, CANNOT_COMPLETE, NO_SUCH_ACTION, NO_SUCH_ATTRIBUTE = 0, -25202, -25204, -25206, -25205
NORMAL_LAYERS = {0, 8}  # windows and modal panels; not the Dock, menus or things that float over everything

# Chromium browsers describe their pages only to a screen reader; this is how one says it is there. Electron
# apps have a switch of their own (AXManualAccessibility).
BROWSERS = ("com.google.Chrome", "org.chromium.", "com.microsoft.edgemac", "com.brave.Browser", "com.vivaldi.",
            "com.operasoftware.", "company.thebrowser.")


@dataclass
class Live:
    """What acting on a control needs: the control itself, and how it looked when it was listed."""

    ref: Any
    pid: int
    role: str
    rect: Rect
    label: str


def _overlap(a: Rect, b: Rect) -> Rect:
    left, top, right, bottom = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return (left, top, right, bottom) if right > left and bottom > top else (0, 0, 0, 0)


class Reader:
    """Reads the front window's controls, and presses them, through macOS Accessibility."""

    def __init__(self, ax=None, quartz=None) -> None:
        if ax is None or quartz is None:  # both come with pynput
            import ApplicationServices as ax
            import Quartz as quartz

        self.ax, self.quartz = ax, quartz
        # On the system-wide element this sets the limit for every question this process asks.
        self.ax.AXUIElementSetMessagingTimeout(self.ax.AXUIElementCreateSystemWide(), ANSWER_SECONDS)
        self.sulking: dict[int, float] = {}  # process id -> when to try it again
        self.woken: dict[int, tuple[Any, str] | None] = {}  # process id -> what to switch off again at the end
        self.lock = threading.Lock()
        atexit.register(self.close)

    # -- asking -------------------------------------------------------------

    def _get(self, ref, attribute: str):
        error, value = self.ax.AXUIElementCopyAttributeValue(ref, attribute, None)
        return value if error == OK else None

    def _many(self, ref, attributes: tuple[str, ...] = ATTRIBUTES) -> list | None:
        """The attributes' values, None for one the control does not have; None when it did not answer."""
        error, values = self.ax.AXUIElementCopyMultipleAttributeValues(ref, attributes, 0, None)
        if error != OK or values is None:
            return None
        return [None if self._is_error(v) else v for v in values]

    def _is_error(self, value) -> bool:
        """A missing value comes back as an AXValue holding an error code."""
        return type(value).__name__ == "AXValueRef" and self.ax.AXValueGetType(value) == self.ax.kAXValueAXErrorType

    def _rect(self, position, size) -> Rect:
        if position is None or size is None:
            return 0, 0, 0, 0
        found, at = self.ax.AXValueGetValue(position, self.ax.kAXValueCGPointType, None)
        sized, wh = self.ax.AXValueGetValue(size, self.ax.kAXValueCGSizeType, None)
        if not (found and sized):
            return 0, 0, 0, 0
        return round(at.x), round(at.y), round(at.x + wh.width), round(at.y + wh.height)

    # -- finding the app ----------------------------------------------------

    @staticmethod
    def _own() -> set[int]:
        shell = os.environ.get("SKYHOP_SHELL_PID", "")
        return {os.getpid(), os.getppid(), *([int(shell)] if shell.isdigit() else [])}

    def front(self) -> int | None:
        """The app in front; None when that is Skyhop with a window of its own open, which would cover the rest.
        (NSWorkspace needs a run loop to stay up to date, and Accessibility often can't say which app has the
        keyboard. The window list alone would name the app behind one that has no window open.)"""
        error, process = self.ax.GetFrontProcess(None)
        if error == OK:
            error, pid = self.ax.GetProcessPID(process, None)
            if error == OK and pid and pid not in self._own():
                return pid
        q = self.quartz
        options = q.kCGWindowListOptionOnScreenOnly | q.kCGWindowListExcludeDesktopElements
        own = self._own()
        for window in q.CGWindowListCopyWindowInfo(options, q.kCGNullWindowID) or []:
            bounds, pid = window.get("kCGWindowBounds") or {}, int(window.get("kCGWindowOwnerPID", 0))
            if (window.get("kCGWindowLayer") in NORMAL_LAYERS and pid
                    and window.get("kCGWindowAlpha", 1) > 0
                    and bounds.get("Width", 0) >= 40 and bounds.get("Height", 0) >= 40):
                return None if pid in own else pid
        return None

    # -- reading ------------------------------------------------------------

    def read(self, screen: Rect, handle: int | None = None) -> list[Element]:
        """The controls of the app on top, or of the process `handle`."""
        return self.page(screen, handle).elements

    def page(self, screen: Rect, handle: int | None = None) -> Page:
        """The same, with the plain text on the window and what is in its fields."""
        pid = handle or self.front()
        if not pid or pid in self._own() or self.sulking.get(pid, 0) > time.monotonic():
            return Page()
        app = self.ax.AXUIElementCreateApplication(pid)
        asked = time.monotonic()
        error, window = self.ax.AXUIElementCopyAttributeValue(app, "AXFocusedWindow", None)
        if error == CANNOT_COMPLETE:
            if time.monotonic() - asked > ANSWER_SECONDS / 2:  # it hangs; one that is only starting says so at once
                self.sulking[pid] = time.monotonic() + SULK_SECONDS
            return Page()
        self._wake(app, pid)
        window = window or self._get(app, "AXMainWindow") or next(iter(self._get(app, "AXWindows") or []), None)
        walk = _Walk(self, pid, time.monotonic() + READ_SECONDS)
        walk.focused = self._get(app, "AXFocusedUIElement")
        root = self._tree(walk, app, window, pid, screen)
        about = self._many(window) if window is not None else None
        area = _overlap(self._rect(about[4], about[5]), screen) if about else (0, 0, 0, 0)
        found = elements.page(root, pid, screen, area, _label(about) if about else "", walk.busy)
        found.cut = found.cut or walk.budget <= 0 or time.monotonic() > walk.until
        return found

    def _tree(self, walk: "_Walk", app, window, pid: int, screen: Rect) -> Node:
        root = Node(OTHER, "", "", True, False, pid, screen)
        menus = [ref for ref in self._get(app, "AXChildren") or [] if self._get(ref, "AXRole") == "AXMenu"]
        bar = self._get(app, "AXMenuBar")
        for ref in (*menus, bar, window):  # an open menu is in front of the window, and the list has an end
            if ref is not None:
                node = walk.node(ref, 0, screen, None)
                if node is not None:
                    root.children.append(node)
        return root

    def _wake(self, app, pid: int) -> None:
        """Ask a browser or an Electron app, once, to describe its pages. It starts about 2 s later (measured), so
        the first list of a page is short, and the screenshot has to do until the next one."""
        with self.lock:
            if pid in self.woken:
                return
            self.woken[pid] = None
        # On already, for a screen reader or another tool: not Skyhop's to switch off.
        if self._get(app, "AXEnhancedUserInterface") or self._get(app, "AXManualAccessibility"):
            return
        for attribute in ("AXManualAccessibility", "AXEnhancedUserInterface"):
            if attribute == "AXEnhancedUserInterface" and not self._bundle(pid).startswith(BROWSERS):
                return
            error = self.ax.AXUIElementSetAttributeValue(app, attribute, True)
            if error == OK or self._get(app, attribute):  # Chrome says it can't, and does it all the same
                self.woken[pid] = (app, attribute)
                return

    @staticmethod
    def _bundle(pid: int) -> str:
        from AppKit import NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        return str(app.bundleIdentifier() or "") if app is not None else ""

    def close(self) -> None:
        """Leave the apps as they were found."""
        for woken in self.woken.values():
            if woken is not None:
                self.ax.AXUIElementSetAttributeValue(woken[0], woken[1], False)
        self.woken.clear()

    # -- acting -------------------------------------------------------------

    def check(self, el: Element) -> None:
        """Raise Stale unless the control is still there, with the same name, where the list said."""
        live: Live = el.live
        now = self._many(live.ref)
        if now is None or now[0] != live.role or _label(now) != live.label:
            raise Stale()
        # Allowing a press closes the menu the item is in; the item is the same, and is pressed without the mouse.
        if live.role != "AXMenuItem" and self._rect(now[4], now[5]) != live.rect:
            raise Stale()
        if el.name and not live.label:  # named by what is in it, and a list shows other things in the same rows
            node = _Walk(self, live.pid, time.monotonic() + READ_SECONDS).node(live.ref, 0, live.rect, None)
            if node is None or _text(node.name) != el.name:
                raise Stale()

    def focus(self, el: Element) -> None:
        """Put the keyboard in the field. Raises when it did not go there: typing would land somewhere else."""
        ref = el.live.ref
        self._usable(ref)
        app = self.ax.AXUIElementCreateApplication(el.live.pid)
        if self._get(app, "AXFrontmost") is False:  # keys go to the app in front, whatever field another one has
            self.ax.AXUIElementSetAttributeValue(app, "AXFrontmost", True)
        self.ax.AXUIElementSetAttributeValue(ref, "AXFocused", True)
        until = time.monotonic() + FOCUS_SECONDS
        while not self._get(ref, "AXFocused") or self._get(app, "AXFrontmost") is False:
            if time.monotonic() > until:
                raise NoKeyboard()
            time.sleep(0.03)

    def has_keyboard(self, el: Element) -> bool:
        """Whether what is typed now goes to this field, soon after a click on it."""
        until = time.monotonic() + FOCUS_SECONDS
        while not (self._get(el.live.ref, "AXFocused") and self.front() == el.live.pid):
            if time.monotonic() > until:
                return False
            time.sleep(0.03)
        return True

    def _usable(self, ref) -> None:
        if self._get(ref, "AXEnabled") is False:
            raise RuntimeError("the control is disabled right now")

    def press(self, el: Element) -> str | None:
        """Press the control the way it is meant to be used; None when it has no such way (click it then)."""
        self._usable(el.live.ref)
        if el.role in ("row", "cell"):
            return self._by_mouse(el)
        if el.role in FIELDS and el.live.role != "AXPopUpButton":
            try:
                self.focus(el)
                return "focus"
            except NoKeyboard:  # TextEdit's font size only takes it from a click
                return self._by_mouse(el)
        # A browser that does not describe its pages in full takes a press, says it worked and does nothing; it
        # does not offer the action then.
        error, offered = self.ax.AXUIElementCopyActionNames(el.live.ref, None)
        for action in ("AXPress", "AXPick"):
            if action not in (offered or ()):
                continue
            error = self.ax.AXUIElementPerformAction(el.live.ref, action)
            # A button that opens a menu or a dialog can hold its answer until that closes: it was pressed.
            if error in (OK, CANNOT_COMPLETE):
                return action[2:].lower()
            if error == INVALID:
                raise Stale()
        return self._by_mouse(el)

    def _by_mouse(self, el: Element) -> None:
        """A click goes to whatever is on top there, so the control's app has to be in front still."""
        if el.live.role == "AXMenuItem" or self.front() != el.live.pid:
            raise Stale()


def _label(values: list) -> str:
    """The name a control gives itself."""
    for value in (values[2], values[3]):
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())
    return ""


class _Walk:
    """One read of a tree: how much of it is left to walk, and by when."""

    def __init__(self, reader: Reader, pid: int, until: float) -> None:
        self.reader, self.pid, self.until, self.budget = reader, pid, until, NODES
        self.focused = None  # what has the keyboard
        self.busy = False  # a web page in it is still loading

    def node(self, ref, depth: int, clip: Rect, words: list[str] | None, in_row: bool = False,
             typed: bool = False, outer: Rect | None = None) -> Node | None:
        """`ref` and what is under it. `clip` is the part of the screen it can show in, and `outer` the part a menu
        that opens in it can; `words` collects the text inside a control that has no name of its own; `typed` is
        what the user is writing."""
        if self.budget <= 0 or time.monotonic() > self.until:
            return None
        self.budget -= 1
        r = self.reader
        values = r._many(ref)
        if values is None:
            return None
        role, subrole, _, _, position, size, enabled, children = values
        full = r._rect(position, size)
        label = _label(values)
        password = subrole == "AXSecureTextField"
        outer = outer or clip
        if role in POPS_OUT:
            clip = outer
        kind = self._kind(ref, role, subrole, label, in_row)
        if typed and kind in (LINK, ROW, CELL):  # named by the user's own words
            kind = OTHER
        name = "" if password else label or WINDOW_BUTTONS.get(subrole, "")
        rect = _overlap(full, clip)
        if min(rect[2] - rect[0], rect[3] - rect[1]) < SLIVER:
            rect = (0, 0, 0, 0)
        node = Node(kind, name, "", enabled is not False, password, self.pid, rect, live=Live(ref, self.pid, str(role), full, label))
        if password:
            return node
        # A file's name in a list sits in a field that takes no typing; what is in a real field is the user's own.
        fixed = role == "AXTextField" and kind == OTHER
        shows = rect != (0, 0, 0, 0)
        text = label
        if (role == "AXStaticText" or fixed and not label) and (words is not None or shows and not typed):
            said = r._get(ref, "AXValue")
            if isinstance(said, str) and said.strip() and " ".join(said.split()) != label:
                text = f"{label}: {said}" if label else said  # "main display: 42"
        if isinstance(text, str) and text.strip():
            if words is not None:
                words.append(text)
            if shows and not typed and (role in ("AXStaticText", "AXImage") or fixed):
                node.text, node.drawn = text, role == "AXImage"
        if role == "AXWebArea" and r._get(ref, "AXLoaded") is False:
            self.busy = True
        if shows and kind in STATES:
            node.state, node.whole = self._state(ref, role, kind)
        inside = _overlap(full, clip) if role in CLIPS else clip
        if depth >= MAX_DEPTH or inside == (0, 0, 0, 0) or not self._open(ref, role, node):
            return node
        unnamed, typed_in = kind != OTHER and not name, role in TYPED_IN
        collected: list[str] | None = None if typed_in else [] if unnamed else words
        for child in self._children(ref, role, children):
            found = self.node(child, depth + 1, inside, collected, in_row or role == "AXRow",
                              typed or typed_in, inside if role == "AXWebArea" else outer)
            if found is None and (self.budget <= 0 or time.monotonic() > self.until):
                break
            if found is not None:
                node.children.append(found)
        if unnamed:
            node.name = " ".join(collected or []) or self._described(ref, role)
            if words is not None:
                words.extend(collected or [])
        return node

    def _kind(self, ref, role, subrole, label: str, in_row: bool) -> int:
        if subrole == "AXTabButton":
            return TAB
        kind = ROLES.get(role, OTHER)
        if role in PRESSABLE and label:
            error, actions = self.reader.ax.AXUIElementCopyActionNames(ref, None)
            return BUTTON if error == OK and "AXPress" in (actions or ()) else OTHER
        if in_row and kind == CELL:
            return OTHER  # its row is listed
        if in_row and kind == FIELD:  # Finder shows a file's name in a field that takes no typing
            error, settable = self.reader.ax.AXUIElementIsAttributeSettable(ref, "AXFocused", None)
            return FIELD if error == OK and settable else OTHER
        return kind

    def _state(self, ref, role: str, kind: int) -> tuple[str, bool]:
        """What the screen shows of a control besides its name. It can be the user's own words, so it goes to the
        model, as the picture would, and nowhere else."""
        get = self.reader._get
        if kind in (FIELD, COMBOBOX):
            value = self._showing(ref) if role == "AXTextArea" else None
            if value is None:
                long = get(ref, "AXNumberOfCharacters")
                value = None if isinstance(long, int) and long > MAX_WORDS else get(ref, "AXValue")
            value = value if isinstance(value, str) and len(value) <= MAX_WORDS else None
            return elements.state(value or "", focused=self.focused is not None and self.focused == ref), value is not None
        if kind == ROW:
            return elements.state(selected=get(ref, "AXSelected") is True), False
        on = get(ref, "AXValue")
        on = bool(on) if isinstance(on, (bool, int, float)) else None
        if kind == CHECKBOX:
            return elements.state(on=on), False
        return elements.state(selected=bool(on) or get(ref, "AXSelected") is True), False

    def _showing(self, ref) -> str | None:
        """The part of a long text that is scrolled into sight; the rest is not on screen, so it is nobody's business."""
        shown = self.reader._get(ref, "AXVisibleCharacterRange")
        if shown is None:
            return None
        error, text = self.reader.ax.AXUIElementCopyParameterizedAttributeValue(ref, "AXStringForRange", shown, None)
        return text if error == OK and isinstance(text, str) else None

    def _open(self, ref, role, node: Node) -> bool:
        """False for a closed menu, whose items exist but are not on screen."""
        return role not in ("AXMenuBarItem", "AXMenuItem") or bool(self.reader._get(ref, "AXSelected"))

    def _children(self, ref, role, children) -> list:
        """A long list gives the rows it shows, instead of all of them."""
        if role in ("AXTable", "AXOutline"):
            rows = self.reader._get(ref, "AXVisibleRows")
            if rows is not None:
                return [*rows, *([header] if (header := self.reader._get(ref, "AXHeader")) is not None else [])]
        return list(children or [])

    def _described(self, ref, role: str) -> str:
        """The label beside a control, the hint inside it, or what a pop-up menu is set to."""
        beside = self.reader._get(ref, "AXTitleUIElement")
        chosen = [(ref, "AXValue")] if role == "AXPopUpButton" else []
        for source, attribute in ((beside, "AXValue"), (beside, "AXTitle"), (ref, "AXPlaceholderValue"),
                                  (ref, "AXHelp"), *chosen):
            text = self.reader._get(source, attribute) if source is not None else None
            if isinstance(text, str) and text.strip():
                return text
        return ""
