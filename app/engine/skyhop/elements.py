"""The controls on screen, read through Windows UI Automation.

The model gets a numbered list of the foreground window's buttons, fields, links
and the like next to each screenshot (`#4 button "Send" @812,640`), and can act
on a control by its number instead of guessing pixels. One cross-process call
(ElementFromHandleBuildCache with a subtree cache request) brings back the whole
tree with every property needed, so reading even a large app costs about 0.1 s.

Privacy: only the foreground window's own process is read, nothing of a password
field or anything inside one, and only controls the screenshot shows.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import threading
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("skyhop.elements")

MAX_ELEMENTS = 150  # what one prompt carries
MAX_NODES = 3000  # what one read walks
MAX_DEPTH = 40
MAX_TEXT = 60
MAX_WORDS = 1000  # characters of one piece of plain text, or of what is in a field
ALL_WORDS = 6000  # of all the plain text in one list
CONTROLS = "Controls on screen (number, kind, name, centre):"  # what a list starts with in the conversation

# UIA_*ControlTypeId -> the role the model reads.
ROLES = {
    50000: "button", 50031: "button", 50004: "field", 50030: "document", 50005: "link", 50019: "tab",
    50011: "menuitem", 50029: "cell", 50007: "row", 50024: "row", 50002: "checkbox", 50013: "radio",
    50003: "combobox", 50015: "slider", 50016: "slider",
}
FIELDS = {"field", "combobox", "document"}

# UIA_*PropertyId values the one cache request holds.
BOUNDING_RECTANGLE, PROCESS_ID, CONTROL_TYPE, NAME, IS_ENABLED, AUTOMATION_ID, IS_PASSWORD = (
    30001, 30002, 30003, 30005, 30010, 30011, 30019)
HAS_KEYBOARD, VALUE, SELECTED, TOGGLED = 30008, 30045, 30079, 30086
CACHED = (BOUNDING_RECTANGLE, PROCESS_ID, CONTROL_TYPE, NAME, IS_ENABLED, AUTOMATION_ID, IS_PASSWORD,
          HAS_KEYBOARD, VALUE, SELECTED, TOGGLED)
WORDS = 50020  # UIA_TextControlTypeId


@dataclass
class Node:
    """One UI Automation element as read, before any filtering."""

    control_type: int
    name: str
    automation_id: str
    enabled: bool
    password: bool
    pid: int
    rect: tuple[int, int, int, int]  # left, top, right, bottom in screen pixels
    children: list["Node"] = field(default_factory=list)
    live: Any = None  # the IUIAutomationElement, to act on
    text: str = ""  # plain text on the page
    state: str = ""  # what is in a field, or whether it is on or selected; for the model only, never kept
    whole: bool = False  # `state` has all that shows in this field
    drawn: bool = False  # `text` is only what a picture is called


@dataclass
class Element:
    role: str
    name: str
    enabled: bool
    rect: tuple[int, int, int, int]
    live: Any = field(default=None, compare=False, repr=False)
    state: str = field(default="", compare=False, repr=False)

    @property
    def center(self) -> tuple[int, int]:
        left, top, right, bottom = self.rect
        return (left + right) // 2, (top + bottom) // 2


@dataclass
class Page:
    """A window as the model can read it without a picture."""

    items: list["Element | str"] = field(default_factory=list)  # controls and plain text, in reading order
    title: str = ""
    covered: float = 0.0  # 1 less the biggest empty part of the window, as a share of it
    inside: int = 0  # how many things listed are in the window itself, and not in the menu bar
    nameless: int = 0  # controls that say nothing about themselves, and are not listed
    cut: bool = False  # there was more than fits
    busy: bool = False  # a web page is still loading
    secret: bool = False  # a password field has the keyboard

    @property
    def elements(self) -> list[Element]:
        return [item for item in self.items if isinstance(item, Element)]

    def enough(self) -> bool:
        """Whether the list says what is on screen. A video, a drawing, a game or a page that the browser has not
        described yet leaves most of the window empty, and takes a picture."""
        return self.inside >= ENOUGH_ITEMS and self.covered >= ENOUGH_COVERED

    def signature(self) -> tuple[str, ...]:
        """What the page says, without its clocks and counters, to see when it stops changing."""
        return tuple(re.sub(r"\d+", "0", item if isinstance(item, str) else f"{item.role} {item.name}") for item in self.items)


def says(page: "Page | None") -> tuple:
    """What the page says, with what is on, selected or typed in it; () without a page."""
    return (page.signature(), tuple(el.state for el in page.elements)) if page is not None else ()


ENOUGH_ITEMS = 5
ENOUGH_COVERED = 0.7
ACROSS, DOWN = 24, 18  # the window is looked at in this many parts
BIG = 1 / 8  # of the window: a box this size that only has a name says little about what is in it


def _text(value: str, longest: int = MAX_TEXT) -> str:
    return " ".join(str(value or "").split())[:longest]


def flatten(root: Node, pid: int, screen: tuple[int, int, int, int]) -> list[Element]:
    """The controls worth listing, in reading order: in `pid`, on `screen`, with a size, never a password field
    or anything inside one."""
    return page(root, pid, screen).elements


def page(root: Node, pid: int, screen: tuple[int, int, int, int], window: tuple[int, int, int, int] | None = None,
         title: str = "", busy: bool = False) -> Page:
    """The same controls with the plain text between them, and how much of `window` they describe."""
    found = Page(title=_text(title, MAX_WORDS), busy=busy)
    out, words, boxes, controls = found.items, 0, [], 0
    stack: list[tuple[Node, list[str]]] = [(root, [""])]  # with what is left of the name of the control it is in
    while stack:
        node, inside = stack.pop()
        if controls >= MAX_ELEMENTS:
            found.cut = True
            break
        if node.password or node.pid != pid:
            found.secret = found.secret or node.password and "has the keyboard" in node.state
            continue
        role = ROLES.get(node.control_type)
        left, top, right, bottom = node.rect
        cx, cy = (left + right) // 2, (top + bottom) // 2
        visible = right > left and bottom > top and screen[0] <= cx < screen[2] and screen[1] <= cy < screen[3]
        name = _text(node.name) or _text(node.automation_id)
        listed = bool(role and visible and (name or role in FIELDS))
        if listed:
            out.append(Element(role, name, node.enabled, node.rect, node.live, node.state))
            controls += 1
            words += len(node.state)
            boxes.append((node.rect, node.whole))
        elif role and visible:
            found.nameless += 1
        elif visible and node.text and not _said(text := _text(node.text, ALL_WORDS), inside):
            if len(text) > MAX_WORDS or words + len(text) > ALL_WORDS:
                found.cut = True
                text = text[:max(0, min(MAX_WORDS, ALL_WORDS - words))]
            if text:
                out.append(f"[image] {text}" if node.drawn else text)
                words += len(text)
                boxes.append((node.rect, not node.drawn))
        within = [name] if listed else inside
        stack.extend((child, within) for child in reversed(node.children))
    area = window or screen
    found.inside = sum(_middle_in(rect, area) for rect, _ in boxes)
    found.covered = 1 - _hole(boxes, area)
    return found


def _said(text: str, name: list[str]) -> bool:
    """Whether the control's name has this text already; each word of the name counts once."""
    found = re.search(rf"(?<!\S){re.escape(text)}(?!\S)", name[0]) if text else None
    if found:
        name[0] = name[0][:found.start()] + name[0][found.end():]
    return found is not None


