"""The Linux reader against a stand-in for the accessibility bus, so these run on every system."""

import os

import pytest

from skyhop import apps_seen
from skyhop.elements import Stale
from skyhop.elements_linux import ACTIVE, EDITABLE, FOCUSABLE, FOCUSED, MULTI_LINE, NO_ANSWER, ROOT, SENSITIVE, SHOWING, Reader, Window

SCREEN = (0, 0, 1000, 800)
APP = 4242
FRAME, BUTTON, LABEL, TEXT, PASSWORD, LIST, ITEM, COMBO, MENU, MENU_ITEM, SCROLL = 23, 43, 29, 61, 40, 31, 32, 11, 33, 35, 49


class Thing:
    def __init__(self, role, name="", rect=(10, 10, 100, 20), children=(), states=(SENSITIVE, SHOWING), **more):
        self.role, self.name, self.rect, self.children, self.states = role, name, rect, list(children), set(states)
        self.label, self.hint, self.typed = more.get("label"), more.get("hint"), more.get("typed", "")
        self.focusable = more.get("focusable", True)


class FakeBus:
    """Answers like an app does; every object is found by the path it was given."""

    def __init__(self, *tops, pid=APP, in_window=False):
        self.tops, self.pid, self.in_window, self.things, self.rounds, self.dead = tops, pid, in_window, {}, 0, False

    def ref(self, thing):
        path = f"/{id(thing)}"
        self.things[path] = thing
        return ":1.7", path

    def ask(self, calls, seconds):
        self.rounds += 1
        return [self.answer(*call) for call in calls]

    def answer(self, ref, interface, method, signature, body):
        name, path = ref
        if name == "org.a11y.atspi.Registry":
            return ([(":1.7", ROOT)],)
        if method == "GetConnectionUnixProcessID":
            return (self.pid,)
        if self.dead:
            return NO_ANSWER
        if body[:1] == ("org.a11y.atspi.Application",):
            return (("s", {"ToolkitName": "GTK", "Version": "4.14.5" if self.in_window else "3.24"}[body[1]]),)
        if path == ROOT:
            return ([self.ref(top) for top in self.tops],)
        thing = self.things[path]
        if thing.name == "gone":
            return None
        if method == "GetRole":
            return (thing.role,)
        if method == "GetState":
            bits = sum(1 << bit for bit in thing.states)
            return ([bits & 0xFFFFFFFF, bits >> 32],)
        if method == "GetExtents":
            x, y, w, h = thing.rect
            return ((0, 0, w, h) if self.in_window and body == (0,) else (x, y, w, h),)
        if method == "GetChildren":
            return ([self.ref(child) for child in thing.children],)
        if method == "GetAccessibleAtPoint":
            x, y = body[:2]
            hit = next((c for c in thing.children if c.rect[1] <= y < c.rect[1] + c.rect[3]), None)
            return (self.ref(hit) if hit else ("", "/org/a11y/atspi/null"),)
        if method == "GetRelationSet":
            return ([(2, [self.ref(thing.label)])] if thing.label else [],)
        if method == "GetAttributes":
            return ({"placeholder-text": thing.hint} if thing.hint else {},)
        if method == "GetText":
            return (getattr(thing, "typed", ""),)
        if method == "GrabFocus":
            if thing.focusable:
                thing.states.add(FOCUSED)
            return (True,) if thing.focusable is not None else None
        return (("s", {"Name": thing.name, "Description": "", "ChildCount": len(thing.children)}[body[1]]),)


class FakeScreen:
    def __init__(self, *windows):
        self.list, self.popped = list(windows), []

    def windows(self):
        return iter(self.list)

    def owners(self):
        return {w.pid for w in self.list}

    def popups(self, xid):
        return self.popped


def frame(*children, rect=(0, 0, 1000, 800), name="Main"):
    return Thing(FRAME, name, rect, children, (SENSITIVE, SHOWING, ACTIVE))


def reader(*tops, window=None, **more):
    return Reader(FakeBus(*tops, **more), FakeScreen(window or Window(APP, "Main", (0, 0, 1000, 800))))


def listed(r):
    return [(e.role, e.name) for e in r.read(SCREEN)]


