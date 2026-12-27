"""The Mac reader against a stand-in for macOS, so these run on every system."""

import os
from types import SimpleNamespace

import pytest

from skyhop import elements_mac
from skyhop.elements import Stale
from skyhop.elements_mac import Reader

SCREEN = (0, 0, 1000, 800)
APP = 4242


@pytest.fixture(autouse=True)
def no_macos(monkeypatch):
    monkeypatch.setattr(Reader, "_bundle", staticmethod(lambda pid: ""))  # the one question that goes to AppKit


class AXValueRef:
    def __init__(self, kind, value):
        self.kind, self.value = kind, value


class Thing:
    """One control: its attributes, the actions it takes and what each of them answers."""

    def __init__(self, role, title="", rect=(10, 10, 100, 20), children=(), actions=("AXPress",), answer=0, **more):
        self.actions, self.answer, self.done, self.fixed = actions, answer, [], more.pop("fixed", ())
        self.attributes = {"AXRole": role, "AXTitle": title, "AXEnabled": True, "AXChildren": list(children)}
        self.place(*rect)
        self.attributes.update({f"AX{k}": v for k, v in more.items()})

    def place(self, x, y, w, h):
        self.attributes["AXPosition"] = AXValueRef("point", SimpleNamespace(x=x, y=y))
        self.attributes["AXSize"] = AXValueRef("size", SimpleNamespace(width=w, height=h))


class FakeAX:
    kAXValueCGPointType, kAXValueCGSizeType, kAXValueAXErrorType = "point", "size", "error"

    def __init__(self, app):
        self.app, self.asked, self.dead, self.front = app, 0, False, APP
        self.clock, self.waits = 0.0, 0.0  # what a question that is never answered takes

    def GetFrontProcess(self, _):
        return 0, "front"

    def GetProcessPID(self, process, _):
        return 0, self.front

    def AXUIElementCreateSystemWide(self):
        return None

    def AXUIElementSetMessagingTimeout(self, ref, seconds):
        return 0

    def AXUIElementCreateApplication(self, pid):
        return self.app

    def AXUIElementCopyAttributeValue(self, ref, name, _):
        self.asked += 1
        if self.dead:
            self.clock += self.waits
            return -25204, None
        value = ref.attributes.get(name)
        return (0, value) if value is not None else (-25212, None)

    def AXUIElementCopyMultipleAttributeValues(self, ref, names, options, _):
        self.asked += 1
        if ref.attributes.get("gone"):
            return -25202, None
        return 0, [ref.attributes[n] if ref.attributes.get(n) is not None else AXValueRef("error", -25212) for n in names]

    def AXValueGetType(self, value):
        return value.kind

    def AXValueGetValue(self, value, kind, _):
        return value.kind == kind, value.value

    def AXUIElementCopyParameterizedAttributeValue(self, ref, name, shown, _):
        return 0, ref.attributes["AXValue"][shown]

    def AXUIElementCopyActionNames(self, ref, _):
        return 0, ref.actions

    def AXUIElementIsAttributeSettable(self, ref, name, _):
        return 0, name not in ref.fixed

    def AXUIElementPerformAction(self, ref, action):
        if action not in ref.actions:
            return -25206
        ref.done.append(action)
        return ref.answer

    def AXUIElementSetAttributeValue(self, ref, name, value):
        if name in ref.fixed or (name == "AXManualAccessibility" and name not in ref.attributes):
            return -25205
        ref.attributes[name] = value
        return 0


def window(*children, **more):
    return Thing("AXWindow", "Main", (0, 0, 1000, 800), children, **more)


def reader(win, menu_bar=None, open_menus=(), **app):
    app = Thing("AXApplication", "App", children=[*open_menus, win], **app)
    app.attributes.update(AXFocusedWindow=win, AXMenuBar=menu_bar)
    return Reader(FakeAX(app), SimpleNamespace())


def listed(r):
    return [(e.role, e.name) for e in r.read(SCREEN, APP)]


