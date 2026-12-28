"""The controls on screen, read through AT-SPI, the accessibility bus of Linux desktops.

The Linux counterpart of the Windows reader in elements.py and the Mac one in elements_mac.py: the same
numbered list, from the window the user is working in and any open menu. Everything read becomes an
elements.Node, so the rules about what is listed are shared.

X11 windows only, also on a Wayland desktop: a Wayland app does not know where on the screen it is, so there the
model works from the picture alone.

The bus answers one question per message, so questions are sent many at a time: a window takes two rounds for
each level of its tree, however wide the level is.

Privacy: only the window in front is read, never the text of a field, nothing of a password field or anything
inside one, and only controls the screenshot shows.
"""

from __future__ import annotations

import atexit
import logging
import os
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, field

from skyhop import elements, wayland
from skyhop.elements import MAX_DEPTH, MAX_WORDS, Element, Node, Page, NoKeyboard, Stale
from skyhop.elements_mac import _overlap

log = logging.getLogger("skyhop.elements")

Rect = tuple[int, int, int, int]  # left, top, right, bottom
Ref = tuple[str, str]  # the app's name on the bus, and the object in it
Call = tuple[Ref, str, str, str, tuple]  # object, interface, method, signature, arguments

ACCESSIBLE, COMPONENT, TEXTS = "org.a11y.atspi.Accessible", "org.a11y.atspi.Component", "org.a11y.atspi.Text"
PROPERTIES, DBUS = "org.freedesktop.DBus.Properties", "org.freedesktop.DBus"
APP, ROOT = "org.a11y.atspi.Application", "/org/a11y/atspi/accessible/root"
REGISTRY: Ref = ("org.a11y.atspi.Registry", ROOT)
A11Y: Ref = ("org.a11y.Bus", "/org/a11y/bus")
NOTHING = "/org/a11y/atspi/null"

BUTTON, CHECKBOX, COMBOBOX, FIELD, LINK, MENUITEM, RADIO, SLIDER, TAB, CELL, ROW, OTHER = (
    50000, 50002, 50003, 50004, 50005, 50011, 50013, 50015, 50019, 50029, 50007, 0)
# AtspiRole -> the UI Automation control type that elements.ROLES gives a name to.
ROLES = {
    43: BUTTON, 62: BUTTON, 129: BUTTON,  # push button, toggle button, menu button
    7: CHECKBOX, 130: CHECKBOX, 44: RADIO, 11: COMBOBOX, 79: FIELD, 88: LINK, 37: TAB, 51: SLIDER, 52: SLIDER,
    8: MENUITEM, 33: MENUITEM, 35: MENUITEM, 45: MENUITEM, 59: MENUITEM,
    56: CELL, 32: ROW, 90: ROW, 91: ROW,
}
APPLICATION, COMBO, DIALOG, FRAME, LABEL, MENU, PASSWORD, POPUP, SPIN, TEXT, WINDOW = 75, 11, 16, 23, 29, 33, 40, 41, 52, 61, 69
WORDS = {LABEL, 73, 83, 116}  # label, paragraph, heading, static: text that can name what it sits in
CLIPS = {49, 68, 95}  # scroll pane, viewport, web page: what lies outside is scrolled away
LISTS = {31, 98}  # list, list box
LONG = LISTS | {55, 65, 66}  # also tables and trees
TOPS = {WINDOW, POPUP, MENU}  # an open menu can be a window of its own
IN_FRONT = {FRAME, DIALOG, WINDOW, 2, 19, 9, 22}  # also alert, file, colour and font choosers
PLAIN = 20  # filler: what Qt calls a window that is a bare QWidget
SECTION = 85  # what Chromium calls a page's own text editor
ACTIVE, CHECKED, DEFUNCT, EDITABLE, FOCUSABLE, FOCUSED, MULTI_LINE, SELECTED, SENSITIVE, SHOWING = 1, 4, 6, 7, 11, 12, 17, 23, 24, 25
STATES = {CHECKBOX, RADIO, TAB, ROW, CELL}  # these show more than their name

