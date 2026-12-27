"""Run Skyhop's setup and show how far it is.

    setup.py --root R --system S --stage D --stamp X            build the runtime, with a bar in the terminal
    setup.py ... --events                                       the same, as JSON lines for the setup window
    setup.py --root R --system S --stage D --tool codex         fetch one optional extra

Only the standard library is used: nothing is installed yet when this starts.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # leave no extra files on the drive

import argparse  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I leaves this folder out

import build  # noqa: E402
from progress import Progress, TerminalBar  # noqa: E402

EVERY = 0.1  # seconds between two events about the same step


def tidy(cache: Path, parts: dict) -> None:
    """Keep the downloads this version uses, so that an update need not fetch them again. Drop all others."""
    keep = {"python.tar.gz", *(parts[k]["url"].rsplit("/", 1)[1].replace("%2B", "+") for k in ("electron", "node", "git"))}
    for entry in cache.iterdir() if cache.is_dir() else ():
        if entry.name not in keep and entry.is_file():
            entry.unlink(missing_ok=True)


class Events:
    """Reports as JSON lines, for the window."""

    def __init__(self) -> None:
        self.step, self.at = "", 0.0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def send(self, **event) -> None:
        print(json.dumps(event), flush=True)

    def report(self, step: str, share: float, label: str) -> None:
        now = time.monotonic()
        if step == self.step and now - self.at < EVERY and share < 1:
            return
        self.step, self.at = step, now
        self.send(step=step, share=round(share, 4), label=label)


def arguments(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--system", required=True)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--stamp", default="")
    parser.add_argument("--tool", help="fetch one extra tool into --stage instead of building the runtime")
    parser.add_argument("--events", action="store_true")
    return parser.parse_args(argv)


def explain(error: Exception) -> str:
    if isinstance(error, build.SetupError):
        return str(error)
    if isinstance(error, subprocess.CalledProcessError):
        detail = error.stderr or b""
        return f"A setup step failed: {detail.decode(errors='replace')[-600:] if isinstance(detail, bytes) else detail[-600:]}"
    if isinstance(error, OSError):
        return f"Could not write to the drive or this computer: {error.strerror or error}. Check that the drive is still connected."
    raise error


def main(argv=None) -> int:
    args = arguments(argv)
    home = args.root / "runtime" / args.system
    own = os.environ.get("SKYHOP_DOWNLOADS")
    cache = Path(own) if own else home / "downloads"
    show = None
    try:
        if args.tool:
            build.fetch_tool(args.root, args.system, args.tool, args.stage, cache)
            return 0
        parts = json.loads((args.root / "setup" / "manifest.json").read_text(encoding="utf-8"))["systems"][args.system]
        progress = Progress(parts, args.system)
        os.environ.setdefault("SKYHOP_KEEP_DOWNLOADS", "1")  # build.py would drop each one after unpacking it
        show = Events() if args.events else TerminalBar(progress)
        with show:
            build.build(args.root, args.system, args.stage, cache, show.report)
            progress.finish()
        if not own:
            tidy(cache, parts)
        (home / "ready.txt").write_text(args.stamp + "\n", encoding="utf-8")
    except (build.SetupError, subprocess.CalledProcessError, OSError) as e:
        if isinstance(show, Events):
            show.send(error=explain(e))
        else:
            print(f"\n  {explain(e)}\n", file=sys.stderr)
        return 1
    if isinstance(show, Events):
        show.send(done=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n  Stopped. Start Skyhop again to carry on.", file=sys.stderr)
        raise SystemExit(130) from None