def test_lists_controls_with_the_names_people_see():
    r = reader(frame(
        Thing(BUTTON, "Save"), Thing(BUTTON, "Off", states=(SHOWING,)),
        Thing(BUTTON, children=[Thing(LABEL, "Share")]),
        Thing(TEXT, states=(SENSITIVE, SHOWING, EDITABLE), label=Thing(LABEL, "Full name")),
        Thing(TEXT, states=(SENSITIVE, SHOWING, EDITABLE), hint="City"),
        Thing(TEXT, "Just reading"), Thing(LABEL, "Just text"), Thing(BUTTON, "Hidden", states=(SENSITIVE,)),
    ))
    assert listed(r) == [("button", "Save"), ("button", "Off"), ("button", "Share"), ("field", "Full name"), ("field", "City")]
    assert [e.name for e in r.read(SCREEN) if not e.enabled] == ["Off"]


def test_never_lists_a_password_field_or_anything_in_one():
    r = reader(frame(Thing(PASSWORD, "Passcode", children=[Thing(BUTTON, "Reveal")]), Thing(BUTTON, "OK")))
    assert listed(r) == [("button", "OK")]


def test_what_the_user_typed_is_never_a_name():
    typed = Thing(TEXT, states=(SENSITIVE, SHOWING, EDITABLE), children=[Thing(LABEL, "my secret plan")])
    assert listed(reader(frame(Thing(ITEM, children=[typed, Thing(LABEL, "Row 1")])))) == [("row", "Row 1"), ("field", "")]


def test_leaves_out_what_is_scrolled_away_and_aims_at_the_part_that_shows():
    scroll = Thing(SCROLL, rect=(0, 100, 200, 100), children=[
        Thing(BUTTON, "Above", (0, 0, 50, 20)), Thing(BUTTON, "Half", (0, 180, 50, 40)), Thing(BUTTON, "Below", (0, 500, 50, 20))])
    found = reader(frame(scroll)).read(SCREEN)
    assert [e.name for e in found] == ["Half"] and found[0].center == (25, 190)


def test_a_very_long_list_is_asked_only_what_it_shows():
    rows = [Thing(ITEM, f"File {n}", (0, 100 + 20 * n, 300, 20)) for n in range(5000)]
    r = reader(frame(Thing(SCROLL, rect=(0, 100, 300, 100), children=[Thing(LIST, rect=(0, 100, 300, 100000), children=rows)])))
    assert listed(r) == [("row", f"File {n}") for n in range(5)]


def test_the_list_of_a_closed_drop_down_stays_out():
    items = Thing(LIST, rect=(0, 0, 300, 50), children=[Thing(ITEM, "Red", (0, 0, 300, 25))])
    combo = Thing(COMBO, "Colour", (400, 300, 100, 20), [items])
    r = reader(frame(combo))
    assert listed(r) == [("combobox", "Colour")]
    items.rect, items.children[0].rect = (400, 320, 100, 50), (400, 320, 100, 25)
    assert listed(r) == [("combobox", "Colour"), ("row", "Red")]


def test_an_open_menu_of_its_own_window_comes_first():
    menu = Thing(69, rect=(50, 50, 100, 100), children=[Thing(MENU, rect=(50, 50, 100, 100), children=[Thing(MENU_ITEM, "Copy")])])
    assert listed(reader(frame(Thing(BUTTON, "Save")), menu)) == [("menuitem", "Copy"), ("button", "Save")]


def test_positions_on_a_scaled_desktop_become_pixels():
    window = Window(APP, "Main", (200, 100, 1000, 700))
    r = reader(frame(Thing(BUTTON, "Save", (150, 80, 50, 20)), rect=(100, 50, 400, 300)), window=window)
    assert r.read(SCREEN)[0].rect == (300, 160, 400, 200)


def test_gtk4_positions_count_from_the_window_without_its_shadow():
    window = Window(APP, "Main", (90, 80, 710, 530), (10, 10, 20, 30))
    r = reader(frame(Thing(BUTTON, "Save", (5, 6, 50, 20)), rect=(0, 0, 600, 400)), window=window, in_window=True)
    el = r.read(SCREEN)[0]
    assert el.rect == (105, 106, 155, 126)
    r.check(el)
    r.screen.list[0] = Window(APP, "Main", (300, 80, 920, 530), (10, 10, 20, 30))
    with pytest.raises(Stale):  # the app itself does not notice that it was moved
        r.check(el)


