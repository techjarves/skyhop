"""Tells a voice from other sounds by its pitch.

A vowel repeats itself 70 to 400 times a second; a key press, a door or a fan does not. Loudness alone
takes typing for speech. One look at 70 ms of sound costs about 0.1 ms, so it can run on the audio thread.
A whisper has no pitch: it is not heard.
"""

from __future__ import annotations

RATE = 16000
WINDOW, HOP = 640, 160  # 40 ms, looked at every 10 ms
LOW, HIGH = RATE // 400, RATE // 70  # how far apart the repeats of a voice are, in samples
SAME = 0.6  # how alike two repeats are, 0..1
SOFTEST = 0.004  # RMS, 0..1: anything quieter is the room
ENOUGH = 0.5  # the share of looks at a block that find a pitch
KEEP = WINDOW - HOP  # samples of the block before that a look needs


class Pitch:
    """Fed one block of sound after another, says of each whether a voice is in it."""

    def __init__(self) -> None:
        import numpy as np

        self._np = np
        self._before = np.zeros(KEEP, dtype=np.float32)
        self._shape = np.hanning(WINDOW).astype(np.float32)
        own = np.fft.irfft(np.abs(np.fft.rfft(self._shape, 2 * WINDOW)) ** 2)[: HIGH + 1]
        self._fade = own / own[0]  # what the window itself does to the likeness of far repeats

    def voiced(self, block) -> bool:
        """`block`: samples from -1 to 1."""
        np = self._np
        sound = np.concatenate([self._before, block])
        self._before = sound[-KEEP:]
        if len(sound) < WINDOW:
            return False
        looks = np.lib.stride_tricks.sliding_window_view(sound, WINDOW)[::HOP] * self._shape
        looks = looks - looks.mean(axis=1, keepdims=True)
        loud = np.sqrt((looks**2).mean(axis=1)) > SOFTEST
        if not loud.any():
            return False
        spectrum = np.abs(np.fft.rfft(looks, 2 * WINDOW)) ** 2
        repeats = np.fft.irfft(spectrum)[:, : HIGH + 1]
        alike = repeats / np.maximum(repeats[:, :1], 1e-9) / self._fade
        return bool((loud & (alike[:, LOW:].max(axis=1) > SAME)).mean() >= ENOUGH)