def test_lists_controls_in_reading_order_with_the_names_people_see():
    label = Thing("AXStaticText", Value="Full name")
    r = reader(window(
        Thing("AXButton", "Save"),
        Thing("AXButton", "Off", Enabled=False),
        Thing("AXButton", Description="Share"),
        Thing("AXLink", children=[Thing("AXStaticText", Value="Read"), Thing("AXStaticText", Value="more")]),
        Thing("AXTextField", TitleUIElement=label, Value="typed by the user"),
        Thing("AXTextField", PlaceholderValue="City"),
        Thing("AXButton", Subrole="AXCloseButton"),
        Thing("AXButton"),  # nothing to call it by
        Thing("AXStaticText", Value="Just text"),
        Thing("AXRadioButton", "Inbox", Subrole="AXTabButton"),
    ))
    assert listed(r) == [("button", "Save"), ("button", "Off"), ("button", "Share"), ("link", "Read more"),
                         ("field", "Full name"), ("field", "City"), ("button", "Close"), ("tab", "Inbox")]
    assert [e.name for e in r.read(SCREEN, APP) if not e.enabled] == ["Off"]


def test_never_lists_a_password_field_or_anything_in_one():
    secret = Thing("AXTextField", "Passcode", Subrole="AXSecureTextField", Value="hunter2",
                   children=[Thing("AXButton", "Reveal")])
    assert listed(reader(window(secret, Thing("AXButton", "OK")))) == [("button", "OK")]


def test_leaves_out_what_is_scrolled_away_and_aims_at_the_part_that_shows():
    scroll = Thing("AXScrollArea", rect=(0, 100, 200, 100), children=[
        Thing("AXButton", "Above", (0, 0, 50, 20)), Thing("AXButton", "Half", (0, 180, 50, 40)),
        Thing("AXButton", "Below", (0, 500, 50, 20))])
    found = reader(window(scroll)).read(SCREEN, APP)
    assert [e.name for e in found] == ["Half"] and found[0].center == (25, 190)


def test_a_long_list_gives_the_rows_it_shows_each_named_by_its_text():
    def row(n):
        cell = Thing("AXCell", children=[Thing("AXTextField", Value=f"File {n}", fixed=("AXFocused",)),
                                         Thing("AXStaticText", Value="Today")])
        return Thing("AXRow", children=[cell])

    rows = [row(n) for n in range(500)]
    r = reader(window(Thing("AXOutline", children=rows, VisibleRows=rows[:2])))
    assert listed(r) == [("row", "File 0 Today"), ("row", "File 1 Today")]
    assert r.ax.asked < 100


def test_a_menu_is_listed_only_while_it_is_open():
    export = Thing("AXMenuItem", "Export")
    file = Thing("AXMenuBarItem", "File", children=[Thing("AXMenu", children=[export])])
    r = reader(window(), Thing("AXMenuBar", rect=(0, 0, 1000, 20), children=[file]))
    assert listed(r) == [("menuitem", "File")]
    file.attributes["AXSelected"] = True
    assert listed(r) == [("menuitem", "File"), ("menuitem", "Export")]


def test_press_uses_the_control_and_leaves_rows_to_a_click():
    save, stuck = Thing("AXButton", "Save"), Thing("AXPopUpButton", "Size", answer=-25204)
    plain = Thing("AXButton", "Plain", actions=())
    r = reader(window(save, stuck, plain, Thing("AXRow", "Notes")))
    found = {e.name: e for e in r.read(SCREEN, APP)}
    assert r.press(found["Save"]) == "press" and save.done == ["AXPress"]
    assert r.press(found["Size"]) == "press"  # its menu is open: it answers once that closes
    assert r.press(found["Plain"]) is None and r.press(found["Notes"]) is None


def test_a_row_that_shows_something_else_now_is_stale():
    text = Thing("AXStaticText", Value="Mail from Bob")
    r = reader(window(Thing("AXRow", children=[Thing("AXCell", children=[text])])))
    row = r.read(SCREEN, APP)[0]
    r.check(row)
    text.attributes["AXValue"] = "Mail from Alice"
    with pytest.raises(Stale):
        r.check(row)


