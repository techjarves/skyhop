"""The ChatGPT plan: fetch OpenAI's official Codex program, and let the user sign in with it.

Codex keeps the sign-in in the user's own folder on this computer. Skyhop never reads or copies it.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Callable

from skyhop.bridges import find_exe

LOGIN_TIMEOUT = 300
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def status() -> dict:
    exe = find_exe("codex")
    if exe is None:
        return {"installed": False, "signed_in": False}
    try:
        done = subprocess.run([exe, "login", "status"], capture_output=True, timeout=30, creationflags=HIDDEN)
    except (OSError, subprocess.TimeoutExpired):
        return {"installed": True, "signed_in": False}
    return {"installed": True, "signed_in": done.returncode == 0}


def install(progress: Callable[[str], None] = lambda text: None) -> None:
    progress("Downloading the ChatGPT connection")
    fetch("codex", os.environ.get("SKYHOP_TOOLS"))


def fetch(tool: str, target: str | None) -> None:
    """Fetch an optional extra with the same pinned checks as Skyhop's own setup."""
    root, system = os.environ.get("SKYHOP_ROOT"), os.environ.get("SKYHOP_SYSTEM")
    if not (root and system and target):
        raise RuntimeError("This works only when Skyhop is started from its USB folder")
    done = subprocess.run([sys.executable, "-I", str(Path(root) / "setup" / "setup.py"), "--root", root,
                           "--system", system, "--tool", tool, "--stage", target],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=HIDDEN)
    if done.returncode:
        raise RuntimeError(" ".join(done.stderr.split())[-300:] or "The download did not finish")


def login() -> None:
    """Codex opens the user's browser at OpenAI's own sign-in page and waits for it to finish."""
    exe = find_exe("codex")
    if exe is None:
        raise RuntimeError("The ChatGPT connection is not downloaded yet")
    try:
        done = subprocess.run([exe, "login"], capture_output=True, timeout=LOGIN_TIMEOUT, creationflags=HIDDEN)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Signing in took too long. Try again.") from None
    if done.returncode:
        raise RuntimeError("The sign-in was not finished. Try again.")