def _middle_in(rect: tuple[int, int, int, int], area: tuple[int, int, int, int]) -> bool:
    x, y = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
    return area[0] <= x < area[2] and area[1] <= y < area[3]


def _hole(boxes: list[tuple[tuple[int, int, int, int], bool]], window: tuple[int, int, int, int]) -> float:
    """The biggest rectangle of the window with nothing listed in it, as a share of the window: a video, a drawing,
    or a page that is not described. `boxes` are what is listed, and whether that says all there is to see in it."""
    left, top, right, bottom = window
    width, height = (right - left) / ACROSS, (bottom - top) / DOWN
    if width <= 0 or height <= 0:
        return 1.0
    parts = set()
    for (x1, y1, x2, y2), says in boxes:
        x1, y1, x2, y2 = max(x1, left), max(y1, top), min(x2, right), min(y2, bottom)
        if x2 <= x1 or y2 <= y1 or not says and (x2 - x1) * (y2 - y1) > (right - left) * (bottom - top) * BIG:
            continue
        parts |= {(column, row) for column in range(int((x1 - left) / width), min(ACROSS, int((x2 - left - 1) / width) + 1))
                  for row in range(int((y1 - top) / height), min(DOWN, int((y2 - top - 1) / height) + 1))}
    biggest, empty = 0, [0] * ACROSS  # how many empty parts are above each other, down to this row
    for row in range(DOWN):
        empty = [0 if (column, row) in parts else empty[column] + 1 for column in range(ACROSS)]
        for start in range(ACROSS):
            lowest = DOWN
            for end in range(start, ACROSS):
                lowest = min(lowest, empty[end])
                if not lowest:
                    break
                biggest = max(biggest, lowest * (end - start + 1))
    return biggest / (ACROSS * DOWN)


