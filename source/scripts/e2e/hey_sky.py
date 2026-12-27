"""Plays made-up speech, typing and pauses to Skyhop's ears at normal speed, and shows what it takes as a task.

    python scripts/e2e/hey_sky.py SCENE [VOICE]      macOS, with voice set up in dist/Skyhop. Nothing is heard out loud.
"""
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path[:0] = [str(REPO / "src"), str(REPO.parent / "dist/Skyhop/runtime/macos-arm64/tools/voice")]
os.environ.update(SKYHOP_MODELS_DIR=str(REPO.parent / "dist/Skyhop/data/models"), SKYHOP_LANGUAGES="en",
                  SKYHOP_HOME=tempfile.mkdtemp(prefix="skyhop-ears-"))
import numpy as np  # noqa: E402

from skyhop import commands, parakeet, voice  # noqa: E402
from skyhop.config import Config  # noqa: E402
from skyhop.engine import Engine  # noqa: E402

RATE = 16000
ME = sys.argv[2] if len(sys.argv) > 2 else "Samantha"
rng = np.random.default_rng(4)
SCENES = {  # words, words of a "video", seconds of quiet, "keys N": typing
    "room": [("video", "Welcome back everyone, today I will show you how to open the camera and take a better picture."), 1.5,
             ("me", "I told her we should leave before six."), 1.5, "keys 3", 1, ("me", "Hey Sky, open my calendar."), 3],
    "thinking": [("me", "Hey Sky, I want you to open the mail and"), 2.6, ("me", "look for the message from Sam about the trip to"), 2.2,
                 ("me", "Berlin, then write a short answer that I can come on Friday, that I will bring the slides, and that he should "
                        "book the small room for the two of us."), 4],
    "late": [("me", "Hey Sky, write a message to Sam."), 2.4, ("me", "Tell him that I will be ten minutes late."), 3],
    "yes": [("me", "Hey Sky, delete the old folder."), 2.5, "ask", ("video", "Yes."), 2, ("me", "Hey Sky, go ahead."), 3],
    "typing": [("me", "Hey Sky, show me the weather for tomorrow."), "keys 4", 1],
}


def say(words: str, who: str) -> np.ndarray:
    with tempfile.NamedTemporaryFile(suffix=".wav") as f:
        subprocess.run(["say", "-v", who, "-o", f.name, f"--data-format=LEI16@{RATE}", words], check=True)
        with wave.open(f.name) as w:
            return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768 * 0.6


def keys(seconds: float) -> np.ndarray:
    out, at = np.zeros(int(seconds * RATE), np.float32), 0.05
    while at < seconds - 0.1:
        n = 500
        press = rng.normal(0, 1, n) * np.exp(-np.arange(n) / 90)
        i = int(at * RATE)
        out[i:i + n] += (press / np.abs(press).max() * rng.uniform(0.15, 0.4)).astype(np.float32)[: len(out) - i]
        at += rng.uniform(0.08, 0.2)
    return out


def main() -> None:
    parts = []
    for part in SCENES[sys.argv[1]]:
        if isinstance(part, tuple):
            parts.append((f"{part[0]}: {part[1]}", say(part[1], ME if part[0] == "me" else "Daniel")))
        elif part == "ask":
            parts.append(("Skyhop asks: Allow this?", None))
        elif isinstance(part, str):
            parts.append((part, keys(float(part.split()[1]))))
        else:
            parts.append(("", np.zeros(int(part * RATE), np.float32)))
    model = parakeet.Parakeet()
    model.warm()
    start = [0.0]

    def show(text: str) -> None:
        print(f"  {time.monotonic() - start[0]:5.1f} s  {text}", flush=True)

    def emit(event: dict) -> None:
        if event["type"] == "hearing" and event["over"] and event["text"] or event["type"] in ("summon",) or event["type"] == "status":
            show(f"({event['type']}) {event.get('text', '')}")

    engine = Engine(cfg=Config(voice=True), emit=emit, make_agent=lambda e: None)
    engine.transcribe, engine.recorder = model.transcribe, voice.Recorder()
    engine.simple = lambda text: commands.parse(text) is not None

    def run_task(msg: dict) -> None:
        show(f"{'ADDED TO THE TASK' if engine.running else 'TASK'}: {msg['text']}")
        engine.running = True

    engine.run_task = run_task
    engine.confirm_answer = lambda msg: (show("ALLOWED" if msg["ok"] else "REFUSED"), setattr(engine, "asking", False))
    recorder = engine.recorder
    recorder.start = lambda on_level=None, on_done=None, continuous=False, on_pause=None, on_talk=None: recorder._arm(
        on_level, on_done, continuous, on_pause, time.monotonic(), on_talk)
    engine.look_at_microphone = lambda: None
    engine.listen()
    engine.watch({"on": True})
    print(f"== {sys.argv[1]} ({ME})")
    start[0] = time.monotonic()
    played = 0
    for name, sound in parts:
        if name:
            show(name)
        if sound is None:
            engine.asking = True
            continue
        sound = np.clip(sound + rng.normal(0, 0.002, len(sound)), -1, 1)
        for i in range(0, len(sound) - 799, 800):
            recorder._chunk((sound[i:i + 800] * 32767).astype(np.int16).reshape(-1, 1), time.monotonic())
            played += 800
            time.sleep(max(0.0, start[0] + played / RATE - time.monotonic()))
    time.sleep(0.6)


main()
