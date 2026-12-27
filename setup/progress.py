"""How far setup is, as one number, and the one-line bar that shows it in a terminal."""

from __future__ import annotations

import math
import shutil
import sys
import threading
import time
from collections import deque

SPEED = 3.0  # MB in a second: what a step's seconds are worth next to a download, until the real speed is known
# Seconds each step takes that can't say how far it is, measured on an ordinary laptop with a USB drive.
SECONDS = {"unpack:electron": 4, "unpack:node": 4, "unpack:git": 4, "packages": 20, "prepare": 8, "save": 15}
WINDOWS = {"unpack:electron": 8, "unpack:node": 25, "unpack:git": 12, "packages": 45, "prepare": 15, "save": 0}
ORDER = ("download:electron", "unpack:electron", "download:node", "unpack:node", "download:git", "unpack:git",
         "packages", "prepare", "save")
RESUMED = 60.0  # MB in a second
ENOUGH = 4.0  # seconds of downloading before its speed says anything
RECENT = 4.0  # seconds the shown speed looks back
STALLED = 6.0  # seconds without anything arriving before setup says so
PHASES = {"packages": 1, "prepare": 1, "save": 1}  # which of the window's steps this is; the downloads are the first


class Progress:
    """Turns reports about single steps into one share of the whole that only ever grows."""

    def __init__(self, parts: dict, system: str, clock=time.monotonic) -> None:
        self.clock = clock
        self.seconds = WINDOWS if system.startswith("windows") else SECONDS
        self.size = {f"download:{k}": p["size"] / 1e6 for k, p in parts.items() if f"download:{k}" in ORDER}
        weight = {s: self.size[s] if s in self.size else self.seconds[s] * SPEED for s in ORDER}
        total = sum(weight.values())
        self.weight = {s: w / total for s, w in weight.items()}
        self.step, self.label, self.done = ORDER[0], "Starting", 0.0
        self.since = clock()
        self.first = 0.0  # what an earlier try had already downloaded of this file
        self.best = 0.0
        self.received = self.spent = 0.0  # megabytes and seconds of this run's finished downloads
        self.arrived: deque[tuple[float, float]] = deque()  # when, and how many megabytes of this file were there

    def report(self, step: str, share: float, label: str) -> None:
        now = self.clock()
        if step != self.step:
            if self.step in self.size and self.done > self.first:
                self.received += (1 - self.first) * self.size[self.step]
                self.spent += now - self.since
            self.step, self.since, self.first, self.done = step, now, share, 0.0
            self.arrived.clear()
        elif self.done == 0 and share * self.size.get(step, 0) > RESUMED * (now - self.since):
            self.first = share  # more than any connection brings: carried on from an earlier try
            self.arrived.clear()
        self.label, self.done = label, max(self.done, share)
        have = share * self.size.get(step, 0)
        if have and (not self.arrived or have != self.arrived[-1][1]):
            self.arrived.append((now, have))
            while len(self.arrived) > 2 and now - self.arrived[1][0] > RECENT:
                self.arrived.popleft()

    def position(self) -> float:
        """From 0 to 1. A step that can't say how far it is moves on by the clock, ever slower, never to its end."""
        done = self.done
        if self.step in self.seconds and done < 1:
            expected = max(self.seconds[self.step], 1)
            done = max(done, 0.95 * (1 - math.exp(-1.2 * (self.clock() - self.since) / expected)))
        before = sum(self.weight[s] for s in ORDER[:ORDER.index(self.step)])
        self.best = max(self.best, min(before + self.weight[self.step] * done, 1.0))
        return self.best

    def finish(self) -> None:
        self.best, self.label = 1.0, "Done"

    @property
    def phase(self) -> int:
        return 2 if self.best >= 1 else PHASES.get(self.step, 0)

    def detail(self) -> str:
        """How much of this download is there and how fast it comes; empty for steps that download nothing."""
        size, now = self.size.get(self.step), self.clock()
        if not size or self.done >= 1 or self.best >= 1:
            return ""
        if not self.arrived:
            return "Connecting…" if now - self.since > 1 else ""
        amount = f"{self.done * size:.0f} of {size:.0f} MB"
        if now - self.arrived[-1][0] > STALLED:
            return f"{amount}, waiting for the connection"
        (start, had), (_, have) = self.arrived[0], self.arrived[-1]
        if now - start < 1:
            return amount
        speed = (have - had) / (now - start)
        return f"{amount} at " + (f"{speed:.1f} MB/s" if speed >= 1 else f"{speed * 1000:.0f} KB/s")

    def left(self) -> str:
        """About how long it still takes, in words; empty while nobody can tell."""
        now, received, spent = self.clock(), self.received, self.spent
        at = ORDER.index(self.step)
        megabytes = sum(self.size.get(s, 0) for s in ORDER[at + 1:])
        seconds = sum(self.seconds.get(s, 0) for s in ORDER[at + 1:])
        if self.step in self.size:
            received += (self.done - self.first) * self.size[self.step]
            spent += now - self.since
            megabytes += (1 - self.done) * self.size[self.step]
        else:
            seconds += max(self.seconds[self.step] - (now - self.since), 2)
        if megabytes:
            if spent < ENOUGH or received <= 0:
                return ""
            seconds += megabytes * spent / received
        if seconds < 50:
            return "less than a minute left"
        minutes = max(round(seconds / 60), 1)
        return f"about {minutes} minute{'s' if minutes > 1 else ''} left"


def line(share: float, label: str, columns: int, blocks: bool = True) -> str:
    """One line that always fits, so it can be drawn over again: bar, percentage, and as much text as there is room."""
    room = max(columns - 1, 12)  # the last column stays free: writing in it would move some terminals to the next line
    size = max(min(room // 3, 30), 8)
    full = int(share * size + 1e-9)
    bar = ("█" if blocks else "#") * full + ("░" if blocks else "-") * (size - full)
    start = f"  {bar} {int(share * 100 + 1e-9):3d}%"
    space = room - len(start) - 2
    if space >= 4 and label:
        start += "  " + (label if len(label) <= space else label[: space - 1].rstrip() + ("…" if blocks else "."))
    return start[:room].ljust(room)


class TerminalBar:
    """Draws the bar over itself ten times a second; a plain list of steps when nobody is watching."""

    def __init__(self, progress: Progress, out=None) -> None:
        self.progress, self.out = progress, out or sys.stdout
        self.live = self.out.isatty()
        self.stop = threading.Event()
        self.said = ""
        try:
            "█░…".encode(self.out.encoding or "ascii")
            self.blocks = True
        except (UnicodeEncodeError, LookupError):
            self.blocks = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        if self.live:
            self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        if self.live:
            self.thread.join()
            self.draw()
            self.out.write("\n")
            self.out.flush()

    def report(self, step: str, share: float, label: str) -> None:
        self.progress.report(step, share, label)
        if not self.live and label != self.said:
            self.said = label
            print(f"  {label}", file=self.out, flush=True)

    def draw(self) -> None:
        columns = shutil.get_terminal_size((80, 24)).columns
        p = self.progress
        share = p.position()
        words = ", ".join(w for w in (p.label, p.detail(), "" if share >= 1 else p.left()) if w)
        if not self.blocks:
            words = words.replace("…", "...")
        self.out.write("\r" + line(share, words, columns, self.blocks))
        self.out.flush()

    def _run(self) -> None:
        while not self.stop.wait(0.1):
            self.draw()
