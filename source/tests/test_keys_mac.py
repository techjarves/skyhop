"""Keys on a Mac say exactly what is held with them. Nothing here reaches the real keyboard."""

import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("Mac only", allow_module_level=True)

from skyhop import keys_mac
from skyhop.actions import Executor

COMMAND, SHIFT, FN = (keys_mac.MODIFIERS[k][1] for k in ("command", "shift", "fn"))


@pytest.fixture
def sent(monkeypatch):
    events = []
    monkeypatch.setattr(keys_mac, "_send", lambda code, down, flags, letter=None: events.append((code, down, flags, letter)))
    monkeypatch.setattr(keys_mac.time, "sleep", lambda s: None)
    return events


def test_a_shortcut_holds_only_its_own_modifiers(sent):
    assert keys_mac.press(["command", "v"])
    assert sent == [(0x37, True, COMMAND, None), (0x09, True, COMMAND, None), (0x09, False, COMMAND, None), (0x37, False, 0, None)]


def test_fn_does_not_stay_after_an_arrow(sent):
    keys_mac.press(["shift", "left"])
    assert sent[1][2] & FN and sent[1][2] & SHIFT
    assert sent[-1] == (keys_mac.MODIFIERS["fn"][0], False, 0, None)


def test_nothing_stays_held_when_a_press_breaks_off(monkeypatch):
    held = set()

    def send(code, down, flags, letter=None):
        if code == 0x09:
            raise RuntimeError
        (held.add if down else held.discard)(code)
    monkeypatch.setattr(keys_mac, "_send", send)
    with pytest.raises(RuntimeError):
        keys_mac.press(["command", "shift", "v"])
    assert not held


def test_a_sign_that_needs_shift_gets_it(sent):
    keys_mac.press(["command", "+"])
    assert sent[1] == (0x18, True, COMMAND | SHIFT, None)


def test_media_keys_are_left_to_pyautogui(sent):
    assert not keys_mac.press(["playpause"]) and not keys_mac.press(["command", "nonsense"]) and not sent


def test_text_goes_as_characters_and_lines_as_enter(sent, monkeypatch):
    executor = Executor()
    monkeypatch.setattr(executor, "_gui", lambda: None)
    executor.type_text("é👍\nb")
    assert [e[3] for e in sent if e[1]] == ["é", "👍", None, "b"]
    assert sent[4][0] == 0x24  # Enter


def test_the_executor_presses_keys_by_their_other_names(sent, monkeypatch):
    executor = Executor()
    monkeypatch.setattr(executor, "_gui", lambda: None)
    executor.press(["mod", "Page_Down"])
    assert (0x79, True, COMMAND | FN, None) in sent