def test_a_click_needs_the_app_in_front_still():
    r = reader(window(Thing("AXRow", children=[Thing("AXStaticText", Value="File")])))
    row = r.read(SCREEN, APP)[0]
    assert r.press(row) is None
    r.ax.front = 99
    r.quartz = SimpleNamespace(kCGWindowListOptionOnScreenOnly=1, kCGWindowListExcludeDesktopElements=16, kCGNullWindowID=0,
                               CGWindowListCopyWindowInfo=lambda options, relative: [])
    with pytest.raises(Stale):
        r.press(row)


def test_a_menu_item_can_be_pressed_after_its_menu_closed():
    send = Thing("AXMenuItem", "Send", (0, 40, 100, 20))
    r = reader(window(), open_menus=[Thing("AXMenu", rect=(0, 20, 100, 60), children=[send])])
    el = r.read(SCREEN, APP)[0]
    send.place(0, 982, 0, 0)  # allowing the press closed it
    r.check(el)
    assert r.press(el) == "press" and send.done == ["AXPress"]
    send.actions = ()  # and one that takes no press is never clicked where it was
    with pytest.raises(Stale):
        r.press(el)


def test_an_open_menu_and_the_menu_bar_come_before_a_long_page():
    bar = Thing("AXMenuBar", rect=(0, 0, 500, 20), children=[Thing("AXMenuBarItem", "File", (0, 0, 40, 20), Selected=True, children=[
        Thing("AXMenu", rect=(0, 20, 100, 40), children=[Thing("AXMenuItem", "Export", (0, 20, 100, 20))])])])
    page = [Thing("AXButton", f"B{n}", (10, 100 + n % 600, 50, 20)) for n in range(400)]
    assert listed(reader(window(*page), menu_bar=bar))[:2] == [("menuitem", "File"), ("menuitem", "Export")]


def test_a_long_page_scrolled_far_down_still_gives_what_it_shows():
    above = [Thing("AXGroup", rect=(0, -90000 + n, 100, 1)) for n in range(5000)]
    page = Thing("AXWebArea", rect=(0, 100, 1000, 700), children=[*above, Thing("AXButton", "Reply", (10, 300, 50, 20))])
    assert ("button", "Reply") in listed(reader(window(page)))


def test_a_menu_reaches_past_its_window_but_one_on_a_page_does_not():
    items = [Thing("AXMenuItem", f"I{n}", (100, 180 + 20 * n, 100, 20)) for n in range(10)]
    small = Thing("AXWindow", "Main", (0, 0, 300, 220), [
        Thing("AXPopUpButton", "Size", (100, 180, 100, 20), [Thing("AXMenu", rect=(100, 180, 100, 200), children=items)])])
    assert [name for role, name in listed(reader(small)) if role == "menuitem"] == [f"I{n}" for n in range(10)]
    page = Thing("AXWebArea", rect=(0, 100, 1000, 700), children=[
        Thing("AXMenu", rect=(0, 60, 100, 100), children=[Thing("AXMenuItem", "Up", (0, 60, 100, 20)),
                                                         Thing("AXMenuItem", "In", (0, 120, 100, 20))])])
    assert listed(reader(window(page))) == [("menuitem", "In")]


def test_links_and_tables_the_user_is_writing_are_not_listed():
    link = Thing("AXLink", "my secret plan", children=[Thing("AXStaticText", Value="my secret plan")])
    table = Thing("AXTable", children=[Thing("AXRow", children=[Thing("AXStaticText", Value="typed cell")])])
    r = reader(window(Thing("AXTextArea", "Body", (0, 0, 500, 300), [link, table, Thing("AXButton", "Clear")])))
    assert listed(r) == [("field", "Body"), ("button", "Clear")]


def test_leaves_an_electron_app_on_that_was_on_already():
    r = reader(window(), ManualAccessibility=True)
    listed(r)
    r.close()
    assert r.ax.app.attributes["AXManualAccessibility"] is True


def test_a_disabled_control_is_not_pressed():
    off = Thing("AXButton", "Off", Enabled=False)
    r = reader(window(off))
    with pytest.raises(RuntimeError):
        r.press(r.read(SCREEN, APP)[0])
    assert off.done == []


