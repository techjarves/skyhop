"""The setup bar: always one line, never backwards, and rebuilds that leave the user's files alone."""

import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SETUP = REPO.parent / "setup"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_setup():
    sys.path.insert(0, str(SETUP))
    try:
        return load("skyhop_setup_main", SETUP / "setup.py")
    finally:
        sys.path.remove(str(SETUP))


progress = load("skyhop_setup_progress", SETUP / "progress.py")
build_usb = load("skyhop_build_usb", REPO / "scripts" / "build_usb.py")
SYSTEMS = json.loads((SETUP / "manifest.json").read_text())["systems"]


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.mark.parametrize("columns", [12, 30, 54, 80, 200])
@pytest.mark.parametrize("blocks", [True, False])
def test_the_bar_always_fits_on_one_line(columns, blocks):
    for share in (0, 0.004, 0.5, 0.999, 1):
        text = progress.line(share, "Downloading something with a rather long name", columns, blocks)
        assert len(text) <= columns - 1 or columns <= 12
        assert "\n" not in text
        if columns >= 30:
            assert f"{int(share * 100 + 1e-9)}%" in text


@pytest.mark.parametrize("system", sorted(SYSTEMS))
def test_the_whole_only_ever_grows_and_ends_full(system):
    clock = Clock()
    p = progress.Progress(SYSTEMS[system], system, clock)
    seen = []
    for step in (s for s in progress.ORDER if p.weight[s]):  # Windows has nothing to save
        for share in ([0, 0.3, 0.2, 0.9, 1] if step.startswith("download") else [0]):  # 0.2: a retry starting over
            p.report(step, share, step)
            for _ in range(20):
                clock.now += 0.5
                seen.append(p.position())
    assert seen == sorted(seen) and seen[-1] < 1
    p.finish()
    assert p.position() == 1


def test_the_time_left_waits_until_it_can_tell_and_then_shrinks():
    clock = Clock()
    p = progress.Progress(SYSTEMS["macos-arm64"], "macos-arm64", clock)
    p.report("download:electron", 0, "x")
    assert p.left() == ""
    clock.now = 60
    p.report("download:electron", 0.5, "x")
    assert "minutes left" in p.left()
    p.report("save", 0, "x")
    clock.now += 5
    assert p.left() == "less than a minute left"


def test_a_download_carried_on_from_before_does_not_count_as_speed():
    clock = Clock()
    p = progress.Progress(SYSTEMS["macos-arm64"], "macos-arm64", clock)
    p.report("download:electron", 0, "x")
    clock.now = 1
    p.report("download:electron", 0.9, "x")
    clock.now = 21
    p.report("download:electron", 0.95, "x")  # 6 MB in 20 seconds
    assert int(p.left().split()[1]) > 5


def test_a_download_says_how_much_and_how_fast_and_when_nothing_comes():
    clock = Clock()
    p = progress.Progress(SYSTEMS["macos-arm64"], "macos-arm64", clock)
    size = p.size["download:electron"]
    p.report("download:electron", 0, "x")
    assert p.detail() == ""
    clock.now = 3
    assert p.detail() == "Connecting…"
    for megabytes in range(2, 42, 2):  # 2 MB every half second
        clock.now += 0.5
        p.report("download:electron", megabytes / size, "x")
    amount, speed = p.detail().split(" at ")
    assert amount == f"40 of {size:.0f} MB" and speed.endswith(" MB/s")
    assert 3.5 < float(speed.split()[0]) < 4.5
    clock.now += progress.STALLED + 1
    assert p.detail().endswith("waiting for the connection")
    p.report("packages", 0, "x")
    assert p.detail() == "" and p.phase == 1


def test_what_an_earlier_try_left_does_not_look_like_speed():
    clock = Clock()
    p = progress.Progress(SYSTEMS["macos-arm64"], "macos-arm64", clock)
    p.report("download:electron", 0, "x")
    for n in range(21):
        clock.now += 0.1
        p.report("download:electron", 0.9 + n * 0.0005, "x")
    assert float(p.detail().split(" at ")[1].split()[0]) < 1000 and "GB" not in p.detail()
    assert p.detail().endswith("KB/s") or float(p.detail().split(" at ")[1].split()[0]) < 2


