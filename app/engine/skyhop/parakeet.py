"""Speech to text on this PC with NVIDIA Parakeet TDT 0.6B v3, run by ONNX Runtime on the CPU.

It hears commands better than Whisper base.en and is about as quick (see the README for
the numbers). The model is about 670 MB: it is fetched once, in the background, from one
pinned revision, and every file is checked against its SHA-256 before it is used. Until
then the engine keeps using Whisper. After that nothing leaves the PC to transcribe.
Needs the voice extra (onnx-asr).
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import shutil
import threading
import time
import unicodedata
import urllib.request
import wave
from pathlib import Path
from typing import Callable

from skyhop.config import config_dir

log = logging.getLogger("skyhop.parakeet")

NAME = "parakeet-tdt-0.6b-v3"
REPO = "istupakov/parakeet-tdt-0.6b-v3-onnx"
REVISION = "12905fe4f1766394867ef901b8ef4673a1f4fe2b"
FILES = {  # name: (bytes, sha256); every size and hash below was checked against this revision
    "config.json": (221, "eaab520009b972fb278a2ecdadb80661031aac7d14cda8b23b6a89eefe1ddd1c"),
    "vocab.txt": (93939, "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"),
    "decoder_joint-model.int8.onnx": (30045854, "f47653b884df8e3ff8fb8153140398c2e3cbc76ef90d1265e2051041e6822c2c"),
    "encoder-model.int8.onnx": (636386400, "e8d4ad9e39f32d3fa75d7b688bd125fb9e4e471f84ef633254d8407982c80642"),
}
THREADS = 4  # more threads were no faster, measured
SAMPLE_RATE = 16000
CHUNK = 1 << 18  # small enough that progress moves on a slow connection
TRIES = 6
SPARE = 50_000_000  # room to leave on the drive
# The model's languages that are not written in Latin letters. It guesses the language anew each time, and can hear
# "open YouTube" as Russian and spell it so.
ALPHABETS = {"CYRILLIC": {"bg", "ru", "uk", "be", "sr", "mk", "kk", "ky", "mn", "tg"}, "GREEK": {"el"}}


def folder() -> Path:
    root = os.environ.get("SKYHOP_MODELS_DIR")
    base = Path(root).expanduser() if root else config_dir() / "models"
    return base / "parakeet-tdt-0.6b-v3-int8"


def runtime_available() -> bool:
    try:
        import onnx_asr  # noqa: F401

        return True
    except Exception:
        return False


def installed() -> bool:
    return all((folder() / name).is_file() and (folder() / name).stat().st_size == size
               for name, (size, _) in FILES.items())


def _open(url: str | urllib.request.Request):
    return urllib.request.urlopen(url, timeout=60)  # a dead connection is noticed, not waited on forever


def install(opener: Callable = _open, on_bytes: Callable[[int, int], None] = lambda done, total: None,
            sleep: Callable[[float], None] = time.sleep) -> None:
    """Fetch every missing file, carrying on where an earlier try stopped. A file that fails its hash is never kept."""
    folder().mkdir(parents=True, exist_ok=True)
    total = sum(size for size, _ in FILES.values())
    before = 0  # the files already dealt with
    for name, (size, sha) in FILES.items():
        dest = folder() / name
        if not (dest.is_file() and dest.stat().st_size == size):
            _fetch(name, size, sha, opener, lambda done, before=before: on_bytes(before + done, total), sleep)
            log.info("speech model: %s fetched", name)
        before += size
        on_bytes(before, total)


def _fetch(name: str, size: int, sha: str, opener: Callable, on_done: Callable[[int], None],
           sleep: Callable[[float], None]) -> None:
    dest = folder() / name
    part = dest.with_name(dest.name + ".part")
    url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{name}"
    have = part.stat().st_size if part.is_file() else 0
    free = shutil.disk_usage(folder()).free
    if free < size - have + SPARE:
        raise RuntimeError(f"Voice needs {(size - have + SPARE) / 1e6:.0f} MB free where Skyhop is kept, and there are {free / 1e6:.0f} MB")
    for attempt in range(TRIES):
        have = part.stat().st_size if part.is_file() else 0
        if have > size:
            part.unlink()
            have = 0
        try:
            if have < size:
                request = urllib.request.Request(url, headers={"Range": f"bytes={have}-"}) if have else url
                with opener(request) as response:
                    if getattr(response, "status", 200) != 206:
                        have = 0  # the server sent it all again
                    with open(part, "ab" if have else "wb") as out:
                        while chunk := response.read(CHUNK):
                            out.write(chunk)
                            have += len(chunk)
                            on_done(min(have, size))
        except OSError:  # includes a dropped connection, a timeout and an address that can't be reached
            if attempt + 1 == TRIES:
                raise
            sleep(2 ** attempt)
            continue
        if have < size and attempt + 1 < TRIES:  # the connection closed early; what came is kept
            sleep(2 ** attempt)
            continue
        with open(part, "rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else hashlib.sha256(file.read()).hexdigest()
        if digest != sha:
            part.unlink()
            raise RuntimeError(f"{name} did not match its checksum; not using it")
        part.replace(dest)  # only a file that passed the check gets its name, so installed() trusts sizes
        return


def unused_alphabets(languages: str) -> tuple[str, ...]:
    """The alphabets none of this computer's languages ("en-IN,ru-RU") use; none when its languages aren't known."""
    own = {tag.strip().lower().replace("_", "-").split("-")[0] for tag in languages.split(",") if tag.strip()}
    return tuple(name for name, users in ALPHABETS.items() if own and not own & users)


def leave_out(model, alphabets: tuple[str, ...]) -> None:
    """Never let the model pick a letter of these alphabets: it writes the next best, which is what was said."""
    import numpy as np

    def foreign(token: str) -> bool:
        return any(c.isalpha() and unicodedata.name(c, "").startswith(alphabets) for c in token)

    banned = np.array([i for i, token in model._vocab.items() if foreign(token)], dtype=np.int64)
    decode = model._decode

    def without(*args):
        scores, step, state = decode(*args)
        scores = scores.copy()
        scores[banned] = -np.inf
        return scores, step, state

    model._decode = without


class Parakeet:
    """The same interface as voice.LocalWhisper: warm(), then transcribe(wav)."""

    def __init__(self) -> None:
        self.name = NAME
        self._asr = None
        self._lock = threading.Lock()

    def load(self):
        with self._lock:
            if self._asr is None:
                import onnx_asr
                import onnxruntime as ort

                options = ort.SessionOptions()
                options.intra_op_num_threads = min(THREADS, os.cpu_count() or 1)
                # Intel and AMD processors without VNNI (most from before 2020) overflow in this kind of model, and it
                # hears "his sky, old and my call". This makes them count exactly; the others take no notice of it.
                options.add_session_config_entry("session.x64quantprecision", "1")
                self._asr = onnx_asr.load_model("nemo-conformer-tdt", str(folder()), quantization="int8",
                                                sess_options=options, providers=["CPUExecutionProvider"])
                alphabets = unused_alphabets(os.environ.get("SKYHOP_LANGUAGES", ""))
                if alphabets:
                    try:
                        leave_out(self._asr.asr, alphabets)
                    except AttributeError:  # another release of onnx-asr; it still hears, in any alphabet
                        log.warning("could not limit the alphabets", exc_info=True)
            return self._asr

    def warm(self) -> None:
        import numpy as np

        self.load().recognize(np.zeros(SAMPLE_RATE, dtype=np.float32), sample_rate=SAMPLE_RATE)

    def transcribe(self, wav: bytes) -> str:
        import numpy as np

        with wave.open(io.BytesIO(wav)) as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        if pcm.size < SAMPLE_RATE // 4:  # under a quarter second: nothing said
            return ""
        return str(self.load().recognize(pcm.astype(np.float32) / 32768.0, sample_rate=SAMPLE_RATE)).strip()
