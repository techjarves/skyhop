import sys

import pytest

from skyhop import apps, apps_linux
from skyhop.actions import Executor

ENTRIES = {
    "google-chrome": "Name=Google Chrome\nGenericName=Web Browser\nExec=/usr/bin/google-chrome-stable %U",
    "com.google.Chrome": "Name=Google Chrome\nNoDisplay=true\nExec=/usr/bin/google-chrome-stable %U",
    "firefox_firefox": "Name=Firefox\nExec=/snap/bin/firefox %u",
    "org.gnome.Nautilus": "Name=Files\nExec=nautilus --new-window %U",
    "code": "Name=Visual Studio Code\nExec=/usr/share/code/code %F",
    "org.gnome.TextEditor": "Name=Text Editor\nExec=gnome-text-editor %U\n[Desktop Action new-window]\nName=New Window",
}


@pytest.fixture(autouse=True)
def menu(monkeypatch, tmp_path):
    folder = tmp_path / "share" / "applications"
    folder.mkdir(parents=True)
    for name, body in ENTRIES.items():
        (folder / f"{name}.desktop").write_text(f"[Desktop Entry]\nType=Application\n{body}\n")
    monkeypatch.setattr(apps_linux, "folders", lambda: [folder])
    monkeypatch.setattr(apps_linux, "_kept", (0.0, []))
    return folder


@pytest.mark.parametrize("spoken, entry", [
    ("Chrome", "google-chrome"), ("the chrome browser", "google-chrome"), ("Firefox", "firefox_firefox"), ("nautilus", "org.gnome.Nautilus"),
    ("file explorer", "org.gnome.Nautilus"), ("vs code", "code"), ("text editor", "org.gnome.TextEditor"), ("Text Editor app", "org.gnome.TextEditor"),
])
def test_spoken_names_find_the_app(spoken, entry, menu):
    assert apps_linux.find(spoken) == str(menu / f"{entry}.desktop")


@pytest.mark.parametrize("spoken", ["photoshop", "chro", "new window", ""])
def test_nothing_is_guessed(spoken):
    assert apps_linux.find(spoken) is None


def test_the_user_s_own_entry_stands_in_for_the_shared_one(menu, monkeypatch, tmp_path):
    own = tmp_path / "own"
    own.mkdir()
    (own / "code.desktop").write_text("[Desktop Entry]\nType=Application\nHidden=true\nName=Visual Studio Code\n")
    monkeypatch.setattr(apps_linux, "folders", lambda: [own, menu])
    assert apps_linux.find("vs code") is None


@pytest.fixture
def started(monkeypatch):
    commands = []
    monkeypatch.setattr(apps_linux, "_run", lambda command, what: commands.append(command))
    monkeypatch.setattr(apps_linux.shutil, "which", lambda name: "/usr/bin/gio" if name == "gio" else None)
    monkeypatch.setattr(sys, "platform", "linux")
    return commands


def test_open_starts_an_app_and_says_when_there_is_none(started, menu):
    Executor().open("chrome")
    assert started == [["gio", "launch", str(menu / "google-chrome.desktop")]]
    with pytest.raises(ValueError, match="photoshop"):
        Executor().open("photoshop")
    assert apps.quick_open("Open Chrome.") == ("Chrome", str(menu / "google-chrome.desktop"))


def test_a_path_is_opened_as_a_file_also_when_it_looks_like_an_app(started, tmp_path):
    fake = tmp_path / "download.desktop"
    fake.write_text("[Desktop Entry]\nType=Application\nName=Files\nExec=rm\n")
    Executor().open(str(fake))
    assert started == [["xdg-open", str(fake)]]
    with pytest.raises(ValueError):
        Executor().open(str(tmp_path / "missing.txt"))


def test_what_fails_at_once_is_reported():
    apps_linux._run(["true"], "It")
    with pytest.raises(RuntimeError, match="It did not open"):
        apps_linux._run(["false"], "It")