READ_SECONDS = 0.8  # one read never takes longer; what was found by then is the list
ANSWER_SECONDS = 1.0  # how long an app may take to answer
SULK_SECONDS = 20.0  # an app that did not answer is left alone this long
FOCUS_SECONDS = 0.4
AT_ONCE = 256  # questions on their way at the same time
NODES = 12000  # a long page can have thousands of things on one level; READ_SECONDS is the real limit
MANY = 300  # a list with more items than this is asked what it shows, not for all of them
STEP = 9  # px between the places where such a list is asked

NO_ANSWER = object()


@dataclass
class Live:
    """What acting on a control needs: where it is on the bus, and how it looked when it was listed."""

    ref: Ref
    role: int
    raw: Rect  # as the app gave it, before scaling and moving
    name: str
    space: int  # the coordinates `raw` is in: 0 the screen, 1 the window
    window: Window


@dataclass
class Window:
    """A window as the X server knows it: whose it is, and which pixels it covers."""

    pid: int
    title: str
    rect: Rect
    shadow: Rect = (0, 0, 0, 0)  # left, right, top, bottom: a shadow the app drew itself, inside `rect`
    xid: int = 0
    floats: bool = False  # kept above all other windows


@dataclass
class Item:
    ref: Ref
    node: Node
    clip: Rect
    role: int = 0
    full: Rect = (0, 0, 0, 0)  # where it is, whether or not it shows
    parent: Item | None = None
    words: list[str] = field(default_factory=list)
    typed: bool = False  # what is in it is the user's own
    lines: bool = False  # Enter makes a new line in it


class Bus:
    """One connection to a message bus that sends many questions before it waits for the answers."""

    def __init__(self, address: str) -> None:
        from jeepney.io.blocking import open_dbus_connection

        self.link = open_dbus_connection(bus=address, auth_timeout=ANSWER_SECONDS)

    def ask(self, calls: list[Call], seconds: float) -> list:
        """The answers in order: a tuple, None for an error, NO_ANSWER for one that did not come in time."""
        from jeepney import DBusAddress, HeaderFields, MessageType, new_method_call

        answers: list = [NO_ANSWER] * len(calls)
        until = time.monotonic() + seconds
        for start in range(0, len(calls), AT_ONCE):
            waiting = {}
            for n, ((name, path), interface, method, signature, body) in enumerate(calls[start:start + AT_ONCE], start):
                serial = next(self.link.outgoing_serial)
                message = new_method_call(DBusAddress(path, name, interface), method, signature or None, body)
                self.link.send(message, serial=serial)
                waiting[serial] = n
            while waiting:
                left = until - time.monotonic()
                if left <= 0:
                    return answers
                try:
                    reply = self.link.receive(timeout=left)
                except TimeoutError:
                    return answers
                n = waiting.pop(reply.header.fields.get(HeaderFields.reply_serial), None)
                if n is not None:
                    answers[n] = reply.body if reply.header.message_type is MessageType.method_return else None
        return answers

    def close(self) -> None:
        self.link.close()


