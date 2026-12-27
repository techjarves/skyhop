from skyhop.elements import MAX_ELEMENTS, Element, Node, called, flatten, lines, match, page
from skyhop.screen import Screenshot
from PIL import Image

SCREEN = (0, 0, 1920, 1080)
ME = 10


def node(control_type, name, rect, pid=ME, password=False, enabled=True, children=()):
    return Node(control_type, name, "", enabled, password, pid, rect, list(children))


def test_lists_the_controls_of_the_app_in_reading_order():
    window = node(50032, "Sign in", (0, 0, 400, 300), children=[
        node(50004, "User", (0, 10, 100, 30)),
        node(50020, "Welcome back", (0, 40, 100, 60)),  # plain text: not a control
        node(50000, "OK", (0, 80, 50, 100), enabled=False),
    ])
    assert [(e.role, e.name, e.enabled) for e in flatten(window, ME, SCREEN)] == [
        ("field", "User", True), ("button", "OK", False)]


def test_never_lists_password_fields_other_apps_or_what_the_screen_does_not_show():
    window = node(50032, "Sign in", (0, 0, 400, 300), children=[
        node(50004, "Password", (0, 40, 100, 60), password=True, children=[node(50000, "Reveal", (80, 40, 100, 60))]),
        node(50000, "Injected", (0, 120, 50, 140), pid=ME + 1),
        node(50000, "Off screen", (3000, 0, 3100, 20)),
        node(50000, "No size", (5, 5, 5, 5)),
        node(50000, "OK", (0, 80, 50, 100)),
    ])
    assert [e.name for e in flatten(window, ME, SCREEN)] == ["OK"]


def test_unnamed_buttons_are_left_out_but_unnamed_fields_kept():
    window = node(50032, "", (0, 0, 400, 300), children=[node(50000, "", (0, 0, 10, 10)), node(50004, "", (0, 20, 90, 40))])
    assert [e.role for e in flatten(window, ME, SCREEN)] == ["field"]


def test_lines_give_each_control_in_screenshot_pixels():
    shot = Screenshot(Image.new("RGB", (960, 540)), scale=2.0, left=0, top=0)
    elements = [Element("button", "Send", True, (800, 600, 840, 640)), Element("field", "", False, (0, 0, 100, 20))]
    assert lines(elements, shot) == '#1 button "Send" @410,310\n#2 field @25,5 (disabled)'


LISTED = [Element("menuitem", "File", True, (0, 0, 40, 20)), Element("button", "Go Back (Alt+LeftArrow)", True, (50, 0, 70, 20)),
          Element("button", "Save", False, (80, 0, 100, 20)), Element("tab", "Inbox", True, (0, 40, 60, 60)),
          Element("button", "Toggle Chat", True, (110, 0, 130, 20)), Element("button", "Toggle Chat", True, (110, 0, 130, 20)),
          Element("button", "Reply", True, (0, 80, 40, 100)), Element("button", "Reply", True, (0, 200, 40, 220))]


def test_a_request_that_names_one_control_finds_it():
    assert match("Open the File menu.", LISTED).name == "File"
    assert match("click go back", LISTED).name.startswith("Go Back")
    assert match("go to the inbox tab", LISTED).name == "Inbox"
    assert match("press Toggle Chat", LISTED).name == "Toggle Chat"  # the same control listed twice


def test_anything_unclear_is_left_to_the_model():
    assert match("click save", LISTED) is None  # disabled
    assert match("click reply", LISTED) is None  # two different Reply buttons
    assert match("click the blue thing", LISTED) is None
    assert match("open chrome and search for cats", LISTED) is None


def test_plain_text_comes_between_the_controls_without_a_number():
    text = node(0, "", (0, 40, 100, 60))
    text.text = "Welcome back"
    inside = node(0, "", (0, 80, 50, 100))
    inside.text = "OK"  # the button's own name again
    window = node(50032, "Sign in", (0, 0, 400, 300), children=[
        node(50004, "User", (0, 10, 100, 30)), text, node(50000, "OK", (0, 80, 50, 100), children=[inside]), node(50000, "", (0, 0, 9, 9))])
    found = page(window, ME, SCREEN, window.rect)
    shot = Screenshot(Image.new("RGB", (100, 100)), 1.0, 0, 0)
    assert lines(found.items, shot) == '#1 field "User" @50,20\n- Welcome back\n#2 button "OK" @25,90'
    assert found.nameless == 1 and not found.cut


def test_a_page_with_more_than_fits_says_so():
    window = node(50032, "", (0, 0, 400, 300), children=[node(50000, f"b{n}", (0, 0, 9, 9)) for n in range(MAX_ELEMENTS + 5)])
    found = page(window, ME, SCREEN)
    assert len(found.elements) == MAX_ELEMENTS and found.cut


def test_a_name_finds_only_exactly_that_control():
    some = [Element("button", n, on, (i * 10, 0, i * 10 + 9, 9)) for i, (n, on) in enumerate((("Send", True), ("Send later", True), ("Stop", False)))]
    assert [e.name for e in called("send", some)] == ["Send"] and called("Stop", some) == [] and called("", some) == []


def words(text, rect):
    made = node(0, "", rect)
    made.text = text
    return made


def test_a_row_keeps_every_value_its_name_does_not_show():
    cells = ["Order 20314", "Blue cotton t-shirt, size medium, long sleeve", "3", "20", "Paid"]
    row = node(50007, " ".join(cells), (0, 0, 400, 20), children=[words(c, (n * 80, 0, n * 80 + 70, 20)) for n, c in enumerate(cells)])
    found = page(node(50032, "", (0, 0, 400, 300), children=[row]), ME, SCREEN)
    listed = " ".join(i if isinstance(i, str) else i.name for i in found.items).split()
    assert {"3", "20", "Paid"} <= set(listed) and listed.count("Blue") == 1


def test_a_long_text_that_is_cut_says_so():
    found = page(node(50032, "", (0, 0, 400, 300), children=[words("word " * 400, (0, 0, 400, 300))]), ME, SCREEN)
    assert found.cut and len(found.items[0]) == 1000


def test_a_window_with_a_big_part_that_says_nothing_is_not_enough():
    window = (0, 0, 1200, 800)
    tools = [node(50000, f"tool {n}", (n * 60, 0, n * 60 + 50, 40)) for n in range(20)]
    status = words("Zoom 100%", (0, 770, 1200, 800))
    lines_ = [words(f"line {n}", (0, 40 + n * 40, 1100, 75 + n * 40)) for n in range(18)]
    chart = words("Sales by region", (0, 50, 1200, 760))
    chart.drawn = True
    editor = node(50004, "Note", (0, 40, 1200, 770))
    editor.state, editor.whole = '[contains "hello"]', True
    for middle, enough in (((), False), ((chart,), False), ((node(50030, "Game", (0, 40, 1200, 770)),), False), (lines_, True), ((editor,), True)):
        assert page(node(50032, "", window, children=[*tools, *middle, status]), ME, SCREEN, window).enough() is enough
