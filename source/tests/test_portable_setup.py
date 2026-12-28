"""The setup program that runs from the USB drive: downloads, unpacking and pinned files."""

import hashlib
import importlib.util
import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

SETUP = Path(__file__).resolve().parent.parent.parent / "setup"
spec = importlib.util.spec_from_file_location("portable_setup", SETUP / "build.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)

BODY = bytes(range(256)) * 40
PART = {"label": "Thing", "url": "https://example.com/thing.zip", "size": len(BODY), "sha256": hashlib.sha256(BODY).hexdigest()}


class Reply(io.BytesIO):
    def __init__(self, body, status):
        super().__init__(body)
        self.status = status


def server(*bodies, ranges=True):
    """Each entry answers one request: how many bytes to give before hanging up, or other bytes to send."""
    seen, queue = [], list(bodies)

    def opener(request, timeout):
        start = int((request.get_header("Range") or "bytes=0-")[6:-1])
        seen.append(start)
        give = queue.pop(0)
        body = give if isinstance(give, bytes) else BODY[start if ranges else 0:][:give]
        return Reply(body, 206 if start and ranges else 200)

    return opener, seen


def get(tmp_path, opener):
    return setup.download(PART, tmp_path, opener=opener, sleep=lambda s: None)


def test_an_interrupted_download_carries_on_where_it_stopped(tmp_path):
    opener, seen = server(3000, 10**9)
    assert get(tmp_path, opener).read_bytes() == BODY
    assert seen == [0, 3000]


def test_a_server_that_cannot_resume_starts_over(tmp_path):
    opener, _ = server(3000, 10**9, ranges=False)
    assert get(tmp_path, opener).read_bytes() == BODY


def test_a_damaged_download_is_thrown_away_and_tried_again(tmp_path):
    opener, seen = server(b"x" * len(BODY), 10**9)
    assert get(tmp_path, opener).read_bytes() == BODY
    assert seen == [0, 0]


def test_a_file_that_never_matches_is_never_kept(tmp_path):
    opener, _ = server(*[b"x" * len(BODY)] * setup.TRIES)
    with pytest.raises(setup.SetupError, match="checksum"):
        get(tmp_path, opener)
    assert not (tmp_path / "thing.zip").exists()


def test_archives_cannot_write_outside_their_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(setup.sys, "platform", "linux")
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../outside.txt", "no")
    with pytest.raises(setup.SetupError):
        setup.unpack(bad, tmp_path / "in")
    tar = tmp_path / "bad.tar.gz"
    with tarfile.open(tar, "w:gz") as t:
        info = tarfile.TarInfo("../outside.txt")
        info.size = 2
        t.addfile(info, io.BytesIO(b"no"))
    # Setup brings its own Python 3.12. One from before mid-2023 has no filter for bad archives, and must unpack nothing.
    with pytest.raises(tarfile.TarError if hasattr(tarfile, "tar_filter") else TypeError):
        setup.unpack(tar, tmp_path / "in")
    assert not (tmp_path / "outside.txt").exists()


def test_the_permission_borrowing_switches_are_turned_off(tmp_path):
    binary = tmp_path / "electron"
    binary.write_bytes(b"head" + setup.SENTINEL + bytes([1, 8]) + b"11111111" + b"tail")
    setup.set_fuses(binary)
    assert binary.read_bytes() == b"head" + setup.SENTINEL + bytes([1, 8]) + b"00001111" + b"tail"


def test_every_download_is_pinned_and_from_an_official_place():
    official = ("https://github.com/electron/", "https://nodejs.org/", "https://github.com/desktop/dugite-native/",
                "https://github.com/git-for-windows/", "https://github.com/openai/codex/", "https://github.com/astral-sh/",
                "https://conda.anaconda.org/conda-forge/")
    systems = json.loads((SETUP / "manifest.json").read_text())["systems"]
    rows = [r.split("\t") for r in (SETUP / "python.tsv").read_text().splitlines()]
    assert set(systems) == {r[0] for r in rows} == {"windows-x64", "linux-x64", "macos-arm64", "macos-x64"}
    parts = [(p["url"], p["sha256"]) for s in systems.values() for p in s.values()] + [(r[1], r[2]) for r in rows]
    for url, sha in parts:
        assert url.startswith(official) and len(sha) == 64
    for lock in SETUP.glob("locks/*.txt"):
        names = [line for line in lock.read_text().splitlines() if "==" in line]
        assert names and lock.read_text().count("--hash=sha256:") >= len(names)
        # Setup installs wheels only, and these have none; nothing Skyhop uses needs them.
        assert not [n for n in names if n.startswith(("evdev", "mouseinfo", "python3-xlib"))]
        assert any(n.startswith("jeepney") for n in names) == (lock.name == "linux-x64.txt")


@pytest.mark.skipif(not hasattr(tarfile, "tar_filter"), reason="setup brings its own Python 3.12, which can filter archives")
def test_linux_gets_a_sound_library_of_its_own(tmp_path):
    root, voice = tmp_path / "root", tmp_path / "voice"
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:bz2") as t:
        for name, body in (("lib/libportaudio.so.2.0.0", b"library"), ("info/licenses/LICENSE.txt", b"licence")):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            t.addfile(info, io.BytesIO(body))
        link = tarfile.TarInfo("lib/libportaudio.so.2")
        link.type, link.linkname = tarfile.SYMTYPE, "libportaudio.so.2.0.0"
        t.addfile(link)
    body = archive.getvalue()
    part = {"label": "PortAudio", "url": "https://example.com/portaudio.tar.bz2", "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    (root / "setup").mkdir(parents=True)
    (root / "setup" / "manifest.json").write_text(json.dumps({"systems": {"linux-x64": {"portaudio": part}, "windows-x64": {}}}))
    (tmp_path / "portaudio.tar.bz2").write_bytes(body)  # downloaded already
    setup.fetch_tool(root, "linux-x64", "portaudio", voice, tmp_path)
    assert {p.name: p.read_bytes() for p in (voice / "portaudio").iterdir()} == {"libportaudio.so.2": b"library", "LICENSE.txt": b"licence"}
    setup.fetch_tool(root, "windows-x64", "portaudio", tmp_path / "other", tmp_path)  # its packages bring one
    assert not list((tmp_path / "other").iterdir())
