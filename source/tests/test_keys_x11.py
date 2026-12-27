"""Typing on Linux looks each character up in the keyboard layout. Nothing here reaches a real keyboard."""

import sys
from types import SimpleNamespace

import pytest

from skyhop import keys_x11
from skyhop.keys_x11 import ALTGR, ENTER, SHIFT


class Keyboard:
    """A German keyboard, in part: character -> (key, place on it)."""

    KEYS = {ord("a"): (38, 0), ord("A"): (38, 1), ord("q"): (24, 0),
            0x6C6: (38, 2), ord("<"): (94, 0), ord(">"): (94, 1), ord("@"): (24, 4), ENTER: (36, 0),
            SHIFT: (50, 0), ALTGR: (108, 0)}

    def __init__(self):
        self.sent, self.broken, self.state = [], None, 0

    def screen(self): return SimpleNamespace(root=SimpleNamespace(query_pointer=lambda: SimpleNamespace(mask=self.state)))

    def keysym_to_keycodes(self, name): return [self.KEYS[name]] if name in self.KEYS else []
    def keysym_to_keycode(self, name): return self.KEYS.get(name, (0, 0))[0]
    def pending_events(self): return 0
    def sync(self): pass

    def xtest_fake_input(self, kind, key):
        if (kind, key) == self.broken:
            raise OSError
        self.sent.append(("+" if kind == 2 else "-") + str(key))


@pytest.fixture
def keyboard(monkeypatch):
    keyboard = Keyboard()
    monkeypatch.setattr(keys_x11, "_display", keyboard)
    monkeypatch.setattr(keys_x11.time, "sleep", lambda s: None)
    x = SimpleNamespace(X=SimpleNamespace(KeyPress=2, KeyRelease=3, MappingNotify=34))
    monkeypatch.setitem(sys.modules, "Xlib", x)
    named = SimpleNamespace(keyboardMapping={"ctrl": 37, "enter": 36, "print": 0})
    monkeypatch.setitem(sys.modules, "pyautogui", SimpleNamespace(_pyautogui_x11=named))
    monkeypatch.setitem(sys.modules, "pyautogui._pyautogui_x11", named)
    return keyboard


@pytest.mark.parametrize("letter, sent", [("<", ["+94", "-94"]), (">", ["+50", "+94", "-94", "-50"]), ("@", ["+108", "+24", "-24", "-108"]),
                                          ("\n", ["+36", "-36"])])
def test_each_character_is_pressed_the_way_this_layout_has_it(keyboard, letter, sent):
    assert keys_x11.type_text(letter) and keyboard.sent == sent


def test_nothing_is_typed_when_a_character_is_missing(keyboard):
    assert keys_x11.type_text("a€") is False and keyboard.sent == []


def test_shift_does_not_stay_held_when_typing_breaks_off(keyboard):
    keyboard.broken = (2, 38)
    with pytest.raises(OSError):
        keys_x11.type_text("A")
    assert keyboard.sent == ["+50", "-50"]


def test_caps_lock_does_not_turn_the_letters_round(keyboard):
    keyboard.state = keys_x11.CAPS_LOCK
    assert keys_x11.type_text("a<") and keyboard.sent == ["+50", "+38", "-38", "-50", "+94", "-94"]


def test_a_letter_only_the_other_layout_has_is_not_typed(keyboard):
    keyboard.state = 1 << 13
    assert keys_x11.type_text("a") is False and keyboard.sent == []


@pytest.mark.parametrize("keys, sent", [
    (["ctrl", "a"], ["+37", "+38", "-38", "-37"]),
    (["ctrl", ">"], ["+37", "+50", "+94", "-94", "-50", "-37"]),
    (["ctrl", "v"], ["+37", "+55", "-55", "-37"]),  # no v on this keyboard: where an American one has it
    (["enter"], ["+36", "-36"])])
def test_shortcuts(keyboard, keys, sent):
    assert keys_x11.press(keys) and keyboard.sent == sent


def test_a_shortcut_works_whatever_layout_is_on(keyboard):
    keyboard.state = 1 << 13
    assert keys_x11.press(["ctrl", "a"]) and keyboard.sent == ["+37", "+38", "-38", "-37"]


@pytest.mark.parametrize("key", ["print", "nonsense", "€"])
def test_a_key_this_keyboard_lacks_is_not_pressed(keyboard, key):
    assert keys_x11.press(["ctrl", key]) is False and keyboard.sent == []
