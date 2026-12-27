"""The words that call Skyhop, "Hey Sky" unless the user chose others."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from skyhop import heard

DEFAULT = "Hey Sky"
MIN_LETTERS, MAX_LETTERS, MAX_WORDS = 5, 30, 4
GREETING = r"(?:hey|hay|hei|hi|hello|ok|okay)"  # one is often written down as another
WRITTEN = {**dict.fromkeys(("hey", "hi", "hello", "ok", "okay"), GREETING), "sky": r"(?:sky|skye|skai|skies)"}
GAP = r"[\s,.!-]*"


def clean(phrase) -> str:
    """The phrase as it is saved, or a ValueError the user can act on."""
    kept = (c if c == "'" or unicodedata.category(c)[0] in "LMN" else " " for c in str(phrase or "").replace("\u2019", "'"))
    words = "".join(kept).split()
    said = " ".join(words)
    if not words:
        return DEFAULT
    if sum(map(len, words)) < MIN_LETTERS:
        raise ValueError("That is too short to hear reliably. Use two words, such as “Hey Sky”.")
    if len(words) > MAX_WORDS or len(said) > MAX_LETTERS:
        raise ValueError("Use one to four short words.")
    if heard.is_order(said) or heard.is_stop(said) or heard.verdict(said)[0] is not None:
        raise ValueError("That is something you may say as a command. Use other words, such as “Hey Sky”.")
    return said


@lru_cache(maxsize=8)
def _pattern(phrase: str) -> re.Pattern:
    words = phrase.lower().split()
    spoken = GAP.join(WRITTEN.get(word, re.escape(word)) for word in words)
    # Two words are rare enough to count anywhere: a video may be talking when the user starts. One word counts
    # only where a sentence begins. "Hey Sky, play it" is often written "Hey Skyplay it".
    start = r"(?<!\w)" if len(words) > 1 else r"(?:^|(?<=[.!?]))\W*(?:(?:um+|uh+|oh|and|so|well)\W+)?"
    return re.compile(rf"{start}{spoken}(?=(?:{heard.VERBS})\b|(?!\w))[\s,.!?:;-]*(.*)$", re.I | re.S)


def after(phrase: str, text: str) -> str | None:
    """What was said to Skyhop after its name; empty when that is all; None when it was not called."""
    called = _pattern(phrase).search(text.replace("\u2019", "'"))
    return called.group(1).strip() if called is not None else None
