import re
import sys
from queue import Queue
from types import SimpleNamespace

import pytest
from PIL import Image

from skyhop import apps_seen, check, screen, wayland
from skyhop.monitor import InputMonitor
from skyhop.wayland import App, Area, Desktop, Keys, NotAllowed, PasswordsOpen, Pointer, match_screen, trigger

SCALED = Area((0, 0, 2880, 1620), (1920, 1080), (1440, 810))  # measured: GNOME at 133%, XWayland at 200%


class Portal:
    def __init__(self):
        self.calls = []

    def call(self, interface, method, signature, body, *rest, **more):
        self.calls.append((method, *body[2:]))
        return ()


def opened(area=SCALED):
    desktop = Desktop()
    desktop.portal, desktop.area, desktop.node = Portal(), area, 7
    return desktop


def test_a_point_is_counted_in_the_picture_s_pixels():
    assert SCALED.way(460, 360) == ((pytest.approx(306.67, abs=0.01), 240), (0, 0))


def test_beyond_what_the_portal_takes_the_pointer_goes_on_by_a_step():
    near, on = SCALED.way(2880 - 24, 1620 - 24)
    assert near == (1439, 809)
    # The desktop makes units of pixels: 1439 * 1440 / 1920, and the step is in units already.
    assert near[0] * 0.75 + on[0] == pytest.approx(1428) and near[1] * 0.75 + on[1] == pytest.approx(798)


def test_no_step_is_needed_where_the_desktop_counts_in_units():
    assert Area((0, 0, 2880, 1620), (1440, 810)).way(2860, 1600) == ((1430, 800), (0, 0))


def test_a_drag_goes_on_from_where_it_is():
    desktop = opened()
    desktop.move(2800, 1500)
    desktop.button(0x110, True)
    desktop.portal.calls.clear()
    desktop.move(2820, 1510)
    assert desktop.portal.calls == [("NotifyPointerMotion", 10, 5)]


def test_the_shared_screen_is_found_by_its_place():
    two = [(0, 0, 3840, 2160), (3840, 0, 7680, 2160)]
    assert match_screen((1920, 0), (1920, 1080), two).rect == two[1]
    with pytest.raises(NotAllowed):
        match_screen((10, 10), (300, 200), two)