def test_what_the_user_typed_is_never_a_name():
    typed = Thing("AXStaticText", Value="my secret plan")
    r = reader(window(Thing("AXTextArea", children=[typed]),
                      Thing("AXRow", children=[Thing("AXTextField", Value="also mine"), Thing("AXStaticText", Value="Row 1")]),
                      Thing("AXPopUpButton", Value="Large")))
    assert listed(r) == [("field", ""), ("row", "Row 1"), ("field", ""), ("combobox", "Large")]


def test_typing_brings_the_fields_app_in_front():
    r = reader(window(Thing("AXTextField", "To")), Frontmost=False)
    r.focus(r.read(SCREEN, APP)[0])
    assert r.ax.app.attributes["AXFrontmost"] is True


def test_typing_needs_the_field_to_take_the_keyboard():
    r = reader(window(Thing("AXTextField", "To"), Thing("AXTextField", "Locked", fixed=("AXFocused",))))
    to, locked = r.read(SCREEN, APP)
    assert r.press(to) == "focus" and to.live.ref.attributes["AXFocused"] is True
    with pytest.raises(RuntimeError):
        r.focus(locked)


def test_pressing_a_field_that_ignores_the_question_clicks_it():
    r = reader(window(Thing("AXComboBox", "font size", fixed=("AXFocused",))))
    size = r.read(SCREEN, APP)[0]
    assert r.press(size) is None  # None: the caller clicks it
    assert not r.has_keyboard(size)
    size.live.ref.attributes["AXFocused"] = True
    assert r.has_keyboard(size)


@pytest.mark.parametrize("change", [{"AXTitle": "Delete"}, {"AXRole": "AXLink"}, {"gone": True}, "move"])
def test_a_control_that_changed_since_the_list_is_stale(change):
    send = Thing("AXButton", "Send")
    r = reader(window(send))
    el = r.read(SCREEN, APP)[0]
    r.check(el)
    send.place(300, 300, 100, 20) if change == "move" else send.attributes.update(change)
    with pytest.raises(Stale):
        r.check(el)


def test_an_app_that_does_not_answer_is_left_alone_for_a_while(monkeypatch):
    r = reader(window(Thing("AXButton", "Save")))
    monkeypatch.setattr(elements_mac, "time", SimpleNamespace(monotonic=lambda: r.ax.clock, sleep=lambda s: None))
    r.ax.dead, r.ax.waits = True, elements_mac.ANSWER_SECONDS
    assert listed(r) == []
    asked = r.ax.asked
    assert listed(r) == [] and r.ax.asked == asked


def test_an_app_that_is_still_starting_is_asked_again_at_once():
    r = reader(window(Thing("AXButton", "Save")))
    r.ax.dead = True
    assert listed(r) == []
    r.ax.dead = False
    assert listed(r) == [("button", "Save")]


def test_switches_an_electron_app_on_once_and_off_again_at_the_end(monkeypatch):
    r = reader(window(), ManualAccessibility=False)
    listed(r), listed(r)
    assert r.ax.app.attributes["AXManualAccessibility"] is True
    r.close()
    assert r.ax.app.attributes["AXManualAccessibility"] is False


def test_switches_chrome_on_but_leaves_a_screen_readers_switch_and_other_apps_alone(monkeypatch):
    monkeypatch.setattr(Reader, "_bundle", staticmethod(lambda pid: "com.google.Chrome"))
    r = reader(window())
    listed(r)
    assert r.ax.app.attributes["AXEnhancedUserInterface"] is True
    r = reader(window(), EnhancedUserInterface=True)
    listed(r)
    r.close()
    assert r.ax.app.attributes["AXEnhancedUserInterface"] is True
    monkeypatch.setattr(Reader, "_bundle", staticmethod(lambda pid: "com.apple.finder"))
    r = reader(window())
    listed(r)
    assert "AXEnhancedUserInterface" not in r.ax.app.attributes


