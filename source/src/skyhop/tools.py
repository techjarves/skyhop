"""The tools the model can call, and the code that runs them."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from skyhop import apps_seen, safety
from skyhop import elements as uia
from skyhop.screen import Screenshot, changed_share

log = logging.getLogger("skyhop.tools")

# A change this big (a menu, a dialog, a new page) is the screen reacting; a caret, a spinner or a few typed
# letters are smaller.
BIG_CHANGE = 0.005
QUIET = 0.15  # after a big change, the screen has settled once it holds this long
NO_CHANGE = 0.35  # with no big change by now, the action changed little: look
APP_START = 3.0  # an app can take this long to show a window
POLL = 0.03  # at least this long from one look to the next
STEADY = 0.6  # a page that says the same this long has arrived
READ_AGAIN = 0.15  # between two reads of the list while waiting
BRINGS_UP = {"press", "click", "double_click", "right_click", "drag", "press_keys", "type_text", "open", "scroll"}
TYPED_IN = uia.FIELDS | {"cell"}
CATCH_UP = 0.25  # how long the step before may take to show, before the next one is done
APPEARS = 4.0  # how long a control named for the next page may take to show


class Overlay(Protocol):
    """Draws on top of the screen. Coordinates are real screen pixels."""

    def point(self, x: int, y: int, label: str) -> None: ...
    def annotate(self, shape: str, geom: dict, text: str, color: str) -> None: ...
    def say(self, text: str) -> None: ...
    def clear(self) -> None: ...
    def pulse(self, x: int, y: int) -> None: ...
    def move(self, x: int, y: int) -> None: ...
    def style(self, background: str | None, color: str | None) -> None: ...


class NullOverlay:
    def point(self, x, y, label): pass
    def annotate(self, shape, geom, text, color): pass
    def say(self, text): pass
    def clear(self): pass
    def pulse(self, x, y): pass
    def move(self, x, y): pass
    def style(self, background, color): pass


@dataclass
class ToolResult:
    text: str
    acted: bool = False  # changed the screen, so the agent should look again
    screenshot: Screenshot | None = None
    ok: bool = True  # False when the action failed or was refused
    slow: bool = False  # the screen may take seconds to change, e.g. an app starting
    arrived: bool = False  # what the steps before were to bring up is there
    by_eye: bool = False  # it was aimed at a point, so the list can't tell what it did


def _fn(name: str, description: str, props: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": props, "required": required or []},
        },
    }


_X = {"type": "number", "description": "x in screenshot pixels"}
_Y = {"type": "number", "description": "y in screenshot pixels"}
_SENSITIVE = {
    "type": "boolean",
    "description": "true if this sends, posts, buys, deletes, submits or is otherwise hard to undo; the user reviews it first",
}
_REASON = {"type": "string", "description": "what this does, in a few words the user reads, e.g. Open the File menu"}
_CHANGE = {
    "before": {"type": "string", "description": "with sensitive, when a value changes: the value now, e.g. Fri 2:00 PM"},
    "after": {"type": "string", "description": "with sensitive, when a value changes: the new value"},
}

_NAME = {"type": "string", "description": "instead of `element`: the exact name of a control that is not in the newest list yet, "
                                          "because an earlier step of this turn brings it up"}

SCHEMAS: list[dict] = [
    _fn("click", "Left-click a point.", {"x": _X, "y": _Y, "sensitive": _SENSITIVE, "reason": _REASON, **_CHANGE}, ["x", "y"]),
    _fn("double_click", "Double-click a point.", {"x": _X, "y": _Y, "sensitive": _SENSITIVE, "reason": _REASON}, ["x", "y"]),
    _fn("right_click", "Right-click a point.", {"x": _X, "y": _Y, "reason": _REASON}, ["x", "y"]),
    _fn(
        "drag",
        "Drag with the left button from one point to another.",
        {"x": _X, "y": _Y, "x2": _X, "y2": _Y, "sensitive": _SENSITIVE, "reason": _REASON, **_CHANGE},
        ["x", "y", "x2", "y2"],
    ),
    _fn(
        "type_text",
        "Type text into the focused field, or into the listed field `element`.",
        {"text": {"type": "string"}, "element": {"type": "integer", "description": "a field's number in the list"},
         "name": _NAME,
         "sensitive": _SENSITIVE, "reason": _REASON},
        ["text"],
    ),
    _fn(
        "press_keys",
        "Press a key or a shortcut, e.g. ['enter'], ['ctrl','l'], ['mod','s'] (mod = cmd on macOS, ctrl elsewhere).",
        {"keys": {"type": "array", "items": {"type": "string"}}, "sensitive": _SENSITIVE, "reason": _REASON, **_CHANGE},
        ["keys"],
    ),
    _fn(
        "scroll",
        "Scroll at a point. Positive amount scrolls up, negative scrolls down (about 5 per page).",
        {"amount": {"type": "integer"}, "x": _X, "y": _Y},
        ["amount"],
    ),
    _fn(
        "press",
        "Press a control from the newest list by its number: a button, link, tab, menu item, checkbox or row. "
        "A field gets the keyboard focus.",
        {"element": {"type": "integer", "description": "the control's number in the list"}, "name": _NAME,
         "sensitive": _SENSITIVE, "reason": _REASON, **_CHANGE},
    ),
    _fn("open", "Open an app by its name (\"chrome\", \"word\"), a file path, or a web URL. To open an app, give its name, never a URL: a URL opens in the default browser.", {"target": {"type": "string"}}, ["target"]),
    _fn("wait", "Wait for the screen to update, e.g. a page load. It ends as soon as the page is ready; `seconds` is the longest it may take.",
        {"seconds": {"type": "number"}}, ["seconds"]),
    _fn("screenshot", "Look at the screen again without acting. You always get a picture.", {}),
    _fn(
        "point",
        "Show the user where something is with a pointer on screen, without clicking. Use it to teach.",
        {"x": _X, "y": _Y, "label": {"type": "string"}},
        ["x", "y"],
    ),
    _fn(
        "annotate",
        "Draw on the overlay: circle or box around a region, an arrow, or a text label.",
        {
            "shape": {"type": "string", "enum": ["circle", "box", "arrow", "text"]},
            "x": _X,
            "y": _Y,
            "w": {"type": "number", "description": "width (circle, box), in screenshot pixels"},
            "h": {"type": "number", "description": "height (circle, box), in screenshot pixels"},
            "x2": {"type": "number", "description": "arrow head x, in screenshot pixels"},
            "y2": {"type": "number", "description": "arrow head y, in screenshot pixels"},
            "text": {"type": "string"},
            "color": {"type": "string", "description": "CSS color, default #ff3b6b"},
        },
        ["shape", "x", "y"],
    ),
    _fn("say", "Show a short caption on screen for the user.", {"text": {"type": "string"}}, ["text"]),
    _fn("clear_annotations", "Remove everything drawn on the overlay.", {}),
    _fn(
        "style_captions",
        "Change how on-screen captions look when the user asks, e.g. a yellow background.",
        {
            "background": {"type": "string", "description": "CSS color, e.g. #ffd400 or 'navy'"},
            "color": {"type": "string", "description": "text CSS color"},
        },
    ),
]


def _relative(schemas: list[dict]) -> list[dict]:
    """The same tools for a model that gives positions from 0 to 1000 across the screenshot."""
    text = json.dumps(schemas).replace("in screenshot pixels", "from 0 to 1000 across the screenshot")
    return json.loads(text)


RELATIVE_SCHEMAS = _relative(SCHEMAS)
TOOL_NAMES = {s["function"]["name"] for s in SCHEMAS}


PRIVATE = "(A password manager is in front. The user keeps it private: it is black in pictures, and its contents are not listed.)"


class ToolBox:
    def __init__(
        self,
        executor,
        capture: Callable[[], Screenshot],
        overlay: Overlay | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        reader=None,  # elements.Reader: the controls on screen; None to work from pixels alone
        place: Callable[..., apps_seen.Place] = lambda reader=None, page=None: apps_seen.Place(),
        prompt_at: Callable[[int, int], bool] = lambda x, y: False,
        hide_secrets: Callable[[], bool] = lambda: True,
    ):
        self._place, self._prompt_at, self._hide_secrets = place, prompt_at, hide_secrets
        self.executor = executor
        self._capture = capture
        self.overlay = overlay or NullOverlay()
        self.sleep = sleep
        self.clock = clock
        self.reader = reader
        self.elements: list[uia.Element] = []  # the newest list the model was given
        self.page: uia.Page | None = None  # what the reader said last, with the plain text
        self.before: tuple[str, ...] = ()  # what the page said before the last action that can bring up another
        self.was: tuple = ()  # the same, with what was on, selected or typed
        self.known: set[str] = set()  # all that the page said, up to the last action
        self.moved = False  # something was done since the model got its newest list
        self.interrupted: Callable[[], bool] = lambda: False  # the user pressed Stop, or took the mouse
        self.last: Screenshot | None = None
        self.relative = False  # the model gives positions from 0 to 1000 instead of in screenshot pixels

    def schemas(self) -> list[dict]:
        schemas = RELATIVE_SCHEMAS if self.relative else SCHEMAS
        if self.reader is None:
            return [s for s in schemas if s["function"]["name"] != "press"]
        return schemas

    def where(self) -> apps_seen.Place:
        """The app in front and what has the keyboard, as it is now."""
        return self._place(self.reader, self.page)

    def prompt(self, args: dict) -> bool:
        """Whether the action lands on the system's own question for a permission or a password."""
        el = self.element(args)
        try:
            x, y = el.center if el is not None else self._pt(args)
        except (KeyError, TypeError, ValueError):
            return False
        return self._prompt_at(x, y)

    def called(self, name: str) -> "uia.Element | None":
        """The one listed control with exactly this name."""
        found = [el for el in self.elements if name and el.name == name]
        return found[0] if len(found) == 1 else None

    def near(self, el: "uia.Element | None" = None) -> str:
        """The words around a control: what its dialog says. Without one, the words of a small window."""
        items = self.page.items if self.page is not None else []
        if len(items) > safety.SMALL_PAGE:
            at = next((i for i, item in enumerate(items) if item is el), 0)
            items = items[max(0, at - safety.NEAR_ITEMS):at]
        said = [item if isinstance(item, str) else item.name for item in items if item is not el]
        return " ".join([self.page.title, *said]) if self.page is not None else ""

    def observe(self, shot: Screenshot) -> str:
        """Read what is on `shot` and return it as the list the model reads; "" when there is nothing."""
        self.elements, self.page = [], None
        if self._hide_secrets() and apps_seen.SECRETS.search(self.where().app):
            return PRIVATE
        if self.reader is None:
            return ""
        if not self.reads_pages:
            try:
                self.elements = self.reader.read(self._bounds(shot))
            except Exception:  # an app that won't answer: the screenshot alone still works
                log.warning("could not read the controls on screen", exc_info=True)
            return uia.lines(self.elements, shot, self.relative)
        page = self.page = self._read(shot)
        self.elements, self.before = page.elements, page.signature()
        self.known = set(self.before)
        listed = uia.lines(page.items, shot, self.relative)
        notes = [f'Window: "{page.title}"'] if page.title and listed else []
        if listed and page.nameless:
            notes.append(f"({page.nameless} controls have no name and are not listed.)")
        if listed and page.cut:
            notes.append("(There is more on screen than fits in this list.)")
        return "\n".join([*notes, listed]) if listed else ""

    @property
    def reads_pages(self) -> bool:
        """Whether the reader gives the text on a page too, so that a list can stand in for a picture."""
        return hasattr(self.reader, "page")

    @staticmethod
    def _bounds(shot: Screenshot) -> tuple[int, int, int, int]:
        return (shot.left, shot.top, shot.left + round(shot.width * shot.scale), shot.top + round(shot.height * shot.scale))

    def _read(self, shot: Screenshot) -> uia.Page:
        try:
            return self.reader.page(self._bounds(shot))
        except Exception:  # an app that won't answer: the screenshot alone still works
            log.warning("could not read the controls on screen", exc_info=True)
            return uia.Page()

    def new_turn(self) -> None:
        """The model has read the newest list; what it says next is about that one."""
        self.moved = False

    def find(self, name: str, roles: set[str] | None = None) -> int | None:
        """The number of the one control called `name`: on the newest list, or, once something was done in this
        turn, on the page that brings up. None when it does not come, or several have that name. The numbers the
        model knows stay as they are."""
        def named(elements: list[uia.Element]) -> list[uia.Element]:
            return [el for el in uia.called(name, elements) if roles is None or el.role in roles]

        listed = named(self.elements)
        if not self.moved:
            if len(listed) != 1 or self.page is not None and self.page.cut:
                return None
            return next(n for n, el in enumerate(self.elements, 1) if el is listed[0])
        until, spot, since = self.clock() + APPEARS, None, self.clock()
        said: tuple[str, ...] | None = None
        while not self.interrupted():
            page = self._read(self.last or self.look())
            now, found = self.clock(), named(page.elements)
            if page.signature() != said or len(found) != 1 or found[0].rect != spot:
                said, spot, since = page.signature(), found[0].rect if len(found) == 1 else None, now
            # One that the old page has too is the new page's only when the page changed, holds still, and the old
            # one is not there any more.
            elif not page.busy and not page.cut and now > since and (
                    not listed or said != self.before and now - since >= STEADY and not self._still(listed, found[0])):
                self.elements.append(found[0])
                return len(self.elements)
            if now >= until:
                break
            self.sleep(READ_AGAIN)
        return None

    def _still(self, old: list[uia.Element], found: uia.Element) -> bool:
        """Whether `found` is one of the `old` controls."""
        for el in old:
            if el.rect == found.rect:
                try:
                    self.reader.check(el)
                    return True
                except uia.Stale:
                    pass
        return False

    def reread(self) -> uia.Page | None:
        """What the page says now; the list the model has, and its numbers, stay. None when it can't be read."""
        if not self.reads_pages or self.page is None:
            return None
        return self._read(self.last or self.look())

    def loading(self) -> bool:
        return self._read(self.last or self.look()).busy

    def arrive(self, longest: float) -> bool:
        """Wait until the page says something it did not say before the last action and then holds still, or for
        `longest`; whether it did. Suggestions that close under a search field are a change, but not the page it brings."""
        start = since = self.clock()
        said: tuple[str, ...] | None = None
        while not self.interrupted():
            page = self._read(self.last or self.look())
            now = self.clock()
            if page.signature() != said:
                said, since = page.signature(), now
            elif set(said) - self.known and not page.busy and now - since >= STEADY:
                return True
            if now - start >= longest:
                return False
            self.sleep(min(READ_AGAIN, max(0.0, longest - (now - start))))
        return False

    def element(self, args: dict) -> uia.Element | None:
        """The listed control `args` names, if any."""
        try:
            n = int(args["element"])
        except (KeyError, TypeError, ValueError):
            return None
        return self.elements[n - 1] if 1 <= n <= len(self.elements) else None

    def under(self, args: dict) -> uia.Element | None:
        """The smallest listed button, menu item or link at the point `args` gives, if any; an open menu covers the rest."""
        try:
            x, y = self._pt(args)
        except (KeyError, TypeError, ValueError):
            return None
        hit = [el for el in self.elements if el.role in ("button", "menuitem", "link")
               and el.rect[0] <= x < el.rect[2] and el.rect[1] <= y < el.rect[3]]
        return min(hit, key=lambda el: (el.role != "menuitem", (el.rect[2] - el.rect[0]) * (el.rect[3] - el.rect[1])), default=None)

    def look(self) -> Screenshot:
        self.last = self._capture()
        return self.last

    def settle(self, longest: float, wait_for_change: float = NO_CHANGE) -> Screenshot:
        """Look once the screen has reacted to what was done: QUIET seconds after it stops changing,
        or after `wait_for_change` with no big change at all, and never later than `longest`."""
        before = self.last.image if self.last else None
        start = self.clock()
        changed_at = None
        while True:
            looked_at = self.clock()
            shot = self.look()
            now = self.clock()
            if before is not None and changed_share(before, shot.image) >= BIG_CHANGE:
                changed_at = now
            before = shot.image
            if changed_at is None:
                settled = now - start >= wait_for_change
            else:
                settled = now - changed_at >= QUIET
            if settled or now - start >= longest:
                return shot
            self.sleep(max(0.0, POLL - (now - looked_at)))  # a capture often takes longer than POLL by itself

    def show_target(self, args: dict) -> None:
        """Point at where an action would land, so the user sees it while deciding to allow it."""
        el = self.element(args)
        try:
            x, y = el.center if el is not None else self._pt(args)
        except (KeyError, TypeError, ValueError):  # no point, or not numbers: nothing to show
            return
        self.overlay.point(x, y, str(args.get("reason", "")))

    def place(self, args: dict) -> dict:
        """Where an action lands, as shares of the screen: {"x": 0..1, "y": 0..1}, or {} when it has no place."""
        el = self.element(args)
        try:
            x, y = el.center if el is not None else self._pt(args, "x2", "y2") if "x2" in args else self._pt(args)
        except (KeyError, TypeError, ValueError):
            return {}
        shot = self.last
        if shot is None:
            return {}
        across, down = (x - shot.left) / (shot.width * shot.scale), (y - shot.top) / (shot.height * shot.scale)
        return {"x": round(min(max(across, 0), 1), 4), "y": round(min(max(down, 0), 1), 4)}

    def _pt(self, args: dict, kx: str = "x", ky: str = "y") -> tuple[int, int]:
        if self.last is None:
            self.look()
        x, y = float(args[kx]), float(args[ky])
        if self.relative:
            x, y = x * self.last.width / 1000, y * self.last.height / 1000
        return self.last.to_screen(x, y)

    def _len(self, v, across: str) -> int:
        """A length on the screen; across is the screenshot side it is measured along: "width" or "height"."""
        v = float(v)
        if self.relative:
            v *= getattr(self.last, across) / 1000
        return round(v * self.last.scale)

    def call(self, name: str, args: dict) -> ToolResult:
        if name not in TOOL_NAMES:
            return ToolResult(f"Unknown tool {name!r}.", ok=False)
        ex, ov = self.executor, self.overlay
        if name in BRINGS_UP and self.reads_pages:
            # Also before the first action of a turn: the page may have changed while the model was thinking.
            page = self._read(self.last or self.look())
            if self.moved:  # what the last step does must not show late, and pass for what this one did
                late = self.clock() + CATCH_UP
                while uia.says(page) == self.was and self.clock() < late and not self.interrupted():
                    self.sleep(POLL)
                    page = self._read(self.last or self.look())
            self.before, self.was = page.signature(), uia.says(page)
            self.known |= set(self.before)
            self.moved = True
            if self.interrupted():  # reading takes a moment, and the user can press Stop in it
                return ToolResult("Not run: the user stopped the task or took over.", ok=False)

        if name in ("click", "double_click", "right_click"):
            x, y = self._pt(args)
            ov.pulse(x, y)
            if name == "click":
                ex.click(x, y)
            elif name == "double_click":
                ex.click(x, y, clicks=2)
            else:
                ex.click(x, y, button="right")
            return ToolResult(f"{name} at ({args['x']}, {args['y']}).", acted=True, by_eye=True)

        if name == "press":
            el = self.element(args)
            if el is None or self.reader is None:
                return ToolResult(f"There is no control #{args.get('element')} in the newest list.", ok=False)
            try:
                self.reader.check(el)
            except uia.Stale:
                return ToolResult(f"Not pressed: #{args['element']} changed since the list was made. "
                                  "Use the new list.", acted=True, ok=False)
            x, y = el.center
            ov.pulse(x, y)
            try:
                how = self.reader.press(el)
            except uia.Stale:  # it went away between the check and the press
                return ToolResult(f"Not pressed: #{args['element']} is gone. Use the new list.", acted=True, ok=False)
            if how is None:  # no pattern for it: click its centre
                ex.click(x, y)
                how = "click"
            return ToolResult(f"Pressed #{args['element']} {uia.describe(el)} ({how}).", acted=True)

        if name == "drag":
            x1, y1 = self._pt(args)
            x2, y2 = self._pt(args, "x2", "y2")
            ov.move(x1, y1)
            ex.drag(x1, y1, x2, y2)
            ov.move(x2, y2)
            return ToolResult("Dragged.", acted=True, by_eye=True)

        if name == "type_text":
            if "element" in args:
                el = self.element(args)
                if el is None or self.reader is None:
                    return ToolResult(f"There is no control #{args['element']} in the newest list.", ok=False)
                try:
                    self.reader.check(el)
                except uia.Stale:
                    return ToolResult(f"Not typed: #{args['element']} changed since the list was made. "
                                      "Use the new list.", acted=True, ok=False)
                if el.role not in TYPED_IN:  # a space typed at a button presses it, and a press is reviewed
                    return ToolResult(f"Not typed: #{args['element']} is a {el.role}, not a field.", ok=False)
                ov.move(*el.center)
                try:
                    if self.reader.focus(el) is False:  # it can only be clicked
                        ex.click(*el.center)
                except uia.NoKeyboard:  # some fields take it only from a click
                    ex.click(*el.center)
                    if not self.reader.has_keyboard(el):
                        raise
                except uia.Stale:
                    return ToolResult(f"Not typed: #{args['element']} is gone. Use the new list.", acted=True, ok=False)
            ex.type_text(str(args["text"]))
            return ToolResult(f"Typed {len(str(args['text']))} characters.", acted=True)

        if name == "press_keys":
            keys = [str(k) for k in args["keys"]]
            ex.press(keys)
            return ToolResult(f"Pressed {'+'.join(keys)}.", acted=True)

        if name == "scroll":
            if "x" in args and "y" in args:
                x, y = self._pt(args)
                ov.move(x, y)
                ex.scroll(int(args["amount"]), x, y)
            else:
                ex.scroll(int(args["amount"]))
            return ToolResult("Scrolled.", acted=True)

        if name == "open":
            ex.open(str(args["target"]))
            return ToolResult(f"Opened {args['target']}.", acted=True, slow=True)

        if name == "wait":
            longest = min(max(float(args.get("seconds", 1)), 0), 10)
            arrived = False
            if self.reads_pages:
                arrived = self.arrive(longest)
            else:
                self.sleep(longest)
            return ToolResult("Waited.", acted=True, arrived=arrived)

        if name == "screenshot":
            return ToolResult("Here is the screen.", screenshot=self.look())

        if name == "point":
            x, y = self._pt(args)
            ov.point(x, y, str(args.get("label", "")))
            return ToolResult("Pointer shown.")

        if name == "annotate":
            x, y = self._pt(args)
            geom = {"x": x, "y": y}
            if "w" in args:
                geom["w"] = self._len(args["w"], "width")
            if "h" in args:
                geom["h"] = self._len(args["h"], "height")
            if "x2" in args and "y2" in args:
                geom["x2"], geom["y2"] = self._pt(args, "x2", "y2")
            ov.annotate(str(args["shape"]), geom, str(args.get("text", "")), str(args.get("color", "#ff3b6b")))
            return ToolResult("Drawn.")

        if name == "say":
            ov.say(str(args["text"]))
            return ToolResult("Shown.")

        if name == "clear_annotations":
            ov.clear()
            return ToolResult("Cleared.")

        if name == "style_captions":
            ov.style(args.get("background"), args.get("color"))
            return ToolResult("Caption style updated.")

        return ToolResult(f"Unhandled tool {name!r}.")
