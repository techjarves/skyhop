"""Find and start apps on Linux by the names people say, from the desktop entries that the app menu shows too.

Those of apps installed as a Snap or a Flatpak are in folders of their own.
"""

from __future__ import annotations

import locale
import os
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

ALIASES = {
    "chrome": "google chrome", "edge": "microsoft edge", "vs code": "visual studio code", "vscode": "visual studio code",
    "file explorer": "files", "file manager": "files", "explorer": "files", "command prompt": "terminal", "notepad": "text editor",
}
BROWSER = {"browser", "web browser", "internet", "default browser"}
USUAL = ("/usr/local/share", "/usr/share", "/var/lib/flatpak/exports/share", "/var/lib/snapd/desktop")
CODES = re.compile(r"%[a-zA-Z]")  # where a file or an icon would go in a command
KEEP_SECONDS = 60.0
STARTS_SECONDS = 2.0  # what goes wrong when starting an app does so at once

_kept: tuple[float, list["Entry"]] = (0.0, [])


@dataclass(frozen=True)
class Entry:
    path: str
    names: tuple[str, ...]  # in English and in the user's language, in lower case
    kinds: tuple[str, ...]  # what it is, such as "web browser"
    command: str

    @property
    def id(self) -> str:
        return Path(self.path).stem.lower()

    @property
    def program(self) -> str:
        try:
            words = shlex.split(self.command)
        except ValueError:
            return ""
        return os.path.basename(words[0]).lower() if words else ""


def folders() -> list[Path]:
    own = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    shared = [p for p in os.environ.get("XDG_DATA_DIRS", "").split(":") if p]
    every = [own, str(Path.home() / ".local/share/flatpak/exports/share"), *shared, *USUAL]
    return [Path(p) / "applications" for p in dict.fromkeys(os.path.normpath(p) for p in every)]


def read(path: Path) -> Entry | None:
    """What the app menu shows for this file; None when it shows nothing."""
    found: dict[str, str] = {}
    inside = False
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("["):
            inside = line.strip() == "[Desktop Entry]"
        elif inside and "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            found.setdefault(key.strip(), value.strip())
    if found.get("Type") != "Application" or "true" in (found.get("NoDisplay", "").lower(), found.get("Hidden", "").lower()):
        return None
    language = (locale.getlocale()[0] or os.environ.get("LANG", "")).split(".")[0]

    def said(key: str) -> tuple[str, ...]:
        keys = (key, f"{key}[{language}]", f"{key}[{language.split('_')[0]}]")
        return tuple(dict.fromkeys(found[k].lower() for k in keys if found.get(k)))

    return Entry(str(path), said("Name"), said("GenericName"), found.get("Exec", ""))


def entries() -> list[Entry]:
    global _kept
    stamp, kept = _kept
    if kept and time.monotonic() - stamp < KEEP_SECONDS:
        return kept
    seen: set[str] = set()
    found = []
    for folder in folders():
        for path in sorted(folder.rglob("*.desktop")) if folder.is_dir() else ():
            name = path.relative_to(folder).as_posix()
            if name in seen:  # the user's own file stands in for the shared one
                continue
            seen.add(name)
            try:
                entry = read(path)
            except OSError:
                continue
            if entry is not None:
                found.append(entry)
    _kept = (time.monotonic(), found)
    return found


def _default_browser() -> str | None:
    try:
        name = subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return next((e.path for e in entries() if name and os.path.basename(e.path) == name), None)


def _score(entry: Entry, name: str) -> int:
    """How well the app fits the name; 0 for not at all. A wrong app is worse than none, so no part of a word counts."""
    words = name.split()
    if name in entry.names:
        return 5
    if name == entry.id or name == entry.id.rsplit(".", 1)[-1]:
        return 4
    for said in entry.names:
        parts = re.findall(r"[\w+.-]+", said)
        if parts[:len(words)] == words or parts[-len(words):] == words:
            return 3
    return 2 if name == entry.program else 1 if name in entry.kinds else 0


def find(spoken: str) -> str | None:
    """The desktop entry of the app called that, or None."""
    from skyhop.apps import _spoken_name

    said = re.sub(r"\s+", " ", spoken.lower()).strip(" .!")
    name = _spoken_name(spoken)
    if not name:
        return None
    if said in BROWSER or name in BROWSER:
        return _default_browser()
    for wanted in dict.fromkeys((said, name, ALIASES.get(name, name))):
        scored = [(_score(entry, wanted), -len(entry.names[0]) if entry.names else 0, entry.path) for entry in entries()]
        best = max(scored, default=(0, 0, ""), key=lambda s: s[:2])
        if best[0]:
            return best[2]
    return None


def _run(command: list[str], what: str) -> None:
    """Start it on its own, and raise when it fails at once. Its words must not end up among the engine's."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("SKYHOP_")}
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True, env=env, cwd=Path.home())
    try:
        code = process.wait(STARTS_SECONDS)
    except subprocess.TimeoutExpired:  # it runs
        return
    if code:
        raise RuntimeError(f"{what} did not open")


def start(path: str) -> None:
    entry = next(e for e in entries() if e.path == path)
    name = entry.names[0] if entry.names else entry.id
    if shutil.which("gio"):
        _run(["gio", "launch", path], name)
    elif shutil.which("gtk-launch"):
        _run(["gtk-launch", Path(path).stem], name)
    else:
        _run([word for word in shlex.split(entry.command) if not CODES.fullmatch(word)], name)


def open_target(target: str) -> None:
    """Open an app by its name or its entry, or a file by its full path."""
    if any(entry.path == target for entry in entries()):  # only one from the menu: another file like it is just a file
        return start(target)
    path = os.path.expanduser(target)
    if os.path.isabs(path):
        if not os.path.exists(path):
            raise ValueError(f"there is no {target!r} on this computer")
        return _run(["xdg-open", path], target)
    found = find(target)
    if found is None:  # never guess: a wrong app is worse than asking
        raise ValueError(f"no app called {target!r} on this computer")
    start(found)