def test_gtk4_leaves_out_what_pops_up_and_what_that_covers():
    popover = Thing(39, rect=(10, 10, 120, 90), children=[Thing(BUTTON, "One", (15, 15, 100, 20))])  # a wrong place
    covered, free = Thing(BUTTON, "Covered", (300, 300, 50, 20)), Thing(BUTTON, "Save", (600, 600, 50, 20))
    r = reader(frame(popover, covered, free), in_window=True)
    r.screen.popped = [(280, 280, 400, 370)]
    assert listed(r) == [("button", "Save")]
    r.screen.popped = [(280, 330, 330, 350)]  # a tooltip, as big as the buttons
    assert {("button", "Covered"), ("button", "Save")} <= set(listed(r))


def test_a_control_behind_another_window_is_stale():
    r = reader(frame(Thing(BUTTON, "Save")))
    el = r.read(SCREEN)[0]
    r.screen.list.insert(0, Window(6, "Other", (0, 0, 500, 500), xid=9))
    with pytest.raises(Stale):
        r.check(el)


def test_a_shadow_does_not_change_the_scale():
    window = Window(APP, "Main", (100, 100, 904, 700), (52, 52, 46, 58))
    r = reader(frame(Thing(BUTTON, "Save", (100, 100, 50, 20)), rect=(50, 50, 402, 300)), window=window)
    assert r.read(SCREEN)[0].rect == (200, 200, 300, 240)


def test_an_editable_drop_down_is_not_called_by_what_is_typed_in_it():
    def combo(role):
        return Thing(COMBO, "typed words", label=Thing(LABEL, "City"),
                     children=[Thing(role, states=(SENSITIVE, SHOWING, EDITABLE)),
                               Thing(LIST, rect=(500, 500, 100, 50), children=[Thing(ITEM, "Paris", (500, 500, 50, 20))])])

    assert listed(reader(frame(combo(TEXT)))) == [("combobox", "City"), ("field", "")]
    assert listed(reader(frame(combo(PASSWORD), Thing(BUTTON, "OK")))) == [("button", "OK")]
    assert ("row", "typed words") not in listed(reader(frame(Thing(ITEM, children=[combo(TEXT)]))))


def test_a_search_box_on_a_page_keeps_its_label():
    box = Thing(COMBO, "Search the shop", states=(SENSITIVE, SHOWING, EDITABLE), children=[Thing(LABEL, "my secret plan")])
    assert listed(reader(frame(box))) == [("combobox", "Search the shop")]


def test_a_text_editor_on_a_page_is_one_field():
    editor = Thing(85, states=(SENSITIVE, SHOWING, EDITABLE), label=Thing(LABEL, "Body"), children=[
        Thing(88, "my secret plan", states=(SENSITIVE, SHOWING, EDITABLE))])
    assert listed(reader(frame(editor))) == [("field", "Body")]


def test_a_page_with_hundreds_of_parts_is_read_whole():
    parts = [Thing(BUTTON, f"B{n}", (400, 100 + n, 50, 20)) for n in range(400)]
    assert ("button", "B399") in [(e.role, e.name) for e in reader(frame(Thing(95, rect=(0, 0, 1000, 800), children=parts[-100:] + [
        Thing(LABEL, "x", (0, 0, 9, 9)) for _ in range(300)]))).read(SCREEN)]


def test_a_bare_qt_window_is_found_by_its_title():
    bare = Thing(20, "Main", (0, 0, 1000, 800), [Thing(BUTTON, "Save")])
    assert listed(reader(bare)) == [("button", "Save")]
    bare.name = "Tip"
    assert listed(reader(bare)) == []
    bare.states.add(ACTIVE)  # Qt can add the app's name to the title of the window only
    assert listed(reader(bare)) == [("button", "Save")]


def test_no_list_when_the_window_and_the_app_disagree_about_its_size():
    assert listed(reader(frame(Thing(BUTTON, "Save"), rect=(0, 0, 370, 800)))) == []


def test_no_list_when_the_app_does_not_know_where_its_window_is():
    window = Window(APP, "Main", (300, 200, 1300, 1000))
    assert listed(reader(frame(Thing(BUTTON, "Save")), window=window)) == []


def test_never_the_list_of_a_hidden_window_with_the_same_title():
    r = reader(frame(Thing(BUTTON, "Save")), pid=9)
    r.screen.list.append(Window(9, "Main", (0, 0, 1000, 800)))
    assert listed(r) == []