class Screen:
    """The windows, front to back, from the X server."""

    def __init__(self) -> None:
        from Xlib import display

        self.display = display.Display()
        self.root = self.display.screen().root

    def _property(self, window, name: str) -> list:
        from Xlib import X

        found = window.get_full_property(self.display.intern_atom(name), X.AnyPropertyType)
        return found.value if found is not None else []

    def a11y_address(self) -> str:
        value = self._property(self.root, "AT_SPI_BUS")
        return value.decode() if isinstance(value, bytes) else str(value or "")

    def windows(self) -> Iterable[Window]:
        """The active window, then the others from the top down. Panels and the desktop are left out."""
        from Xlib import X
        from Xlib.error import XError

        active, stack = self._property(self.root, "_NET_ACTIVE_WINDOW"), self._property(self.root, "_NET_CLIENT_LIST_STACKING")
        if wayland.running() and not set(active) & set(stack):  # a Wayland window is in front of all of these
            return
        order = [*active, *reversed(stack)]
        skip = {self.display.intern_atom(f"_NET_WM_WINDOW_TYPE_{kind}") for kind in ("DOCK", "DESKTOP", "NOTIFICATION")}
        floats = self.display.intern_atom("_NET_WM_STATE_ABOVE")
        for xid in dict.fromkeys(int(x) for x in order if x):
            window = self.display.create_resource_object("window", xid)
            try:
                if window.get_attributes().map_state != X.IsViewable or skip & set(self._property(window, "_NET_WM_WINDOW_TYPE")):
                    continue
                size, at = window.get_geometry(), window.translate_coords(self.root, 0, 0)
                pid = self._property(window, "_NET_WM_PID")
                title = self._property(window, "_NET_WM_NAME") or window.get_wm_name() or ""
                shadow = tuple(int(n) for n in self._property(window, "_GTK_FRAME_EXTENTS"))
                state = list(self._property(window, "_NET_WM_STATE"))
            except XError:  # it closed meanwhile
                continue
            left, top = -at.x, -at.y  # translate_coords answers where the root is, seen from the window
            yield Window(int(pid[0]) if len(pid) else 0, title.decode("utf-8", "replace") if isinstance(title, bytes) else title,
                         (left, top, left + size.width, top + size.height), shadow if len(shadow) == 4 else (0, 0, 0, 0),
                         xid, floats in state)

    def owners(self) -> set[int]:
        """The process ids of all windows, also the ones that are minimised or on another workspace."""
        from Xlib.error import XError

        pids = set()
        for xid in self._property(self.root, "_NET_CLIENT_LIST_STACKING"):
            try:
                pids.update(int(pid) for pid in self._property(self.display.create_resource_object("window", int(xid)), "_NET_WM_PID"))
            except XError:  # it closed meanwhile
                continue
        return pids

    def popups(self, xid: int) -> list[Rect]:
        """Where the program that owns window `xid` shows a menu, a drop-down, a tooltip or the like: windows of its
        own that no window manager knows about."""
        from Xlib import X
        from Xlib.error import XError

        program, found = ~self.display.display.info.resource_id_mask, []
        for window in self.root.query_tree().children:
            if window.id & program != xid & program:
                continue
            try:
                looks, at = window.get_attributes(), window.get_geometry()  # a child of the root: placed on the screen
                if looks.override_redirect and looks.map_state == X.IsViewable:
                    found.append((at.x, at.y, at.x + at.width, at.y + at.height))
            except XError:  # it closed meanwhile
                continue
        return found


def _touch(a: Rect, b: Rect) -> bool:
    return a[0] <= b[2] + 4 and b[0] <= a[2] + 4 and a[1] <= b[3] + 4 and b[1] <= a[3] + 4


def _inside(point: tuple[int, int], rect: Rect) -> bool:
    return rect[0] <= point[0] < rect[2] and rect[1] <= point[1] < rect[3]


def _same_size(a: Rect, b: Rect) -> bool:
    return abs((a[2] - a[0]) - (b[2] - b[0])) <= 3 and abs((a[3] - a[1]) - (b[3] - b[1])) <= 3


def _has(states, bit: int) -> bool:
    return len(states) > bit // 32 and bool(states[bit // 32] >> bit % 32 & 1)