def lines(elements: "list[Element | str]", shot, relative: bool = False) -> str:
    """The list as the model reads it, with each control's centre in screenshot pixels, or from 0 to 1000
    across the screenshot for a model that counts that way. Plain text has no number: it can't be pressed."""
    across, down = (1000 / shot.width, 1000 / shot.height) if relative else (1, 1)
    rows = []
    n = 0
    for el in elements:
        if isinstance(el, str):
            rows.append(f"- {el}")
            continue
        n += 1
        x, y = el.center
        sx, sy = round((x - shot.left) / shot.scale * across), round((y - shot.top) / shot.scale * down)
        name = f' "{el.name}"' if el.name else ""
        # Qwen3-VL copies the way it reads a position: after "@617,978" it calls click with {"x": 617, 978}.
        at = f'{{"x": {sx}, "y": {sy}}}' if relative else f"@{sx},{sy}"
        rows.append(f"#{n} {el.role}{name} {at}" + ("" if el.enabled else " (disabled)") + (f" {el.state}" if el.state else ""))
    return "\n".join(rows)


SAID = re.compile(r"^(?:please\s+)?(?:click|press|tap|hit|select|choose|open|go to|switch to)(?:\s+on)?(?:\s+the)?\s+"
                  r"(?P<name>.+?)(?:\s+(?:button|link|tab|menu|menu item|item|option|checkbox|box))?[\s.!]*$", re.I)
SHORTCUT = re.compile(r"\s*\([^)]*\)\s*$")  # "Go Back (Alt+LeftArrow)": the part in brackets is not its name