def test_a_sandboxed_app_is_found_by_the_title_of_its_window():
    assert listed(reader(frame(Thing(BUTTON, "Save")), pid=9)) == [("button", "Save")]
    assert listed(reader(frame(Thing(BUTTON, "Save"), name="Other"), pid=9)) == []


def test_the_front_window_is_never_skyhops_own(monkeypatch):
    monkeypatch.setenv("SKYHOP_SHELL_PID", "77")
    strip, home, app = (Window(77, "", (0, 0, 9, 9), floats=True), Window(77, "", (0, 0, 9, 9)), Window(6, "", (0, 0, 9, 9)))
    assert Reader(FakeBus(), FakeScreen(strip, app, home)).front() is app
    assert Reader(FakeBus(), FakeScreen(strip, home, app)).front() is None  # it covers what is behind it


@pytest.mark.parametrize("change", [{"name": "Delete"}, {"role": 88}, {"name": "gone"}, {"rect": (300, 300, 100, 20)},
                                    {"states": {SENSITIVE}}])
def test_a_control_that_changed_since_the_list_is_stale(change):
    send = Thing(BUTTON, "Send")
    r = reader(frame(send))
    el = r.read(SCREEN)[0]
    r.check(el)
    vars(send).update(change)
    with pytest.raises(Stale):
        r.check(el)


def test_pressing_is_a_click_and_never_on_a_disabled_control():
    off = Thing(BUTTON, "Off", states=(SHOWING,))
    r = reader(frame(Thing(BUTTON, "Save"), off))
    save, el = r.read(SCREEN)
    assert r.press(save) is None
    with pytest.raises(RuntimeError):
        r.press(el)


def test_typing_needs_the_field_to_take_the_keyboard():
    fields = [Thing(TEXT, name, states=(SENSITIVE, SHOWING, EDITABLE), focusable=can)
              for name, can in (("To", True), ("Locked", False), ("GTK 4", None))]
    r = reader(frame(*fields))
    to, locked, gtk4 = r.read(SCREEN)
    assert r.focus(to) is True
    with pytest.raises(RuntimeError):
        r.focus(locked)
    assert r.focus(gtk4) is False  # it has to be clicked


def test_an_app_that_does_not_answer_is_left_alone_for_a_while():
    r = reader(frame(Thing(BUTTON, "Save")))
    r.bus.dead = True
    assert listed(r) == []
    r.bus.dead = False
    assert listed(r) == []


def test_the_place_of_the_keyboard_is_asked_and_not_remembered(monkeypatch):
    """Enter in a search box is harmless and in a chat it sends: the page read before the last action may not decide."""
    search = Thing(TEXT, "Search", states=(SENSITIVE, SHOWING, EDITABLE, FOCUSABLE, FOCUSED))
    message = Thing(TEXT, "Message", (10, 40, 100, 20), states=(SENSITIVE, SHOWING, EDITABLE, FOCUSABLE, MULTI_LINE))
    secret = Thing(PASSWORD, "Password", (10, 70, 100, 20))
    r = reader(frame(search, message, secret))
    page = r.page(SCREEN)
    monkeypatch.setattr(apps_seen.sys, "platform", "linux")
    monkeypatch.setattr(apps_seen, "front", lambda reader=None: "chat")
    where = lambda: apps_seen.place(r, page)  # noqa: E731
    assert where() == apps_seen.Place("chat", "field", "Search")
    search.states.discard(FOCUSED)
    assert where() == apps_seen.Place("chat")  # not known, and then the rules are careful
    message.states.add(FOCUSED)
    assert where() == apps_seen.Place("chat", "area", "Message")
    message.states.discard(FOCUSED)
    secret.states.add(FOCUSED)
    assert where() == apps_seen.Place("chat", "field", "", True)  # its name is not kept
    r.screen.list = [Window(APP, "Another", (0, 0, 500, 500), xid=9)]
    assert where() == apps_seen.Place("chat")


def test_a_number_box_is_typed_in():
    r = reader(frame(Thing(52, "Quantity", states=(SENSITIVE, SHOWING, EDITABLE), typed="3"), Thing(52, "Volume", (10, 40, 100, 20))))
    assert listed(r) == [("field", "Quantity"), ("slider", "Volume")]
