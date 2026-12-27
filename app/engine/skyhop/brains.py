"""The AI that works a task. There can be two: a quick one for small things, and a careful one for the rest."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

SMALL_WORDS = 12
QUESTION_WORDS = 25
_QUESTION = re.compile(r"^\s*(?:what|where|who|when|why|which|how|is|are|does|do|can you (?:see|tell|explain))\b", re.I)
_MANY = re.compile(r"[,;\n]|\b(?:and|then|after|before|until|every|each|all)\b", re.I)


@dataclass
class Brain:
    client: Any
    model: str | None
    relative: bool = False  # gives positions from 0 to 1000 instead of in screenshot pixels
    name: str = ""  # as History shows it


def small(text: str) -> bool:
    """A guess from the words alone, so it costs no time. A small-looking task that drags on is handed over anyway."""
    words = len(text.split())
    if _QUESTION.match(text):
        return words <= QUESTION_WORDS
    return words <= SMALL_WORDS and _MANY.search(text) is None