def test_a_button_is_let_go_of_when_a_drag_fails():
    events = []
    desktop = SimpleNamespace(at=(0, 0), button=lambda code, down: events.append(down), move=lambda x, y: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        Pointer(desktop).dragTo(5, 5)
    assert events == [True, False]


@pytest.fixture
def keys(monkeypatch):
    sent = []
    desktop = SimpleNamespace(key=lambda code, down: sent.append((code, down)), paste=lambda text, press: sent.append(text) or True)
    monkeypatch.setattr(Keys, "_missing", staticmethod(lambda letters: {x for x in letters if not x.isascii() or x == "q"}))
    return Keys(desktop), sent


def test_text_the_keyboard_can_type_is_typed(keys):
    keyboard, sent = keys
    assert keyboard.type_text("a\r\n")
    assert sent == [(0x61, True), (0x61, False), (0xFF0D, True), (0xFF0D, False)]


def test_text_it_can_not_type_is_pasted_whole(keys):
    keyboard, sent = keys
    assert keyboard.type_text("aß") and sent == ["aß"]


def test_without_the_clipboard_nothing_is_typed_silently_wrong(keys):
    keyboard, sent = keys
    keyboard.to.paste = lambda text, press: False
    with pytest.raises(ValueError, match="ß"):
        keyboard.type_text("aß")
    assert sent == []


def test_a_shortcut_uses_the_key_s_place_when_the_layout_has_no_such_letter(keys):
    keyboard, sent = keys
    assert keyboard.press(["ctrl", "q"])
    assert sent == [(0xFFE3, True), (-16, True), (-16, False), (0xFFE3, False)]  # KEY_Q is 16
    assert not keyboard.press(["nosuchkey"])


def test_the_shortcut_as_the_portal_writes_it():
    assert trigger("<ctrl>+<alt>+<space>") == "CTRL+ALT+space"
    assert trigger("<cmd>+<shift>+<f5>") == "LOGO+SHIFT+F5"


def listing(monkeypatch, *apps):
    monkeypatch.setattr(wayland, "apps", lambda: list(apps))


def test_chrome_is_not_believed_about_being_in_front(monkeypatch):
    chrome, editor = App(1, "google chrome", True, True, True), App(2, "gedit", True, True)
    listing(monkeypatch, chrome, editor)
    assert wayland.front_app() == "gedit"
    listing(monkeypatch, chrome)
    assert wayland.front_app() == ""


@pytest.fixture
def processes(monkeypatch):
    names = {}
    monkeypatch.setattr(wayland.os, "listdir", lambda _: [str(pid) for pid in names])
    monkeypatch.setattr(wayland, "_comm", lambda pid: names.get(pid, ""))
    monkeypatch.setattr(wayland, "_x_owners", lambda: set())
    return names


def test_a_password_manager_counts_while_it_shows_a_window(monkeypatch, processes):
    processes[5] = "keepassxc"
    listing(monkeypatch, App(5, "keepassxc", True, False))
    assert wayland.passwords_showing(apps_seen.SECRETS)
    listing(monkeypatch, App(5, "keepassxc", False, False))
    assert not wayland.passwords_showing(apps_seen.SECRETS)


def test_one_that_says_nothing_counts_too(monkeypatch, processes):
    processes[5] = "1password"
    listing(monkeypatch)
    assert wayland.passwords_showing(apps_seen.SECRETS)
    monkeypatch.setattr(wayland, "_x_owners", lambda: {5})  # its windows can be placed, and painted over
    assert not wayland.passwords_showing(apps_seen.SECRETS)

    def broken():
        raise RuntimeError("no bus")

    monkeypatch.setattr(wayland, "apps", broken)
    assert wayland.passwords_showing(apps_seen.SECRETS)


def test_the_ai_gets_no_picture_with_a_password_manager_on_it(monkeypatch):
    monkeypatch.setattr(wayland, "running", lambda: True)
    monkeypatch.setattr(wayland, "desktop", lambda: SimpleNamespace(picture=lambda: (Image.new("RGB", (1920, 1080)), (0, 0, 2880, 1620))))
    monkeypatch.setattr(apps_seen, "windows", lambda: [])
    monkeypatch.setattr(wayland, "passwords_showing", lambda pattern: True)
    with pytest.raises(PasswordsOpen):
        screen.capture(1280, False)
    monkeypatch.setattr(wayland, "passwords_showing", lambda pattern: False)
    shot = screen.capture(1280, False)
    assert (shot.width, shot.to_screen(640, 360)) == (1280, (1440, 810))


def test_a_system_question_counts_wherever_it_is(monkeypatch):
    monkeypatch.setattr(wayland, "running", lambda: True)
    listing(monkeypatch, App(1, "xdg-desktop-portal-gnome", False, False))
    assert not apps_seen.prompt_at(1, 1)
    listing(monkeypatch, App(1, "xdg-desktop-portal-gnome", True, False))
    assert apps_seen.prompt_at(1, 1)


def test_the_reason_is_told_as_it_is():
    assert check.trouble(NotAllowed("Say yes")) == "Say yes"


def test_stopping_the_sharing_stops_skyhop_and_forgets_the_yes(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    wayland._save_token("abc")
    assert wayland._saved_token() == "abc"
    if sys.platform != "win32":  # which has no such modes
        assert wayland._token_file().stat().st_mode & 0o777 == 0o600
    desktop, ended, stopped = opened(), Queue(), []
    desktop.portal, desktop.ended, desktop.on_end = None, ended, lambda: stopped.append(True)
    ended.put("closed by the desktop")
    desktop._watch(ended)
    assert stopped and not desktop.is_open() and wayland._saved_token() == ""


def test_skyhop_s_own_esc_does_not_stop_it(monkeypatch):
    import time

    stops = []
    executor = SimpleNamespace(own_esc=time.monotonic(), last_pos=None, cursor=lambda: (0, 0), agent_is_busy=lambda: False)
    monitor = InputMonitor("<ctrl>+<alt>+<space>", executor, lambda: None, stops.append)
    monitor.arm()
    for _ in range(2):
        monitor._on_press(SimpleNamespace(name="esc"))
    assert not stops
    executor.own_esc = 0.0
    for _ in range(2):
        monitor._on_press(SimpleNamespace(name="esc"))
    assert stops


def test_a_pattern_of_passwords_is_the_shared_one():
    assert isinstance(apps_seen.SECRETS, re.Pattern) and apps_seen.SECRETS.search("com.bitwarden.desktop")


@pytest.fixture
def desktop_answers(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    state = SimpleNamespace(answer=0, asked=0, closed=0)

    class FakePortal:
        def version(self, _): return 1
        def session(self, _): return "/session"
        def listen(self, *_): pass
        def close(self): state.closed += 1

        def request(self, *_):
            state.asked += 1
            if state.answer is None:
                raise TimeoutError("BindShortcuts")
            return state.answer, {}

    monkeypatch.setattr(wayland, "Portal", FakePortal)
    return state


KEYS = "<ctrl>+<alt>+<space>"


@pytest.mark.parametrize("answer", [0, 1, None])
def test_the_shortcut_is_kept_only_after_a_yes(desktop_answers, answer):
    desktop_answers.answer = answer
    watcher = wayland.Watcher(KEYS, None, lambda: None, lambda: None, lambda: False)
    assert watcher.allow() is (answer == 0)
    assert wayland.shortcut_allowed(KEYS) is (answer == 0)
    assert not wayland.shortcut_allowed("<ctrl>+<alt>+s")  # another shortcut is another question
    assert desktop_answers.closed == (0 if answer == 0 else 1)
    watcher.stop()


def test_a_start_asks_nothing_that_was_not_allowed_before(desktop_answers, monkeypatch):
    started = []
    monkeypatch.setattr(wayland.threading, "Thread", lambda target, **_: SimpleNamespace(start=lambda: started.append(target.__name__)))
    watcher = wayland.Watcher(KEYS, None, lambda: None, lambda: None, lambda: False)
    watcher.start()
    assert started == ["_idle"]
    wayland._keep_shortcut(KEYS)
    watcher.start()
    assert started == ["_idle", "_idle", "allow"]


def test_the_question_in_setup_says_what_is_in_the_way(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    asked = []

    class Fake:
        shared = False
        def is_open(self): return self.shared
        def close(self): self.shared = False

        def open(self, parent):
            asked.append(parent)
            if len(asked) == 1:
                raise NotAllowed(wayland.SAID_NO)
            self.shared = True
            wayland._save_token("again")

    fake = Fake()
    monkeypatch.setattr(wayland, "desktop", lambda: fake)
    assert not wayland.allowed()
    assert "Press Allow again" in wayland.ask("x11:1f")
    assert not wayland.allowed()
    assert wayland.ask("x11:1f") == ""
    assert wayland.allowed() and not fake.shared  # remembered, and the screen is not shared until a task needs it
    assert asked == ["x11:1f", "x11:1f"]
