"""Key presses and typing on a Mac.

pyautogui leaves it to macOS which modifiers a key is pressed with, and after an arrow key macOS keeps adding "fn":
every shortcut after it, such as Cmd+V, then does nothing. Here each key says exactly what is held with it.
Text is sent as characters and not as keys, so it comes out right on every keyboard layout.
"""

from __future__ import annotations

import time

import Quartz

MODIFIERS = {
    "command": (0x37, Quartz.kCGEventFlagMaskCommand),
    "shift": (0x38, Quartz.kCGEventFlagMaskShift),
    "alt": (0x3A, Quartz.kCGEventFlagMaskAlternate),
    "ctrl": (0x3B, Quartz.kCGEventFlagMaskControl),
    "fn": (0x3F, Quartz.kCGEventFlagMaskSecondaryFn),
}
SIDES = {"shiftleft": "shift", "shiftright": "shift", "ctrlleft": "ctrl", "ctrlright": "ctrl", "altleft": "alt",
         "altright": "alt", "optionleft": "alt", "optionright": "alt", "win": "command", "winleft": "command", "winright": "command"}
_FN = Quartz.kCGEventFlagMaskSecondaryFn
# What a real keyboard says about these keys, too.
_OWN = {**{code: _FN | Quartz.kCGEventFlagMaskNumericPad for code in (0x7B, 0x7C, 0x7D, 0x7E)},  # arrows
        **{code: _FN for code in (0x73, 0x74, 0x75, 0x77, 0x79)},  # home, page up, forward delete, end, page down
        **{code: _FN for code in (0x7A, 0x78, 0x63, 0x76, 0x60, 0x61, 0x62, 0x64, 0x65, 0x6D, 0x67, 0x6F)}}  # F1 to F12
AFTER_KEY = 0.01  # seconds an app gets to see one key before the next
AFTER_LETTER = 0.002
BREATH = 0.02  # after so many letters, for apps that work on every one
LETTERS = 20


def _send(code: int, down: bool, flags: int, letter: str | None = None) -> None:
    event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
    Quartz.CGEventSetFlags(event, flags)
    if letter is not None:
        Quartz.CGEventKeyboardSetUnicodeString(event, len(letter.encode("utf-16-le")) // 2, letter)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def _code(key: str) -> tuple[int, int] | None:
    """The key's number, and what else it is pressed with: "?" and "+" need Shift."""
    from pyautogui import isShiftCharacter
    from pyautogui._pyautogui_osx import keyboardMapping, special_key_translate_table

    code = None if key in special_key_translate_table else keyboardMapping.get(key)
    if code is None:
        return None
    return code, _OWN.get(code, 0) | (MODIFIERS["shift"][1] if isShiftCharacter(key) else 0)


def press(keys: list[str]) -> bool:
    """Press these together, the modifiers first. False: not something this can press (play or pause, say)."""
    keys = [SIDES.get(k, k) for k in keys]
    held = [k for k in keys if k in MODIFIERS]
    codes = [_code(k) for k in keys if k not in MODIFIERS]
    if None in codes or not keys:
        return False
    flags = 0
    try:
        for k in held:
            flags |= MODIFIERS[k][1]
            _send(MODIFIERS[k][0], True, flags)
            time.sleep(AFTER_KEY)
        for code, more in codes:
            _send(code, True, flags | more)
            time.sleep(AFTER_KEY)
            _send(code, False, flags | more)
            time.sleep(AFTER_KEY)
    finally:  # nothing may stay held, whatever happens
        for k in reversed(held):
            flags &= ~MODIFIERS[k][1]
            _send(MODIFIERS[k][0], False, flags)
        if any(more & _FN for _, more in codes):  # macOS would add their "fn" to what the user presses next
            _send(MODIFIERS["fn"][0], False, 0)
    return True


def type_text(text: str) -> bool:
    for n, letter in enumerate(text.replace("\r\n", "\n"), 1):
        if letter in "\r\n\t":
            press(["tab" if letter == "\t" else "enter"])
            continue
        _send(0, True, 0, letter)
        _send(0, False, 0, letter)
        time.sleep(BREATH if n % LETTERS == 0 else AFTER_LETTER)
    return True
