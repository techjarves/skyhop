"""Keys on Linux (X11).

pyautogui holds Shift for every sign that needs it on an American keyboard, whatever the layout: "<" came out as ">",
because most keyboards have a key of its own for it. It also remembers the layout from when it was loaded. Here each
character is looked up in the layout in use, for typing and for shortcuts.
"""

from __future__ import annotations

import time

SHIFT, ALTGR = 0xFFE1, 0xFE03  # the names X gives the keys
ENTER, TAB = 0xFF0D, 0xFF09
# Where on its key a character is -> what is held for it. X lists a second layout's characters after the first one's.
HOLDING = ({0: (), 1: (SHIFT,), 4: (ALTGR,), 5: (ALTGR, SHIFT)}, {2: (), 3: (SHIFT,), 6: (ALTGR,), 7: (ALTGR, SHIFT)})
CAPS_LOCK = 2  # its bit in the keyboard's state; the layout in use is in bits 13 and 14
# A shortcut's letter on a keyboard that has none, a Russian one say, is the key where an American keyboard has it.
AMERICAN = {letter: first + n for first, row in ((24, "qwertyuiop"), (38, "asdfghjkl"), (52, "zxcvbnm"))
            for n, letter in enumerate(row)}
AFTER_LETTER = 0.004

_display = None


def _open():
    global _display
    if _display is None:
        from Xlib.display import Display

        _display = Display()
    return _display


def _name(letter: str) -> int:
    """X's name for a character."""
    if letter in "\r\n":
        return ENTER
    if letter == "\t":
        return TAB
    code = ord(letter)
    return code if 0x20 <= code <= 0x7E or 0xA0 <= code <= 0xFF else 0x1000000 + code


def _ready():
    """The keyboard as it is now: the connection to X, the layout in use and whether Caps Lock is on."""
    from Xlib import X

    display = _open()
    display.sync()
    while display.pending_events():  # Xlib only learns of a changed layout from its events
        event = display.next_event()
        if event.type == X.MappingNotify:
            display.refresh_keyboard_mapping(event)
    state = display.screen().root.query_pointer().mask
    return display, state >> 13 & 3, bool(state & CAPS_LOCK)


def _keys(display, layout: int, caps: bool, letter: str) -> tuple[int, ...] | None:
    """The keys to press for it, the last one for the character itself; None when the layout has none."""
    if layout >= len(HOLDING):  # a third or fourth layout, which X does not list this way
        return None
    other = letter.swapcase()
    if caps and len(other) == 1 and other != letter:  # Caps Lock turns the letters round
        flipped = _keys(display, layout, False, other)
        if flipped is not None:
            return flipped
    for code, place in display.keysym_to_keycodes(_name(letter)):
        if place in HOLDING[layout]:
            held = tuple(display.keysym_to_keycode(k) for k in HOLDING[layout][place])
            if all(held):
                return (*held, code)
    return None


def _send(display, keys: tuple[int, ...]) -> None:
    from Xlib import X

    down = []
    try:
        for key in keys:
            display.xtest_fake_input(X.KeyPress, key)
            down.append(key)
    finally:  # nothing may stay held, whatever happens
        for key in reversed(down):
            display.xtest_fake_input(X.KeyRelease, key)
        display.sync()


def type_text(text: str) -> bool:
    """False, with nothing typed, when the keyboard in use can't type all of it."""
    text = text.replace("\r\n", "\n")
    display, layout, caps = _ready()
    plan = {letter: _keys(display, layout, caps, letter) for letter in set(text)}
    if None in plan.values():
        return False
    for letter in text:
        _send(display, plan[letter])
        time.sleep(AFTER_LETTER)
    return True


def press(keys: list[str]) -> bool:
    """Press a key or a shortcut, by pyautogui's names. False, with nothing pressed, when this keyboard has no such key."""
    from pyautogui._pyautogui_x11 import keyboardMapping as named

    display, layout, _ = _ready()
    codes: list[int] = []
    for key in keys:
        if len(key) > 1:
            found = (named.get(key),)
        else:
            found = _keys(display, layout, False, key) or (display.keysym_to_keycode(_name(key)) or AMERICAN.get(key),)
        if not all(found):
            return False
        codes += [code for code in found if code not in codes]
    _send(display, tuple(codes))
    return True
