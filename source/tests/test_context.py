"""What Skyhop learns about the window in front when it is summoned."""

import sys
from types import SimpleNamespace

import pytest

from skyhop import context


@pytest.mark.parametrize(
    ("window", "title"),
    [
        ("Safari Apple", "Safari Apple"),  # macOS gives the title itself
        (" ", None),
        ("", None),
        (SimpleNamespace(title="Notes"), "Notes"),  # Windows gives a window
        (SimpleNamespace(title=""), None),
        (None, None),
    ],
)
def test_the_title_of_the_window_in_front(monkeypatch, window, title):
    monkeypatch.setitem(sys.modules, "pygetwindow", SimpleNamespace(getActiveWindow=lambda: window))
    assert context.active_window_title() == title