def test_the_front_app_is_the_one_on_top_that_is_not_skyhop(monkeypatch):
    monkeypatch.setenv("SKYHOP_SHELL_PID", "77")
    big = {"Width": 500, "Height": 400}
    windows = [
        {"kCGWindowLayer": 25, "kCGWindowOwnerPID": 1, "kCGWindowBounds": big},  # floats over everything
        {"kCGWindowLayer": 0, "kCGWindowOwnerPID": 77, "kCGWindowBounds": big},  # Skyhop's Settings
        {"kCGWindowLayer": 0, "kCGWindowOwnerPID": os.getpid(), "kCGWindowBounds": big},
        {"kCGWindowLayer": 0, "kCGWindowOwnerPID": 5, "kCGWindowBounds": {"Width": 1, "Height": 1}},
        {"kCGWindowLayer": 0, "kCGWindowOwnerPID": 6, "kCGWindowBounds": big},
        {"kCGWindowLayer": 0, "kCGWindowOwnerPID": 7, "kCGWindowBounds": big},
    ]
    quartz = SimpleNamespace(kCGWindowListOptionOnScreenOnly=1, kCGWindowListExcludeDesktopElements=16, kCGNullWindowID=0,
                             CGWindowListCopyWindowInfo=lambda options, relative: windows)
    r = Reader(FakeAX(None), quartz)
    assert r.front() == APP
    r.ax.front = 77
    assert r.front() is None  # Skyhop's own window covers what is behind it
    del windows[1:3]
    assert r.front() == 6  # only its strip is open, which floats
    assert r.read(SCREEN, 77) == []  # never Skyhop's own windows, even when asked for


def test_a_page_has_its_text_what_fields_hold_and_what_is_on():
    field = Thing("AXTextField", "Name", Value="Sam")
    r = reader(window(
        Thing("AXStaticText", Value="Your order"), field, Thing("AXCheckBox", "Gift", Value=1), Thing("AXCheckBox", "Fast", Value=0),
        Thing("AXRadioButton", "Inbox", Subrole="AXTabButton", Value=1),
        Thing("AXTextField", "Passcode", Subrole="AXSecureTextField", Value="hunter2"),
        Thing("AXLink", children=[Thing("AXStaticText", Value="Read more")])), FocusedUIElement=field)
    page = r.page(SCREEN, APP)
    assert page.title == "Main" and [i for i in page.items if isinstance(i, str)] == ["Your order"]
    assert {e.name: e.state for e in page.elements} == {
        "Name": '[contains "Sam", has the keyboard]', "Gift": "[on]", "Fast": "[off]", "Inbox": "[selected]", "Read more": ""}
    assert "hunter2" not in repr(page.items)


def test_a_page_the_browser_has_not_described_yet_is_not_enough():
    bar = [Thing("AXButton", name, (n * 60, 0, 50, 30)) for n, name in enumerate(("Back", "Reload", "Home", "Star", "More", "Menu"))]
    assert not reader(window(*bar, Thing("AXWebArea", "", (0, 40, 1000, 760), Loaded=False))).page(SCREEN, APP).enough()
    rows = [Thing("AXStaticText", rect=(0, 40 + n * 50, 900, 40), Value=f"line {n}") for n in range(15)]
    page = reader(window(*bar, Thing("AXWebArea", "", (0, 40, 1000, 760), rows))).page(SCREEN, APP)
    assert page.enough() and not page.busy


def test_of_a_long_text_only_what_shows_is_read():
    text = "secret from this morning " * 100 + "the last line"
    seen = Thing("AXTextArea", "Shell", Value=text, NumberOfCharacters=len(text), VisibleCharacterRange=slice(-13, None))
    unsaid = Thing("AXTextArea", "Log", Value=text, NumberOfCharacters=len(text))
    page = reader(window(seen, unsaid)).page(SCREEN, APP)
    assert [e.state for e in page.elements] == ['[contains "the last line"]', ""]


def test_a_label_does_not_hide_what_a_text_says():
    page = reader(window(Thing("AXStaticText", Description="main display", Value="42"))).page(SCREEN, APP)
    assert page.items == ["main display: 42"]
