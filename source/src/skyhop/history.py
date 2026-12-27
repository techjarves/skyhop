"""The tasks Skyhop did, kept on the drive so Home and History can show and replay them.

Only words and positions are kept, never a picture of the screen, and never what was typed into a field:
that can be a password or a message. A position is a share of the screen, 0..1, so a replay fits any size.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path

from skyhop.config import config_dir

log = logging.getLogger("skyhop.history")

MAX_TASKS = 200
MAX_STEPS = 200  # of one task
MAX_WORDS = 2000  # of an answer or a title


def history_file() -> Path:
    return config_dir() / "history.json"


class History:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: list[dict] | None = None  # newest first; read from the drive when first asked for

    def _load(self) -> list[dict]:
        if self._tasks is None:
            try:
                data = json.loads(history_file().read_text(encoding="utf-8"))
                self._tasks = [t for t in data["tasks"] if isinstance(t, dict) and t.get("id") and t.get("title")]
            except FileNotFoundError:
                self._tasks = []
            except (OSError, ValueError, KeyError, TypeError):  # half written or edited by hand: start again
                log.warning("could not read the history", exc_info=True)
                self._tasks = []
        return self._tasks

    def _save(self) -> None:
        path = history_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh = path.with_suffix(".new")
        fd = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "tasks": self._tasks}, f, ensure_ascii=False)
        os.replace(fresh, path)  # in one step, so pulling out the drive never leaves half a file

    def add(self, task: dict) -> None:
        """Keep a finished task. A drive that is full or gone must not turn a finished task into a failed one."""
        with self._lock:
            tasks = self._load()
            tasks.insert(0, task)
            del tasks[MAX_TASKS:]
            try:
                self._save()
            except OSError:
                log.warning("could not save the history", exc_info=True)

    def list(self, limit: int = MAX_TASKS) -> list[dict]:
        with self._lock:
            return self._load()[:limit]

    def titles(self, limit: int) -> list[str]:
        """What was asked for lately, each once, for the suggestions."""
        with self._lock:
            return list(dict.fromkeys(t["title"] for t in self._load()))[:limit]

    def remove(self, task_id: str) -> None:
        with self._lock:
            self._tasks = [t for t in self._load() if t["id"] != task_id]
            self._save()

    def clear(self) -> None:
        with self._lock:
            self._tasks = []
            history_file().unlink(missing_ok=True)


def new_task(title: str, ai: str = "") -> dict:
    return {"id": uuid.uuid4().hex[:12], "title": title[:MAX_WORDS], "at": round(time.time()), "ai": ai,
            "steps": [], "outcome": "done", "answer": "", "seconds": 0, "shape": 1.6}