def _plain(name: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", SHORTCUT.sub("", name).lower()).split())


def match(said: str, elements: list[Element]) -> Element | None:
    """The one enabled control a request like "click Save" or "open the File menu" names, if exactly one."""
    m = SAID.match(said.strip())
    if not m:
        return None
    name = _plain(m["name"])
    found = {el.center: el for el in elements if el.enabled and el.name and _plain(el.name) == name}
    return next(iter(found.values())) if len(found) == 1 else None


def called(name: str, elements: list[Element]) -> list[Element]:
    """The enabled controls with exactly this name, one for each place."""
    wanted = _plain(name)
    return list({el.center: el for el in elements if wanted and el.enabled and el.name and _plain(el.name) == wanted}.values())


def describe(el: Element) -> str:
    return f'{el.role} "{el.name}"' if el.name else el.role


def state(value: str = "", *, on: bool | None = None, selected: bool = False, focused: bool = False) -> str:
    """What the picture would show of a control besides its name."""
    text = _text(value, MAX_WORDS)
    said = [f'contains "{text}"'] if text else []
    if on is not None:
        said.append("on" if on else "off")
    if selected:
        said.append("selected")
    if focused:
        said.append("has the keyboard")
    return f"[{', '.join(said)}]" if said else ""


# UIA_*PatternId values used to act.
INVOKE, EXPAND_COLLAPSE, SELECTION_ITEM, TOGGLE = 10000, 10005, 10010, 10015
PRESS_TIMEOUT = 2.0  # a button that opens a modal dialog can hold Invoke until the dialog closes


class Stale(Exception):
    """The control changed or went away since the list was read."""


class NoKeyboard(RuntimeError):
    """The field was asked to take the keyboard and did not."""

    def __init__(self) -> None:
        super().__init__("the field did not take the keyboard; click it first")


class Reader:
    """Reads the foreground window's controls, and presses them, through UI Automation (Windows only).

    COM objects belong to the thread that made them, and every task runs on a thread of its own,
    so each thread gets its own automation object, in the multithreaded apartment.
    """

    def __init__(self) -> None:
        from comtypes.client import GetModule

        self.mod = GetModule("UIAutomationCore.dll")
        self._local = threading.local()
        self._state()  # fail here, not in the first task, when UI Automation is missing

    def _state(self):
        local = self._local
        if not hasattr(local, "uia"):
            import comtypes
            from comtypes.client import CreateObject

            try:
                comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            except OSError:  # this thread already joined COM some other way; that works too
                pass
            local.uia = CreateObject(self.mod.CUIAutomation, interface=self.mod.IUIAutomation)
            local.cache = local.uia.CreateCacheRequest()
            for prop in CACHED:
                local.cache.AddProperty(prop)
            local.cache.TreeScope = self.mod.TreeScope_Subtree
            local.cache.TreeFilter = local.uia.ControlViewCondition
        return local.uia, local.cache

    def read(self, screen: tuple[int, int, int, int], hwnd: int | None = None) -> list[Element]:
        """The controls of window `hwnd`, or of the foreground window."""
        return self.page(screen, hwnd).elements

    def page(self, screen: tuple[int, int, int, int], hwnd: int | None = None) -> Page:
        import ctypes

        hwnd = hwnd or ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return Page()
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in (os.getpid(), os.getppid()):  # Skyhop's own window
            return Page()
        uia, cache = self._state()
        root = uia.ElementFromHandleBuildCache(hwnd, cache)
        budget = [MAX_NODES]
        top = self._node(root, 0, budget)
        found = page(top, pid.value, screen, top.rect, top.name)
        found.cut = found.cut or budget[0] <= 0
        return found

    def _node(self, e, depth: int, budget: list[int]) -> Node:
        budget[0] -= 1
        r = e.CachedBoundingRectangle
        node = Node(e.CachedControlType, e.CachedName or "", e.CachedAutomationId or "", bool(e.CachedIsEnabled),
                    bool(e.CachedIsPassword), e.CachedProcessId, (r.left, r.top, r.right, r.bottom), live=e)
        if node.password or depth >= MAX_DEPTH:
            return node
        if node.control_type == WORDS:
            node.text = node.name
        elif node.control_type in ROLES:
            node.state, node.whole = self._state_of(e, ROLES[node.control_type])
        kids = e.GetCachedChildren()
        for i in range(kids.Length if kids else 0):
            if budget[0] <= 0:
                break
            node.children.append(self._node(kids.GetElement(i), depth + 1, budget))
        return node

    @staticmethod
    def _state_of(e, role: str) -> tuple[str, bool]:
        def get(prop: int):
            try:
                return e.GetCachedPropertyValue(prop)
            except Exception:  # not every control has every property
                return None

        value = get(VALUE) if role in ("field", "combobox") else None  # a web page's is its address
        value = value if isinstance(value, str) and len(value) <= MAX_WORDS else None  # which part shows is not known
        on = {0: False, 1: True}.get(get(TOGGLED)) if role in ("checkbox", "button") else None
        return state(value or "", on=on if role == "checkbox" or on else None,
                     selected=role in ("tab", "radio", "row", "cell") and get(SELECTED) is True,
                     focused=role in FIELDS and get(HAS_KEYBOARD) is True), value is not None

    def check(self, el: Element) -> None:
        """Raise Stale unless the control is still there, with the same name, where the list said."""
        try:
            r = el.live.CurrentBoundingRectangle
            name = _text(el.live.CurrentName)
        except Exception:
            raise Stale() from None
        if (r.left, r.top, r.right, r.bottom) != el.rect or (el.name and name and name != el.name):
            raise Stale()

    def focus(self, el: Element) -> None:
        el.live.SetFocus()

    def press(self, el: Element) -> str | None:
        """Press the control the way it is meant to be used; None when it has no such way (click it then)."""
        mod = self.mod
        for pattern, interface, how in ((INVOKE, mod.IUIAutomationInvokePattern, "Invoke"),
                                        (TOGGLE, mod.IUIAutomationTogglePattern, "Toggle"),
                                        (SELECTION_ITEM, mod.IUIAutomationSelectionItemPattern, "Select"),
                                        (EXPAND_COLLAPSE, mod.IUIAutomationExpandCollapsePattern, None)):
            found = el.live.GetCurrentPattern(pattern)
            if not found:
                continue
            control = found.QueryInterface(interface)
            if how is None:  # open it when closed, close it when open
                how = "Expand" if control.CurrentExpandCollapseState == 0 else "Collapse"
            _within(getattr(control, how), PRESS_TIMEOUT)
            return how.lower()
        if el.role in FIELDS:
            self.focus(el)
            return "focus"
        return None


def _within(fn, seconds: float) -> None:
    """Run fn, but stop waiting after `seconds`: it has taken effect by then, it is only slow to return."""
    errors: list[BaseException] = []

    def run() -> None:
        import comtypes

        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass
        try:
            fn()
        except BaseException as e:  # reported to the caller below
            errors.append(e)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    if errors:
        raise errors[0]


def primary_screen() -> tuple[int, int, int, int]:
    """The primary display as the screenshots show it: in physical pixels, or in points on a Mac."""
    if sys.platform != "win32":
        from skyhop.screen import primary_display

        return primary_display()
    import ctypes

    metrics = ctypes.windll.user32.GetSystemMetrics
    return 0, 0, metrics(0), metrics(1)


def make_reader():
    """The reader for this system; None where there is none, and the model works from pixels alone."""
    try:
        if sys.platform == "win32":
            return Reader()
        if sys.platform == "darwin":
            from skyhop import elements_mac

            return elements_mac.Reader()
        if sys.platform.startswith("linux"):
            from skyhop import elements_linux

            return elements_linux.Reader()
    except Exception:
        log.warning("the controls on screen can't be read; the model works from the screenshot alone", exc_info=True)
    return None