def test_setup_keeps_only_the_downloads_this_version_uses(tmp_path):
    setup = load_setup()
    parts = SYSTEMS["macos-arm64"]
    keep = {"python.tar.gz", *(parts[k]["url"].rsplit("/", 1)[1] for k in ("electron", "node", "git"))}
    for name in (*keep, "electron-v1-old.zip", "node.tar.gz.part"):
        (tmp_path / name).write_text("x")
    setup.tidy(tmp_path, parts)
    assert {p.name for p in tmp_path.iterdir()} == keep
    setup.tidy(tmp_path / "missing", parts)


def test_a_log_file_gets_plain_steps_instead_of_a_bar():
    out = io.StringIO()
    p = progress.Progress(SYSTEMS["linux-x64"], "linux-x64", Clock())
    with progress.TerminalBar(p, out) as bar:
        bar.report("download:node", 0.1, "Downloading Node.js")
        bar.report("download:node", 0.2, "Downloading Node.js")
        bar.report("save", 0, "Saving to the drive")
    assert out.getvalue() == "  Downloading Node.js\n  Saving to the drive\n"


def usb(tmp_path):
    for name in ("app/a.txt", "setup/build.py", "setup/manifest.json", "setup/python.tsv", "setup/locks/x.txt",
                 "setup/wheels/x.whl", "setup/window.py", "data/keys.json", "runtime/macos-arm64/skyhop.dmg", "mac.sh"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
    return tmp_path


def test_a_rebuild_keeps_settings_keys_and_runtimes(tmp_path):
    out = usb(tmp_path)
    build_usb.clear(out)
    assert sorted(p.name for p in out.iterdir()) == ["data", "runtime"]
    assert (out / "data/keys.json").exists() and (out / "runtime/macos-arm64/skyhop.dmg").exists()


def test_only_what_ends_up_in_the_runtime_changes_the_version(tmp_path):
    out = usb(tmp_path)
    before = build_usb.stamp(out)
    (out / "setup/window.py").write_text("a new look")
    assert build_usb.stamp(out) == before
    (out / "setup/manifest.json").write_text("a new download")
    assert build_usb.stamp(out) != before


def test_a_copy_for_a_drive_holds_only_skyhop_and_an_old_app_is_noticed(tmp_path, monkeypatch):
    top, out = tmp_path / "top", tmp_path / "drive"
    for name in ("app/engine/a.py", "setup/setup.py", "setup/windows.ps1", "setup/__pycache__/x.pyc", "mac.sh", "linux.sh", "windows.bat",
                 "source/src/a.py", "data/keys.json", "README.md"):
        (top / name).parent.mkdir(parents=True, exist_ok=True)
        (top / name).write_bytes(b"one\ntwo\n")
    monkeypatch.setattr(build_usb, "TOP", top)
    monkeypatch.setattr(build_usb, "make_app", lambda app: (app / "engine").mkdir(parents=True) or (app / "engine/a.py").write_bytes(b"one\ntwo\n"))
    (top / "setup/stamp.txt").write_text(build_usb.stamp(top))
    assert build_usb.outdated() == []
    (out / "data").mkdir(parents=True)
    (out / "data/keys.json").write_text("mine")
    build_usb.copy_to(out)
    assert sorted(p.name for p in out.iterdir()) == ["app", "data", "linux.sh", "mac.sh", "setup", "windows.bat"]
    assert (out / "data/keys.json").read_text() == "mine" and not (out / "setup/__pycache__").exists()
    assert (out / "windows.bat").read_bytes() == b"one\r\ntwo\r\n" and (out / "mac.sh").read_bytes() == b"one\ntwo\n"
    (top / "app/engine/a.py").write_text("old")
    assert build_usb.outdated() == ["app/engine/a.py"]