class Reader:
    """Reads the front window's controls, and puts the keyboard in them, over the accessibility bus."""

    def __init__(self, bus=None, screen=None) -> None:
        self.screen = screen or Screen()
        self.lock = threading.RLock()  # one conversation with the bus at a time
        self.sulking: dict[str, float] = {}  # an app's name on the bus -> when to try it again
        self.woken: set[str] = set()  # apps asked to describe their pages
        self.can_focus: list[Item] = []  # what can have the keyboard in the window that was read last
        self.seen_in = 0  # that window
        self.restore = None
        atexit.register(self.close)  # first: a start that fails half-way is put right too
        self.bus = bus or self._connect()

    def _connect(self) -> Bus:
        """Find the accessibility bus. Apps read whether anyone needs them to describe themselves when they start
        (Chromium, Electron) or while they run (Qt 6, Firefox), so it is switched on here and put back at the end."""
        address = os.environ.get("AT_SPI_BUS_ADDRESS", "")
        if not address:
            session = Bus("SESSION")
            answer = session.ask([(A11Y, "org.a11y.Bus", "GetAddress", "", ())], 5 * ANSWER_SECONDS)[0]
            address = answer[0] if isinstance(answer, tuple) else self.screen.a11y_address()
            enabled = session.ask([(A11Y, PROPERTIES, "Get", "ss", ("org.a11y.Status", "IsEnabled"))], ANSWER_SECONDS)[0]
            if isinstance(enabled, tuple) and not enabled[0][1]:
                self._enable(session, True)
                self.restore = session
            else:
                session.close()
        if not address:
            raise RuntimeError("this desktop has no accessibility bus")
        return Bus(address)

    @staticmethod
    def _enable(session: Bus, on: bool) -> None:
        # Never ScreenReaderEnabled: that starts the desktop's own screen reader.
        session.ask([(A11Y, PROPERTIES, "Set", "ssv", ("org.a11y.Status", "IsEnabled", ("b", on)))], ANSWER_SECONDS)

    def close(self) -> None:
        """Leave the desktop as it was found."""
        session, self.restore = self.restore, None
        if session is not None:
            try:
                reader = session.ask([(A11Y, PROPERTIES, "Get", "ss", ("org.a11y.Status", "ScreenReaderEnabled"))], ANSWER_SECONDS)[0]
                if not (isinstance(reader, tuple) and reader[0][1]):  # switched on since: it needs this as well
                    self._enable(session, False)
            except Exception:  # the desktop is shutting down
                log.debug("could not switch accessibility off again", exc_info=True)

    def _ask(self, calls: list[Call], seconds: float = ANSWER_SECONDS) -> list:
        try:
            return self.bus.ask(calls, seconds)
        except (OSError, EOFError):  # the bus was restarted
            self.bus = self._connect()
            return self.bus.ask(calls, seconds)

    # -- finding the window -------------------------------------------------

    @staticmethod
    def _own() -> set[int]:
        shell = os.environ.get("SKYHOP_SHELL_PID", "")
        return {os.getpid(), os.getppid(), *([int(shell)] if shell.isdigit() else [])}

    def front(self) -> Window | None:
        """The window in front; None when that is one of Skyhop's own, which covers the rest. Its strip and pointer
        float over everything, and do not count."""
        own = self._own()
        window = next((w for w in self.screen.windows() if w.pid not in own or not w.floats), None)
        return None if window is None or window.pid in own else window

    def _find(self, window: Window) -> tuple[Ref, list[Ref]] | None:
        """The window's object on the bus, with its app's open menus."""
        apps = self._ask([(REGISTRY, ACCESSIBLE, "GetChildren", "", ())])[0]
        if not isinstance(apps, tuple):
            return None
        apps = [tuple(app) for app in apps[0]]
        pids = self._ask([((DBUS, "/org/freedesktop/DBus"), DBUS, "GetConnectionUnixProcessID", "s", (app[0],)) for app in apps])
        own, now = self._own(), time.monotonic()
        known = [(app, pid[0]) for app, pid in zip(apps, pids) if isinstance(pid, tuple) and pid[0] not in own
                 and self.sulking.get(app[0], 0) < now]
        by_pid = any(isinstance(pid, tuple) and pid[0] == window.pid for pid in pids)
        if by_pid:  # none of it when the app is being left alone
            same = [app for app, pid in known if pid == window.pid]
        else:  # a sandboxed app has another process id on the bus than on its window, one that owns no window at all
            others = self.screen.owners()
            same = [app for app, pid in known if pid not in others]
        children = self._ask([(app, ACCESSIBLE, "GetChildren", "", ()) for app in same])
        for app, answer in zip(same, children):
            if answer is NO_ANSWER:
                self.sulking[app[0]] = time.monotonic() + SULK_SECONDS
        tops = [tuple(ref) for answer in children if isinstance(answer, tuple) for ref in answer[0] if ref[1] != NOTHING]
        facts = self._facts(tops)
        name = {ref: answer[0][1] if isinstance(answer, tuple) else ""
                for ref, answer in zip(tops, self._ask([self._name(ref) for ref in tops]))}
        best, points = None, 0
        for ref in tops:
            role, states = facts[ref]
            titled = bool(window.title) and name[ref] == window.title
            plain = role == PLAIN and (titled or by_pid and _has(states, ACTIVE))
            if not (role in IN_FRONT or plain) or not _has(states, SHOWING):
                continue
            score = 4 * titled + 2 * _has(states, ACTIVE) + by_pid
            if score > points and (titled or by_pid):
                best, points = ref, score
        if best is None:
            return None
        menus = [ref for ref in tops if ref != best and ref[0] == best[0] and facts[ref][0] in TOPS and _has(facts[ref][1], SHOWING)]
        return best, menus

    # -- reading ------------------------------------------------------------

    @staticmethod
    def _name(ref: Ref) -> Call:
        return ref, PROPERTIES, "Get", "ss", (ACCESSIBLE, "Name")

    def _facts(self, refs: list[Ref], seconds: float = ANSWER_SECONDS) -> dict[Ref, tuple[int, tuple]]:
        """Each object's role and states; 0 and none for one that is gone."""
        answers = self._ask([(ref, ACCESSIBLE, method, "", ()) for ref in refs for method in ("GetRole", "GetState")], seconds)
        return {ref: (role[0], tuple(states[0])) if isinstance(role, tuple) and isinstance(states, tuple) else (0, ())
                for ref, role, states in zip(refs, answers[::2], answers[1::2])}

    def _extents(self, ref: Ref, space: int) -> Call:
        return ref, COMPONENT, "GetExtents", "u", (space,)

    @staticmethod
    def _raw(answer) -> Rect:
        if not isinstance(answer, tuple):
            return 0, 0, 0, 0
        x, y, w, h = answer[0]
        return x, y, x + w, y + h

    def read(self, screen: Rect, handle: Window | None = None) -> list[Element]:
        """The controls of the window in front."""
        return self.page(screen, handle).elements

    def page(self, screen: Rect, handle: Window | None = None) -> Page:
        """The same, with the plain text on the window and what is in its fields."""
        with self.lock:
            window = handle or self.front()
            found = self._find(window) if window else None
            if found is None:
                return Page()
            frame, menus = found
            if frame[0] not in self.woken:  # Chromium describes its pages once somebody asks for this; others don't mind
                self.woken.add(frame[0])
                self._ask([(frame, ACCESSIBLE, "GetAttributes", "", ())])
            place = self._place(frame, window)
            if place is None:
                return Page()
            popups = self.screen.popups(window.xid) if place.space else []
            self.can_focus, self.seen_in = [], window.xid
            tree, whole = self._tree([*menus, frame], place, screen, window, popups)
            read = elements.page(tree, 0, screen, _overlap(window.rect, screen), window.title)
            read.cut = read.cut or not whole
            read.items = [item for item in read.items
                          if isinstance(item, str) or not any(_inside(item.center, popup) for popup in popups)]
            if popups:  # what is open there is not in the list
                read.covered = 0.0
            return read

    def _place(self, frame: Ref, window: Window) -> _Place | None:
        """How the app's positions become pixels on the screenshot; None when that can't be told."""
        app = (frame[0], ROOT)
        toolkit, version, *answers = self._ask([
            (app, PROPERTIES, "Get", "ss", (APP, "ToolkitName")), (app, PROPERTIES, "Get", "ss", (APP, "Version")),
            self._extents(frame, 0), self._extents(frame, 1)])
        gtk4 = (isinstance(toolkit, tuple) and str(toolkit[0][1]).lower() == "gtk"
                and isinstance(version, tuple) and str(version[0][1]).startswith("4."))
        on_screen, in_window = self._raw(answers[0]), self._raw(answers[1])
        left, right, top, bottom = window.shadow
        inner = (window.rect[0] + left, window.rect[1] + top, window.rect[2] - right, window.rect[3] - bottom)
        width = in_window[2] - in_window[0] if gtk4 else on_screen[2] - on_screen[0]
        if width <= 0:
            return None
        # An app on a scaled desktop counts in its own, bigger units. A window frame makes a few pixels' difference,
        # and a GTK 3 app may count its shadow in.
        off, _, scale, box = min((abs((box[2] - box[0]) / width - s), n, s, box) for n, box in enumerate((inner, window.rect))
                                 for s in (1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0))
        if off >= 0.06:
            return None
        if gtk4:  # it does not know where its window is, and says 0, 0 for everything
            return _Place(1, scale, inner[0] - round(in_window[0] * scale), inner[1] - round(in_window[1] * scale))
        near = abs(on_screen[0] * scale - box[0]) < 60 and abs(on_screen[1] * scale - box[1]) < 90
        return _Place(0, scale, 0, 0) if near else None

    def _tree(self, tops: list[Ref], place: _Place, screen: Rect, window: Window, popups: list[Rect]) -> tuple[Node, bool]:
        """Walk down from `tops`, a level at a time, and say whether that got to the end. GTK 4 gives a wrong place
        for what is in `popups`."""
        until = time.monotonic() + READ_SECONDS
        root = Node(OTHER, "", "", True, False, 0, screen)
        level = [Item(ref, Node(OTHER, "", "", True, False, 0, (0, 0, 0, 0)), screen) for ref in tops]
        root.children = [item.node for item in level]
        seen, named, silent, budget = set(tops), [], [], NODES
        for _ in range(MAX_DEPTH):
            left = until - time.monotonic()
            if not level or left <= 0:
                break
            facts = self._facts([item.ref for item in level], left)
            shown = []
            for item in level:
                item.role, states = facts[item.ref]
                if not _has(states, SHOWING) or _has(states, DEFUNCT):
                    continue
                if _has(states, FOCUSABLE) or _has(states, FOCUSED) or _has(states, EDITABLE) or item.role == PASSWORD:
                    item.lines = _has(states, MULTI_LINE)
                    self.can_focus.append(item)
                combo = item.parent if item.parent is not None and item.parent.role == COMBO else None
                if item.role == PASSWORD:
                    (combo or item).node.password = True  # Qt calls a drop-down by what is typed in it
                    (combo or item).node.state = elements.state(focused=_has(states, FOCUSED))
                    continue
                kind, editable = ROLES.get(item.role, OTHER), _has(states, EDITABLE)
                if item.role in (TEXT, SECTION, SPIN) and editable:  # a number box is typed in as well
                    kind = FIELD
                item.typed = editable or item.role in (TEXT, 79)
                if combo is not None and item.typed:
                    combo.typed, combo.node.name = True, ""
                item.node.control_type, item.node.enabled = kind, _has(states, SENSITIVE)
                if kind in STATES:
                    item.node.state = elements.state(on=_has(states, CHECKED) if kind == CHECKBOX else None,
                                                     selected=kind != CHECKBOX and (_has(states, SELECTED) or _has(states, CHECKED)))
                elif item.typed:
                    item.node.state = elements.state(focused=_has(states, FOCUSED))
                shown.append(item)
            calls = [call for item in shown for call in (
                self._name(item.ref), self._extents(item.ref, place.space),
                (item.ref, PROPERTIES, "Get", "ss", (ACCESSIBLE, "ChildCount")))]
            answers = self._ask(calls, max(0.05, until - time.monotonic()))
            parents = []
            for item, name, extents, count in zip(shown, answers[::3], answers[1::3], answers[2::3]):
                raw = self._raw(extents)
                full = item.full = place.pixels(raw)
                node, text = item.node, " ".join(name[0][1].split()) if isinstance(name, tuple) else ""
                typed_in = item.typed
                node.name, node.rect = text, _overlap(full, item.clip)
                node.live = Live(item.ref, item.role, raw, text, place.space, window)
                if node.control_type:
                    named.append(item)
                elif item.role in WORDS and not typed_in and not (item.parent is not None and item.parent.typed):
                    node.text = text
                    if not text and node.rect != (0, 0, 0, 0):
                        silent.append(item)
                if text and (item.role in WORDS or node.control_type and item.role != COMBO) and not typed_in:
                    above = item.parent
                    while above is not None:
                        above.words.append(text)
                        above = above.parent
                clip = _overlap(full, item.clip) if item.role in CLIPS else item.clip
                combo = item.parent if item.parent is not None and item.parent.role == COMBO else None
                if combo is not None and not _touch(full, combo.full):  # Qt 5 describes the list while it is closed
                    clip = node.rect = (0, 0, 0, 0)
                if place.space and (item.role in TOPS or combo is not None and item.role in LISTS
                                    or not node.control_type and any(_same_size(full, popup) for popup in popups)):
                    clip = node.rect = (0, 0, 0, 0)
                n = count[0][1] if isinstance(count, tuple) else 0
                if n > 0 and clip != (0, 0, 0, 0) and not typed_in:
                    parents.append((item, clip, n, raw))
            level = []
            for item, clip, refs in self._below(parents, place, max(0.05, until - time.monotonic())):
                for ref in refs:
                    if budget <= 0:
                        break
                    if ref in seen or ref[1] == NOTHING:
                        continue
                    seen.add(ref)
                    budget -= 1
                    child = Item(ref, Node(OTHER, "", "", True, False, 0, (0, 0, 0, 0)), clip, parent=item)
                    item.node.children.append(child.node)
                    level.append(child)
        self._name_the_rest(named, max(0.05, until - time.monotonic()))
        fields = [item for item in named if item.typed and item.node.rect != (0, 0, 0, 0)]
        self._fill_in([*fields, *silent], max(0.05, until - time.monotonic()))
        return root, not level and budget > 0

    def _fill_in(self, items: list[Item], seconds: float) -> None:
        """What is in each field, and in a paragraph that only has it as text (Firefox). What is in a field can be the
        user's own words, so it goes to the model, as the picture would, and nowhere else."""
        texts = self._ask([(item.ref, TEXTS, "GetText", "ii", (0, MAX_WORDS + 1)) for item in items], seconds) if items else []
        for item, text in zip(items, texts):
            if not (isinstance(text, tuple) and text and isinstance(text[0], str)):
                continue
            words, node = text[0].replace("\ufffc", " "), item.node
            if not item.typed:
                node.text = words
            elif len(words) <= MAX_WORDS:  # of a longer one, it is not known which part shows
                node.state, node.whole = elements.state(words, focused="keyboard" in node.state), True

    def _below(self, parents: list, place: _Place, seconds: float) -> list[tuple[Item, Rect, list[Ref]]]:
        """The children of each parent. A very long list is asked what sits at each height instead."""
        calls, spans = [], []
        for item, clip, count, raw in parents:
            whole = count <= MANY or item.role not in LONG
            if whole:
                mine = [(item.ref, ACCESSIBLE, "GetChildren", "", ())]
            else:
                left, top, right, bottom = place.units(_overlap(place.pixels(raw), clip))
                x = left + min(30, (right - left) // 2)
                mine = [(item.ref, COMPONENT, "GetAccessibleAtPoint", "iiu", (x, y, place.space)) for y in range(top + 2, bottom, STEP)]
            spans.append((item, clip, len(calls), len(calls) + len(mine), whole))
            calls += mine
        answers = self._ask(calls, seconds)
        below = []
        for item, clip, start, end, all_of_them in spans:
            got = [answer[0] for answer in answers[start:end] if isinstance(answer, tuple)]
            refs = [ref for some in got for ref in some] if all_of_them else got
            below.append((item, clip, [tuple(ref) for ref in refs]))
        return below

    def _name_the_rest(self, items: list[Item], seconds: float) -> None:
        """A control without a name is called by the text in it, the label beside it, or the hint inside it."""
        rest = [item for item in items if not item.node.name and item.role != MENU]
        for item in rest:
            if item.words and not item.typed:
                item.node.name = " ".join(item.words[:6])
        rest = [item for item in rest if not item.node.name]
        answers = self._ask([(item.ref, ACCESSIBLE, "GetRelationSet", "", ()) for item in rest]
                            + [(item.ref, ACCESSIBLE, "GetAttributes", "", ()) for item in rest]
                            + [(item.ref, PROPERTIES, "Get", "ss", (ACCESSIBLE, "Description")) for item in rest], seconds)
        labels, hints, descriptions = (answers[n * len(rest):(n + 1) * len(rest)] for n in range(3))
        beside = [next((tuple(refs[0]) for kind, refs in answer[0] if kind == 2 and refs), None) if isinstance(answer, tuple) else None
                  for answer in labels]  # 2 is "labelled by"
        asked = [ref for ref in beside if ref]
        texts = dict(zip(asked, self._ask([self._name(ref) for ref in asked], seconds))) if asked else {}
        for item, ref, hint, description in zip(rest, beside, hints, descriptions):
            label = texts.get(ref)
            item.node.name = (
                (label[0][1] if isinstance(label, tuple) else "")
                or (hint[0].get("placeholder-text", "") if isinstance(hint, tuple) else "")
                or (description[0][1] if isinstance(description, tuple) else ""))

    # -- acting -------------------------------------------------------------

    def check(self, el: Element) -> None:
        """Raise Stale unless the control is still there, with the same name, where the list said, and in front: a
        press is a click, which goes to whatever is on top."""
        live: Live = el.live
        with self.lock:
            window = self.front()
            # GTK 4 counts from the window, and doesn't notice that it moved.
            if window is None or window.xid != live.window.xid or live.space and window.rect != live.window.rect:
                raise Stale()
            role, states, name, extents = self._ask([
                (live.ref, ACCESSIBLE, "GetRole", "", ()), (live.ref, ACCESSIBLE, "GetState", "", ()),
                self._name(live.ref), self._extents(live.ref, live.space)])
        if not all(isinstance(answer, tuple) for answer in (role, states, name, extents)):
            raise Stale()
        if (role[0] != live.role or not _has(states[0], SHOWING) or " ".join(name[0][1].split()) != live.name
                or self._raw(extents) != live.raw):
            raise Stale()

    def _usable(self, ref: Ref) -> None:
        role, states = self._facts([ref])[ref]
        if not role:
            raise Stale()
        if not _has(states, SENSITIVE):
            raise RuntimeError("the control is disabled right now")

    def focus(self, el: Element) -> bool:
        """Put the keyboard in the field; False when the app has no way to do that (GTK 4: click it then). Raises
        when it did not go there: typing would land somewhere else."""
        ref = el.live.ref
        with self.lock:
            self._usable(ref)
            if self._ask([(ref, COMPONENT, "GrabFocus", "", ())])[0] in (None, (False,)):
                return False
            until = time.monotonic() + FOCUS_SECONDS
            while not _has(self._facts([ref])[ref][1], FOCUSED):
                if time.monotonic() > until:
                    raise NoKeyboard()
                time.sleep(0.03)
        return True

    def has_keyboard(self, el: Element) -> bool:
        """Whether what is typed now goes to this field, soon after a click on it."""
        with self.lock:
            until = time.monotonic() + FOCUS_SECONDS
            while not _has(self._facts([el.live.ref])[el.live.ref][1], FOCUSED):
                if time.monotonic() > until:
                    return False
                time.sleep(0.03)
        return True

    def focused(self) -> tuple[str, str, bool]:
        """What has the keyboard now: its role, its name and whether it takes a password. The role is "" when it is
        nothing on the page that was read last."""
        with self.lock:
            window = self.front()
            if window is None or window.xid != self.seen_in:
                return "", "", False
            facts = self._facts([item.ref for item in self.can_focus])
        # The last one: a page and what is on it can both say that they have it.
        item = next((item for item in reversed(self.can_focus) if _has(facts[item.ref][1], FOCUSED)), None)
        if item is None:
            return "", "", False
        if item.role == PASSWORD:
            return "field", item.node.name, True
        kind = elements.ROLES.get(item.node.control_type, "other")
        return "area" if kind == "document" or kind == "field" and item.lines else kind, item.node.name, item.node.password

    def press(self, el: Element) -> None:
        """Always None: a click on its centre presses it. The bus can press too, but while a GTK 3 app shows a dialog
        opened that way it answers nothing, and a Qt check box changes without telling its app (both measured)."""
        with self.lock:
            self._usable(el.live.ref)


@dataclass
class _Place:
    """Turns an app's positions into pixels on the screenshot, and back."""

    space: int
    scale: float
    left: int
    top: int

    def pixels(self, raw: Rect) -> Rect:
        s = self.scale
        return (round(raw[0] * s) + self.left, round(raw[1] * s) + self.top,
                round(raw[2] * s) + self.left, round(raw[3] * s) + self.top)

    def units(self, rect: Rect) -> Rect:
        s = self.scale
        return (round((rect[0] - self.left) / s), round((rect[1] - self.top) / s),
                round((rect[2] - self.left) / s), round((rect[3] - self.top) / s))
