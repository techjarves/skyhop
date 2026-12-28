"""Skyhop's engine: the agent, screen, input and settings, driven over stdin/stdout.

The desktop shell (Electron) starts `skyhop engine` and talks to it in JSON lines.

Shell -> engine, one object per line: {"type": "<command>", "id"?: n, ...fields}
A command with an "id" gets {"type": "reply", "id": n, "ok": true, "result": ...}
or {"type": "reply", "id": n, "ok": false, "error": "..."}.

Engine -> shell events: ready, summon, toggle, status, tool, say, error, overlay,
working, step, trial, confirm, finished, recording, transcript. Overlay coordinates are physical
screen pixels of the primary display.
"""

from __future__ import annotations

import importlib
import itertools
import json
import logging
import os
import re
import signal
import sys
import threading
import time
import urllib.error
from concurrent.futures import Future
from dataclasses import dataclass, field
from urllib.parse import urlparse
from typing import Any, Callable

from skyhop import __version__, apps_seen, commands, heard, secrets, wake, wayland
from skyhop.agent import OUT_OF_STEPS
from skyhop.apps import OPEN_RE
from skyhop.brains import Brain, small
from skyhop.bridges import BACKENDS
from skyhop.config import FREE_TIER_HINT, PRESETS, Config, load_config, save_config
from skyhop.history import MAX_STEPS, MAX_TASKS, MAX_WORDS, History, new_task
from skyhop.logs import private
from skyhop.speech import VOICES, closing_caption
from skyhop.voice import QUIET_SECONDS

log = logging.getLogger("skyhop.engine")

Emit = Callable[[dict], None]
CONFIRM_TIMEOUT = 120
LOCAL_PROVIDERS = ("ollama", "lmstudio")

KEY_HELP = {
    "openai": "platform.openai.com/api-keys",
    "anthropic": "console.anthropic.com/settings/keys",
    "gemini": "aistudio.google.com/apikey  (free tier)",
    "openrouter": "openrouter.ai/keys",
    "deepseek": "platform.deepseek.com/api_keys",
    "xai": "console.x.ai",
    "groq": "console.groq.com/keys",
    "mistral": "console.mistral.ai/api-keys",
    "together": "api.together.ai/settings/api-keys",
    "fireworks": "fireworks.ai/api-keys",
    "deepinfra": "deepinfra.com/dashboard?tab=api-keys",
    "github": "github.com/settings/personal-access-tokens",
    "nvidia": "build.nvidia.com  (free credits)",
    "ollama": "No key: run `ollama serve`",
    "lmstudio": "No key: start the local server in LM Studio",
}
LABELS = {
    "openai": "OpenAI", "anthropic": "Anthropic (Claude)", "gemini": "Google Gemini", "xai": "xAI Grok",
    "deepseek": "DeepSeek", "groq": "Groq", "mistral": "Mistral", "together": "Together AI", "openrouter": "OpenRouter",
    "fireworks": "Fireworks AI", "deepinfra": "DeepInfra", "github": "GitHub Models",
    "nvidia": "NVIDIA (NIM)",
    "ollama": "Ollama (on this computer)", "lmstudio": "LM Studio (on this computer)",
}
def _base_url(value) -> str | None:
    """A provider endpoint: http(s) only, since the key is sent there."""
    url = str(value or "").strip()
    if not url:
        return None
    if urlparse(url).scheme not in ("http", "https") or not urlparse(url).netloc:
        raise ValueError("Base URL must start with http:// or https://")
    return url


MODIFIERS = {"<ctrl>", "<alt>", "<shift>", "<cmd>"}


def _hotkey(value) -> str:
    """A global shortcut in pynput form, such as <ctrl>+<alt>+o, with a modifier and a key."""
    from pynput import keyboard

    hotkey = str(value or "").strip().lower()
    parts = hotkey.split("+")
    if not (MODIFIERS & set(parts)) or not (set(parts) - MODIFIERS):
        raise ValueError("The shortcut needs a modifier (Ctrl, Alt, Shift or Win) and one other key")
    try:
        keyboard.HotKey.parse(hotkey)
    except ValueError:
        raise ValueError(f"Not a key combination: {value}") from None
    return hotkey


def _speed(value, default: float) -> float:
    try:
        return min(max(float(value), 0.0), 2.0)
    except (TypeError, ValueError):
        return default


MAX_INSTRUCTIONS = 4000
PROVIDER_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")  # also a keychain account name and a Settings label
MIC_STALL_SECONDS = 3.0  # an open microphone sends sound 20 times a second; this long without any, it is gone
SLOW_WORDS = 0.4  # seconds; a look at the words so far that takes longer could hold up the sentence itself
WORDS_SHARE = 5  # writing words down while they are said takes at most one part in this of the time
FOLLOW_SECONDS = 20  # after the answer to a spoken task, an order needs no wake word either
AWAKE_SECONDS = 15  # after "Hey Sky" alone, or the shortcut, the next sentence needs no wake word
UNCLEAR = 2  # words: when a review is open, so few that mean neither yes nor no were probably misheard
MORE_SECONDS = 5  # what the user goes on to say this soon after a spoken task began belongs to it
ROOM_QUIET = 1.2  # ends a sentence that must start with the wake word: time enough to see whether it does
LONGEST = 60.0  # seconds of what is said to Skyhop written down at a time; the rest is joined to it
SHORT_NO = 4  # words: a longer "no, …" without the wake word may come from a video
# Closing Skyhop itself names it, so "quit" or "close the tab" never closes the app.
QUIT = re.compile(r"^\s*(?:please\s+)?(?:quit|exit|close|shut\s+down|turn\s+off)\s+sky\s*hop[\s.!]*$", re.I)
QUIT_YOURSELF = re.compile(r"^\s*(?:please\s+)?(?:quit|exit|shut\s+down|close\s+yourself|turn\s+off)[\s.!]*$", re.I)  # after the wake word


def _voice(value, current: str) -> str:
    if value not in (*VOICES, current):  # current: one set by hand in the config file
        raise ValueError(f"unknown voice {value!r}")
    return value


def _instructions(value) -> str:
    text = str(value or "").strip()
    if len(text) > MAX_INSTRUCTIONS:
        raise ValueError(f"custom instructions are limited to {MAX_INSTRUCTIONS} characters")
    return text


SETTABLE = ("provider", "model", "base_url", "mouse_speed", "confirm_all_actions", "always_pictures", "grab_selection", "hide_secrets", "wake_word", "wake_phrase",
            "instructions", "microphone", "speak_captions", "speaker_voice", "voice", "theme", "onboarded",
            "history", "quick_provider", "quick_model", "effort")
EFFORTS = ("low", "medium", "high")
THEMES = ("system", "light", "dark")


def providers(cfg: Config | None = None) -> list[dict]:
    """Every provider the settings screen offers, plans first.

    A provider the user configured themselves (any name, its own endpoint and
    model) is listed too, so Settings can select it. Settings also offers an
    empty "custom" row to type a new one into.
    """
    out = []
    used = cfg.used if cfg is not None else {}
    for b in BACKENDS.values():
        out.append({"id": b.name, "label": b.label, "kind": "plan", "default_model": "",
                    "installed": b.path() is not None, "sign_in": b.sign_in, "has_key": False, "help": "",
                    "hint": "", "custom": False})
    for pid, (base, model, _) in sorted(PRESETS.items(), key=lambda kv: LABELS.get(kv[0], kv[0])):
        kind = "local" if pid in LOCAL_PROVIDERS else "api"
        out.append({"id": pid, "label": LABELS.get(pid, pid), "kind": kind, "default_model": model or "",
                    "base_url": base, "installed": True, "sign_in": "", "help": KEY_HELP.get(pid, ""),
                    "hint": FREE_TIER_HINT.get(pid, ""), "custom": False,
                    "has_key": bool(secrets.get_key(pid))})
    own = dict(used)
    if cfg is not None:
        own[cfg.provider] = {"model": cfg.model, "base_url": cfg.base_url}
    for pid, last in own.items():
        if pid not in BACKENDS and pid not in PRESETS:
            out.append({"id": pid, "label": pid, "kind": "api", "default_model": last.get("model") or "",
                        "base_url": last.get("base_url") or "", "installed": True, "sign_in": "", "help": "",
                        "hint": "", "custom": True, "has_key": bool(secrets.get_key(pid))})
    for p in out:  # what it was last used with, so switching back needs no typing
        p["used"] = p["id"] in own
        p["last_model"] = (own.get(p["id"]) or {}).get("model") or ""
        p["last_base_url"] = (own.get(p["id"]) or {}).get("base_url") or ""
    return out


def ai_name(cfg: Config) -> str:
    """The AI as History names it, such as "OpenAI, gpt-5" or "ChatGPT plan"."""
    label = BACKENDS[cfg.provider].label if cfg.provider in BACKENDS else LABELS.get(cfg.provider, cfg.provider)
    model = cfg.resolve()[1]
    return f"{label}, {model}" if model else label


def _other_provider(value) -> str:
    name = str(value or "").strip()
    if name and (not PROVIDER_NAME.fullmatch(name) or name == "stt"):
        raise ValueError(f"unknown provider {name!r}")
    return name


def is_ready(cfg: Config) -> bool:
    """True when the chosen provider can answer: a signed-in CLI, a local server, or a key."""
    if cfg.provider in BACKENDS:
        return BACKENDS[cfg.provider].path() is not None
    try:
        _, _, key = cfg.resolve()
    except ValueError:
        return False
    return key != "not-needed" or cfg.provider in LOCAL_PROVIDERS or bool(cfg.base_url)


@dataclass
class Engine:
    cfg: Config
    emit: Emit
    make_agent: Callable[["Engine"], Any]  # builds an Agent wired to this engine
    save: Callable[[Config], Any] = save_config
    on_saved: Callable[[Config], Any] = lambda cfg: None  # e.g. re-register the hotkey
    allow_shortcut: Callable[[], bool] = lambda: False  # have a Wayland desktop ask about it
    quick: Callable[[str], str | None] = lambda text: None  # answers simple commands without the model
    recorder: Any = None  # voice.Recorder, or None when there is no microphone support
    speaker: Any = None  # speech.Speaker, or None when the speak extra is not installed
    captions: list[str] = field(default_factory=list)  # spoken so far in this task
    transcribe: Callable[[bytes], str] | None = None
    recording: bool = False
    awake_until: float = 0.0  # until then a sentence needs no wake word
    follow_until: float = 0.0  # until then one that sounds like an order needs none
    spoken: bool = False  # the latest task was said, not typed
    asked: bool = False  # its answer was a question: short words that follow may be the user's reply
    more_until: float = 0.0  # until then the user may still be saying the task that began
    carry: Future | None = None  # the piece before the sentence under way, when that was too long for one: (text, began)
    simple: Callable[[str], bool] = lambda text: False  # a command that is whole as it is: no need to wait for more
    repeats: Callable[[str], bool] = lambda text: False  # "again", soon after something that can be done again
    asking: bool = False  # a review is waiting for Allow or Deny
    muted: bool = False  # the user turned the microphone off: keep it off
    microphone: dict | None = None  # the one that is open: {"name", "kind"}
    mic_error: str | None = None  # why the microphone last failed to open, reported once
    early: tuple[int, Future] | None = None  # a transcript started at the speaker's last pause, and its version
    watched: bool = False  # a text field of Skyhop's is on screen: words show in it as they are said
    sentence: int = 0  # goes up when one ends: words written down late don't belong to the next
    drafts: int = 0  # times the sentence under way was written down
    shown: tuple[int, int] = (0, 0)  # the sentence on screen, and the newest of those drafts of it
    longest_look: float = float("inf")  # bytes of sound this computer writes down fast enough
    words_after: float = 0.0  # not again before this
    agent: Any = None
    make_brain: Callable[[Config], Brain] | None = None  # connects a second AI, for small tasks
    quick_brain: Brain | None = None
    history: History = field(default_factory=History)
    task: dict | None = None  # the running one, as History will keep it
    question: dict = field(default_factory=dict)  # what the next review is about: the values before and after
    running: bool = False
    context: dict = field(default_factory=dict)
    _voice_lock: threading.Lock = field(default_factory=threading.Lock)  # one download of the speech model at a time
    _listen_lock: threading.Lock = field(default_factory=threading.Lock)  # listen/stop never overlap
    _writing: threading.Lock = field(default_factory=threading.Lock)  # held while the words so far are written down
    _words: threading.Lock = field(default_factory=threading.Lock)  # which words are the newest
    _confirm: threading.Event = field(default_factory=threading.Event)
    _confirm_ok: bool = False

    # -- protocol --------------------------------------------------------------

    def handle_line(self, line: str) -> None:
        try:
            msg = json.loads(line)
            if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
                raise ValueError("expected an object with a string 'type'")
        except (json.JSONDecodeError, ValueError) as e:
            self.emit({"type": "error", "text": f"Bad message: {e}"})
            return
        if msg["type"] in SLOW:  # Stop must still be heard while one of these runs
            threading.Thread(target=self._dispatch, args=(msg,), daemon=True).start()
        else:
            self._dispatch(msg)

    def _dispatch(self, msg: dict) -> None:
        handler = COMMANDS.get(msg["type"])
        msg_id = msg.get("id")
        try:
            if handler is None:
                raise ValueError(f"unknown command {msg['type']!r}")
            result = handler(self, msg)
            if msg_id is not None:
                self.emit({"type": "reply", "id": msg_id, "ok": True, "result": result})
        except Exception as e:  # the shell shows it; the engine keeps running
            log.exception("command %s failed", msg.get("type"))
            if msg_id is not None:
                self.emit({"type": "reply", "id": msg_id, "ok": False, "error": str(e)})
            else:
                self.emit({"type": "error", "text": str(e)})

    def on_agent_event(self, kind: str, text: str) -> None:
        kinds = {"assistant": "say", "answer": None}
        kind = kinds.get(kind, kind)
        if kind:
            self.emit({"type": kind, "text": text})
        if kind == "say":
            self.speak(text)

    def on_step(self, step: dict, question: dict | None) -> None:
        """A step of the running task began, or ended: show it, and remember it."""
        self.question = question or {}
        steps = self.task["steps"] if self.task is not None else []
        if not any(s is step for s in steps):
            if len(steps) >= MAX_STEPS:
                return
            steps.append(step)
        n = next(i for i, s in enumerate(steps, 1) if s is step)
        self.emit({"type": "step", "n": n, "text": step["text"], "state": step["state"]})

    # -- commands ----------------------------------------------------------------

    def hello(self, _msg: dict) -> dict:
        return {"version": __version__, "ready": is_ready(self.cfg), "voice": self.recorder is not None,
                "listening": self.recording, "wake": self.cfg.wake_word, "phrase": self.cfg.wake_phrase,
                "microphone": self.microphone}

    def get_settings(self, _msg: dict) -> dict:
        return {"config": {k: getattr(self.cfg, k) for k in SETTABLE}, "hotkey": self.cfg.hotkey,
                "providers": providers(self.cfg), "can_speak": self.speaker is not None, "voice_ready": voice_ready(), "voices": list(VOICES),
                "ready": is_ready(self.cfg), "protected": secrets.protected(), "locked": secrets.locked()}

    # -- setup, theme and the passphrase ---------------------------------------

    def set_preference(self, msg: dict) -> dict:
        """Small choices that are saved at once, without the whole settings form."""
        if "theme" in msg:
            if msg["theme"] not in THEMES:
                raise ValueError(f"unknown theme {msg['theme']!r}")
            self.cfg.theme = msg["theme"]
        if "onboarded" in msg:
            self.cfg.onboarded = bool(msg["onboarded"])
        if "wake_word" in msg:
            self.cfg.wake_word = bool(msg["wake_word"])
        self.save(self.cfg)
        self._say_listening()
        return {"theme": self.cfg.theme, "onboarded": self.cfg.onboarded}

    def access(self, _msg: dict) -> dict:
        """What Skyhop may do here, and whose question that is: a Wayland desktop's, or on Windows Skyhop's own."""
        if wayland.running():
            return {"system": "wayland", "screen": wayland.allowed(), "shortcut": wayland.shortcut_allowed(self.cfg.hotkey)}
        if asks_itself():
            return {"system": "windows", "screen": self.cfg.access}
        return {"system": "", "screen": True}

    def ask_screen(self, msg: dict) -> dict:
        problem = ""
        if wayland.running():
            problem = wayland.ask(str(msg.get("parent") or ""))
        elif asks_itself():
            self.cfg.access = True
            self.save(self.cfg)
        return {**self.access({}), "problem": problem}

    def ask_shortcut(self, _msg: dict) -> dict:
        if not wayland.running() or wayland.shortcut_allowed(self.cfg.hotkey) or self.allow_shortcut():
            return self.access({})
        return {**self.access({}), "problem": "The shortcut was not added. You can also open Skyhop from the dock or its tray icon."}

    def enable_voice(self, msg: dict) -> dict:
        """Turn voice on, fetching what it needs the first time, or close the microphone and turn it off."""
        if msg.get("on"):
            with self._voice_lock:  # Settings and the welcome window can both ask; the second waits for the first
                if self.transcribe is None:
                    self._get_voice()
            self.cfg.voice = True
            self.save(self.cfg)
            self.listen()
        else:
            self.cfg.voice = False
            self.save(self.cfg)
            self.voice_stop({"cancel": True})
        return {"voice": self.cfg.voice}

    def _get_voice(self) -> None:
        """Fetch voice and load it, telling the windows how far it is. They may be closed by the end, so a failure is said too."""
        shown = 0.0

        def on_bytes(done: int, total: int) -> None:
            nonlocal shown
            now = time.monotonic()
            if now - shown >= 0.25 or done >= total:
                shown = now
                self.emit({"type": "voice", "state": "model", "done": done, "total": total})

        try:
            self.emit({"type": "voice", "state": "tools"})
            fetch_voice(on_bytes)
            self.emit({"type": "voice", "state": "loading"})
            _wire_voice(self)
        except Exception as e:
            log.warning("voice did not install", exc_info=True)
            offline = isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError))
            text = "The download stopped. Check the internet connection." if offline else str(e)
            self.emit({"type": "voice", "state": "failed", "text": text})
            raise RuntimeError(text) from e
        self.emit({"type": "voice", "state": "ready"})

    def unlock_keys(self, msg: dict) -> dict:
        secrets.unlock(str(msg.get("passphrase") or ""))
        self.agent = None
        self.prewarm()
        return {"ready": is_ready(self.cfg)}

    def protect_keys(self, msg: dict) -> dict:
        secrets.set_passphrase(str(msg.get("passphrase") or ""))
        return {"protected": secrets.protected()}

    def check_provider(self, msg: dict) -> dict:
        """Try a provider exactly as it would be saved, without saving anything."""
        from skyhop.check import CheckFailed, check_model
        from skyhop.llm import make_client

        provider = msg.get("provider")
        if not isinstance(provider, str) or not PROVIDER_NAME.fullmatch(provider) or provider == "stt":
            raise ValueError("Pick a provider first")
        base = _base_url(msg.get("base_url"))
        typed = (msg.get("api_key") or "").strip()
        # A saved key only goes to the address it was saved for, never to one typed just now.
        same = (provider == self.cfg.provider and base == self.cfg.base_url) or (
            provider in self.cfg.used and base == self.cfg.used[provider].get("base_url"))
        # "not-needed" also stops resolve() from falling back to a saved key or one from the environment.
        key = typed or (None if base is None or same else "not-needed")
        trial = Config(provider=provider, base_url=base, model=(msg.get("model") or "").strip() or None, api_key=key)
        _, model, used = trial.resolve()
        if used == "not-needed" and provider in PRESETS and provider not in LOCAL_PROVIDERS and base is None:
            return {"ok": False, "problem": "Paste your key first."}
        client = make_client(trial)
        try:
            check_model(client, model)
        except CheckFailed as e:
            return {"ok": False, "problem": str(e)}
        finally:
            _close(client)
        return {"ok": True, "problem": ""}

    def plan_status(self, _msg: dict) -> dict:
        from skyhop import plan

        return plan.status()

    def plan_install(self, _msg: dict) -> dict:
        from skyhop import plan

        plan.install(lambda text: self.emit({"type": "plan", "text": text}))
        return plan.status()

    def plan_login(self, _msg: dict) -> dict:
        from skyhop import plan

        plan.login()
        return plan.status()

    def save_settings(self, msg: dict) -> dict:
        provider = msg.get("provider")
        if not isinstance(provider, str) or not PROVIDER_NAME.fullmatch(provider):
            raise ValueError(f"provider must be a short lowercase name, got {provider!r}")
        if provider == "stt":
            raise ValueError('"stt" is reserved for speech-to-text credentials')
        cfg = self.cfg
        old_microphone = cfg.microphone
        changes = {  # every field is checked before any of them changes
            "provider": provider,
            "hotkey": _hotkey(msg["hotkey"]) if msg.get("hotkey") else cfg.hotkey,
            "model": (msg.get("model") or "").strip() or None,
            "base_url": _base_url(msg.get("base_url")),
            "mouse_speed": _speed(msg.get("mouse_speed", cfg.mouse_speed), cfg.mouse_speed),
            "confirm_all_actions": bool(msg.get("confirm_all_actions", cfg.confirm_all_actions)),
            "always_pictures": bool(msg.get("always_pictures", cfg.always_pictures)),
            "grab_selection": bool(msg.get("grab_selection", cfg.grab_selection)),
            "hide_secrets": bool(msg.get("hide_secrets", cfg.hide_secrets)),
            "wake_word": bool(msg.get("wake_word", cfg.wake_word)),
            "wake_phrase": wake.clean(msg.get("wake_phrase", cfg.wake_phrase)),
            "instructions": _instructions(msg.get("instructions", cfg.instructions)),
            "microphone": str(msg.get("microphone", cfg.microphone) or "").strip(),
            "speak_captions": bool(msg.get("speak_captions", cfg.speak_captions)),
            "speaker_voice": _voice(msg.get("speaker_voice", cfg.speaker_voice), cfg.speaker_voice),
            "history": bool(msg.get("history", cfg.history)),
            "quick_provider": _other_provider(msg.get("quick_provider", cfg.quick_provider)),
            "quick_model": (msg.get("quick_model", cfg.quick_model) or "").strip() or None,
            "effort": msg["effort"] if msg.get("effort") in EFFORTS else cfg.effort,
        }
        changes["used"] = {**cfg.used, provider: {"model": changes["model"], "base_url": changes["base_url"]}}
        key = (msg.get("api_key") or "").strip()
        if key and provider not in BACKENDS and not secrets.set_key(provider, key):
            raise RuntimeError(f"Could not save the key for {provider!r} to the drive")
        for name, value in changes.items():
            setattr(cfg, name, value)
        if self.speaker is not None:
            self.speaker.voice = cfg.speaker_voice
            if not cfg.speak_captions:
                self.hush()
        self.save(self.cfg)
        self.on_saved(self.cfg)
        self._say_listening()
        if cfg.microphone != old_microphone and self.recording and not self.muted:
            self._end_listening()  # reopen on the newly chosen microphone, no restart needed
            if self.recorder is not None:
                self.recorder.refresh()
            self.listen()
        old, self.agent = self.agent, None  # rebuilt with the new provider
        quick, self.quick_brain = self.quick_brain, None
        if not self.running:  # a running task keeps its client until it finishes
            if old is not None:
                _close(old.main.client)
            if quick is not None:
                _close(quick.client)
            self.prewarm()
        return {"ready": is_ready(self.cfg)}

    def prewarm(self) -> None:
        """Build the agent now and let a slow client (a CLI server) start before the first task."""
        if self.agent is None and is_ready(self.cfg):
            self.agent = self.make_agent(self)
        warm = getattr(getattr(self.agent, "client", None), "warm", None)
        if warm is not None:
            agent = self.agent

            def ahead() -> None:
                try:
                    if self.agent is agent:
                        warm(agent.model, agent.messages, agent.tools())
                finally:
                    if self.agent is not agent and not self.running:  # settings changed meanwhile: leave nothing open
                        _close(agent.client)

            threading.Thread(target=_quietly, args=(ahead,), daemon=True).start()

    def list_models(self, msg: dict) -> list[str]:
        from skyhop.llm import list_models

        provider = msg.get("provider")
        if provider in BACKENDS:
            return []
        explicit = _base_url(msg.get("base_url"))
        active = provider == self.cfg.provider
        if explicit:
            base = explicit
        elif active and self.cfg.base_url:  # the active provider's own endpoint, never another provider's
            base = self.cfg.base_url
        elif provider in self.cfg.used and self.cfg.used[provider].get("base_url"):
            base = self.cfg.used[provider]["base_url"]
        else:
            base = PRESETS[provider][0] if provider in PRESETS else ""
        if not base:
            return []
        # SKYHOP_API_KEY belongs to the active provider: it never goes to an endpoint typed into the request.
        env = os.environ.get("SKYHOP_API_KEY") if active and not explicit else None
        if explicit:
            key = (msg.get("api_key") or "").strip()  # only a key typed for this endpoint, never a saved one
        else:
            key = (msg.get("api_key") or "").strip() or env or secrets.get_key(provider) or ""
        try:
            return list_models(base, key)
        except Exception as e:
            from skyhop.check import explain

            log.warning("could not list models: %s", type(e).__name__)
            if getattr(e, "status_code", None) == 404:
                raise RuntimeError("This provider has no model list. Type the model name instead.") from None
            raise RuntimeError(explain(e)) from None

    def list_microphones(self, _msg: dict) -> list[str]:
        """Input device names for the settings picker; empty when voice support is missing."""
        try:
            if self.recorder is not None and hasattr(self.recorder, "microphones"):
                return list(self.recorder.microphones())
            from skyhop.voice import input_devices

            return input_devices()
        except Exception:
            log.warning("could not list microphones", exc_info=True)
            return []

    def run_task(self, msg: dict) -> None:
        text = str(msg.get("text", "")).strip()
        if not text:
            return
        self.hush()
        self.awake_until = 0.0  # what the shortcut was pressed for has come, said or typed
        if self.running:  # said or typed mid-task: it steers the task under way
            self.agent.steer(text)
            self.emit({"type": "status", "text": "Got it"})
            return
        self.spoken, self.asked = bool(msg.get("spoken")), False
        if asks_itself() and not self.cfg.access:  # also before the quick commands, which press keys
            self._finish(NOT_ALLOWED)
            return
        answer = self.quick(text)
        if answer is not None:
            if self.cfg.history and OPEN_RE.match(text):  # not "scroll down" and the like: they say little later
                done = "done" if answer.startswith(("Opened", "Pressed")) else "failed"
                self.history.add({**new_task(text), "outcome": done, "answer": answer,
                                  "steps": [{"text": answer.rstrip("."), "state": done}]})
            self._finish(answer)
            return
        if not is_ready(self.cfg):
            self.emit({"type": "status", "text": "Choose a model in Settings first"})
            self.emit({"type": "finished", "answer": "Choose a model in Settings first."})
            return
        if self.agent is None:
            self.agent = self.make_agent(self)
        self.running = True
        self.emit({"type": "working", "on": True})
        self.task = new_task(text)
        context = {k: v for k, v in self.context.items() if k in ("window", "selection")}
        self.context.pop("selection", None)  # only send the selection once
        threading.Thread(target=self._work, args=(text, context), daemon=True).start()

    def _work(self, text: str, context: dict) -> None:
        started, failed, agent, task = time.monotonic(), False, self.agent, self.task
        self.captions = []
        log.info("task: %s", private(text))
        try:
            self._pick_ai(agent, text)
            answer = agent.run(text, context)
        except Exception as e:
            log.exception("task failed")
            from skyhop.check import trouble

            answer, failed = trouble(e), True
        log.info("answer after %.1f s: %s", time.monotonic() - started, private(answer))
        self._remember(task, agent, answer, failed, time.monotonic() - started)
        self.running = False
        self.emit({"type": "working", "on": False})
        self._finish(answer)
        if self.speaks and not failed and not self.running and not agent.stop_event.is_set():
            last = closing_caption(answer, self.captions)
            if last:
                self.emit({"type": "overlay", "op": "say", "args": {"text": last}})
                # The microphone is deaf while Skyhop talks: the moment for what comes next starts after that.
                self.speak(last, lambda state: self._follow() if state == "done" else None)

    def _pick_ai(self, agent: Any, text: str) -> None:
        """Give a small task to the quick AI, when the user chose one, and everything else to the main one."""
        cfg = self.cfg.quick() if self.make_brain is not None and small(text) else None
        if cfg is None or not is_ready(cfg):
            agent.careful = None
            if agent.brain is not agent.main:
                agent.use(agent.main)
            return
        if self.quick_brain is None:
            self.quick_brain = self.make_brain(cfg)
        if agent.brain is not self.quick_brain:
            agent.use(self.quick_brain)
        agent.careful = agent.main

    def _remember(self, task: dict | None, agent: Any, answer: str, failed: bool, seconds: float) -> None:
        self.task = None
        if task is None or not self.cfg.history:
            return
        shot = agent.toolbox.last
        stopped, unfinished = agent.stop_event.is_set(), answer == OUT_OF_STEPS
        task.update(answer=answer[:MAX_WORDS], seconds=round(seconds, 1), ai=agent.brain.name,
                    shape=round(shot.width / shot.height, 3) if shot is not None else 1.6,
                    outcome="failed" if failed else "stopped" if stopped else "unfinished" if unfinished else "done")
        for step in task["steps"]:
            if step["state"] in ("now", "asking"):  # it was under way when the task ended
                step["state"] = "stopped"
        self.history.add(task)
        self.emit({"type": "history"})

    # -- history -----------------------------------------------------------------

    def list_history(self, msg: dict) -> dict:
        if msg.get("titles"):
            return {"titles": self.history.titles(60)}
        return {"tasks": self.history.list(int(msg.get("limit") or MAX_TASKS)), "on": self.cfg.history}

    def remove_history(self, msg: dict) -> None:
        self.history.remove(str(msg.get("task") or ""))

    def clear_history(self, _msg: dict) -> None:
        self.history.clear()
        self.emit({"type": "history"})

    def try_ai(self, msg: dict) -> None:
        """Three small trials on made-up pictures, one event for each result: can this AI work a screen?"""
        from skyhop.check import trials

        provider = str(msg.get("provider") or "")
        cfg = self.cfg.with_ai(provider, (msg.get("model") or "").strip() or None)
        name = {"provider": provider}
        client = None
        try:
            if self.make_brain is None or not is_ready(cfg):
                raise ValueError("Connect this AI first.")
            brain = self.make_brain(cfg)
            client = brain.client
            for result in trials(brain):
                self.emit({"type": "trial", **name, **result})
        except Exception as e:
            log.warning("the trial stopped: %s", type(e).__name__)
            self.emit({"type": "trial", **name, "id": "end", "ok": False, "note": str(e)})
        else:
            self.emit({"type": "trial", **name, "id": "end", "ok": True, "note": ""})
        finally:
            if client is not None:
                _close(client)

    @property
    def speaks(self) -> bool:
        return self.speaker is not None and self.cfg.speak_captions

    def speak(self, caption: str, on_state: Callable[[str], None] = lambda state: None) -> None:
        stopped = self.agent is not None and self.agent.stop_event.is_set()
        if self.speaks and not stopped:
            self.captions.append(caption)
            self.speaker.say(caption, on_state)

    def preview_voice(self, msg: dict) -> None:
        """The user picks a voice in Settings: let them hear it, saved or not."""
        voice = _voice(msg.get("voice"), self.cfg.speaker_voice)
        if self.speaker is not None:
            self.speaker.preview(voice, lambda state: self.emit({"type": "preview", "voice": voice, "state": state}))

    def hush(self, _msg: dict | None = None) -> None:
        if self.speaker is not None:
            self.speaker.hush()

    def stop(self, msg: dict) -> None:
        if not self.running or self.agent is None:
            return
        self.agent.stop()  # first, so speak() refuses a caption that arrives before the hush
        self.hush()
        self._confirm_ok = False
        self._confirm.set()
        self.emit({"type": "status", "text": msg.get("why") or "Stopped"})

    def confirm_answer(self, msg: dict) -> None:
        self._confirm_ok = bool(msg.get("ok"))
        self._confirm.set()

    def voice_start(self, _msg: dict) -> None:
        """The mic button or the shortcut: listen, and take the next sentence as meant for Skyhop."""
        self.hush()
        if self.cfg.voice:
            self.listen()
        self.wake()
        if not self.running:  # a task is about to be said: have the model's connection open by then
            self.prewarm()

    def wake(self) -> None:
        self.awake_until = time.monotonic() + AWAKE_SECONDS
        if self.recording and self.cfg.wake_word:  # the strip stops asking for the wake word meanwhile
            self.emit({"type": "follow", "seconds": AWAKE_SECONDS})

    def listen(self) -> None:
        """Open the microphone for good: every sentence is heard until the user mutes it."""
        with self._listen_lock:  # the watchdog and a settings save can both ask at once
            self._listen()

    def _listen(self) -> None:
        self.muted = False
        if self.recording:
            return
        if self.recorder is None or self.transcribe is None:
            self.emit({"type": "status", "text": 'Voice needs: pip install "skyhop[voice]"'})
            return
        self.early = self.carry = None  # nothing heard before this start belongs to its first sentence
        self.recording = True
        self._say_listening()
        if hasattr(self.recorder, "microphone"):
            self.recorder.microphone = self.cfg.microphone
        try:
            self.recorder.start(on_level=lambda level: self.emit({"type": "level", "value": round(level, 3)}),
                                on_done=self._sentence_done, continuous=True, on_pause=self._paused,
                                on_talk=self._talking)
        except Exception as e:  # no microphone, or it is in use: check_microphone tries again
            self.recording = False
            self.emit({"type": "recording", "on": False})
            if str(e) != self.mic_error:
                self.emit({"type": "error", "text": f"Could not open the microphone: {e}"})
            self.mic_error = str(e)
            return
        self.mic_error = None
        threading.Thread(target=self.look_at_microphone, daemon=True).start()

    def look_at_microphone(self) -> None:
        """Tell the windows which microphone is open, when that changed."""
        from skyhop.microphone import describe

        try:
            name = self.recorder.using() if self.recording else ""
            found = describe(name) if name else None
        except Exception:
            log.warning("could not tell which microphone is open", exc_info=True)
            return
        if found is not None and found != self.microphone:
            self.microphone = found
            log.info("listening through a microphone of kind %r", found["kind"])
            self.emit({"type": "microphone", **found})

    def _say_listening(self) -> None:
        if self.recording:
            self.recorder.quiet = ROOM_QUIET if self.cfg.wake_word else QUIET_SECONDS
            self.emit({"type": "recording", "on": True, "wake": self.cfg.wake_word, "phrase": self.cfg.wake_phrase})

    def _finish(self, answer: str) -> None:
        self.asked = answer.rstrip().endswith("?")
        self.emit({"type": "finished", "answer": answer})
        self._follow()

    def _follow(self) -> None:
        """When the task was said, what comes next can be said without the wake word for a moment."""
        follow = self.spoken and self.recording and not self.running
        self.follow_until = time.monotonic() + FOLLOW_SECONDS if follow else 0.0
        self.emit({"type": "follow", "seconds": FOLLOW_SECONDS if follow and self.cfg.wake_word else 0})

    def check_microphone(self, now: float) -> None:
        """Keep listening alive while voice is on: reopen the microphone after it was unplugged, the PC slept, or it failed to open."""
        if not self.cfg.voice or self.muted or self.recorder is None or self.transcribe is None:
            return
        if self.recording:
            if now - self.recorder.heard_at < MIC_STALL_SECONDS:
                return
            log.warning("no sound from the microphone for %.0f s; opening it again", now - self.recorder.heard_at)
            self._end_listening()
        self.recorder.refresh()  # find microphones plugged in since
        self.listen()

    def voice_stop(self, msg: dict) -> None:
        """Stop listening; transcribe and run the last words, unless the user cancelled."""
        with self._listen_lock:
            self._voice_stop(msg)

    def _voice_stop(self, msg: dict) -> None:
        self.hush()
        self.muted = True
        self.early = None
        if not self.recording:
            return
        self.recording = False
        self._sentence_over()
        wav = self.recorder.stop()
        self.emit({"type": "recording", "on": False})
        if msg.get("cancel"):
            return
        self.wake()  # the last words before the mic button are meant for Skyhop
        threading.Thread(target=self._hear, args=(wav,), daemon=True).start()

    def _paused(self, wav: bytes, version: int) -> None:
        """The speaker paused: transcribe now, so the text is ready if that was the end of the sentence."""
        early: Future = Future()
        self.early = (version, early)
        draft = self._draft()
        try:
            text = self.transcribe(wav)
        except Exception as e:
            early.set_exception(e)
            return
        early.set_result(text)
        self._pace(text, version)
        self._show_words(draft, text)

    def _began(self) -> float:
        """When the sentence under way started: one that starts in time counts, however long it gets."""
        return self.recorder.began or time.monotonic()

    def _joined(self, text: str) -> str:
        """The sentence under way, with the piece before it."""
        carry = self.carry
        before = carry.result()[0] if carry is not None and carry.done() else ""
        return f"{before} {text}".strip()

    def _pace(self, text: str, version: int) -> None:
        """Someone who talks to Skyhop may stop to think; what others say in the room can end soon."""
        text = self._joined(text)
        said = wake.after(self.cfg.wake_phrase, text)
        if said is None:
            if self.running or self.asking or not self._meant(text, self._began()):
                return
            said = text
        if self.agent is not None and not self.running and not self.asking:  # a task is being said: have the connection open by its end
            self.prewarm()
        whole = bool(said) and (self.asking or heard.is_stop(said) or self.simple(said))
        self.recorder.wait(version, heard.quiet_after(said, whole), LONGEST)

    def watch(self, msg: dict) -> None:
        """The desktop app says whether a text field is on screen for the words to show in."""
        self.watched = bool(msg.get("on"))

    def _talking(self) -> None:
        """Someone is speaking: write down the words so far, for the text field to show."""
        if not self._shows_words() or not self._writing.acquire(blocking=False):
            return
        try:
            began = time.monotonic()
            if began < self.words_after:
                return
            draft, wav = self._draft(), self.recorder.so_far()
            if len(wav) > self.longest_look:
                return  # the words still show at every pause
            text = self.transcribe(wav)
            took = time.monotonic() - began
            if took > SLOW_WORDS:
                self.longest_look = 0.7 * len(wav)
            self.words_after = began + took * WORDS_SHARE  # a slow computer shows them less often
            self._show_words(draft, text)
        except Exception:
            log.warning("could not write down the words so far", exc_info=True)
        finally:
            self._writing.release()

    def _shows_words(self) -> bool:
        return self.watched and self.recording and not self.running and not self.asking

    def _draft(self) -> tuple[int, int]:
        with self._words:
            self.drafts += 1
            return self.sentence, self.drafts

    def _show_words(self, draft: tuple[int, int], text: str) -> None:
        text = self._joined(text)
        said = wake.after(self.cfg.wake_phrase, text)
        if said is None and text and self.cfg.wake_word and not self._meant(text, self._began()):
            return  # not said to Skyhop: nobody wants to read that
        text = said or text  # as the task will read
        with self._words:
            if not text or draft[0] != self.sentence or draft < self.shown or not self._shows_words():
                return
            self.shown = draft
            self.emit({"type": "hearing", "text": text, "over": False})

    def _sentence_over(self) -> int:
        """Answers which sentence that was."""
        with self._words:
            self.sentence += 1
            self.longest_look *= 1.2  # it may only have been busy
            return self.sentence - 1

    def _dropped(self) -> None:
        """Skyhop started talking over the user: that sentence never ends, so its words go now."""
        sentence = self._sentence_over()
        carry, self.carry = self.carry, None
        if carry is None:
            self._not_a_task(sentence)
        else:  # the piece before it was heard in full
            threading.Thread(target=self._heard, args=("", True, sentence, time.monotonic(), carry), daemon=True).start()

    def _not_a_task(self, sentence: int | None, text: str = "") -> None:
        """What was heard stays a moment and leaves, unless the words of a newer sentence show already."""
        text = "" if self.cfg.wake_word else text  # without the wake word it was not for Skyhop, and is not shown
        with self._words:
            if sentence is None or self.shown[0] <= sentence:
                self.emit({"type": "hearing", "text": text, "over": True})

    def _sentence_done(self) -> None:
        """The speaker finished: act on that sentence while the microphone keeps listening for the next."""
        if not self.recording:
            return
        sentence = self._sentence_over()
        early, self.early = self.early, None
        current = early is not None and early[0] == self.recorder.version  # nothing said since that pause
        (began, cut), wav = self.recorder.last, self.recorder.take()
        before, self.carry = self.carry, Future() if cut else None
        threading.Thread(target=self._hear, daemon=True,
                         args=(wav, True, early[1] if current else None, sentence, began, before, self.carry)).start()

    def _end_listening(self) -> None:
        with self._listen_lock:
            self.early = self.carry = None  # nothing from this session must carry over a restart
            if self.recording:
                self.recording = False
                self._sentence_over()
                self.recorder.stop()
                self.emit({"type": "recording", "on": False})

    def _hear(self, wav: bytes, listening: bool = False, early: Future | None = None, sentence: int | None = None,
              began: float | None = None, before: Future | None = None, after: Future | None = None) -> None:
        """Write one sentence down. `before` brings the piece it goes on from, `after` takes it to the next one."""
        try:
            text = early.result() if early is not None else self.transcribe(wav)
        except Exception as e:
            log.exception("transcription failed")
            self._not_a_task(sentence)
            self.emit({"type": "error", "text": f"Could not transcribe: {e}"})
            text = ""
            if before is None:
                if after is not None:
                    after.set_result(("", 0.0))
                return
        self._heard(text, listening, sentence, began if began is not None else time.monotonic(), before, after)

    def _heard(self, text: str, listening: bool, sentence: int | None, began: float, before: Future | None = None,
               after: Future | None = None) -> None:
        if before is not None:
            earlier, since = before.result()
            if earlier:
                text, began = f"{earlier} {text}".strip(), since
        if after is not None:  # the speaker goes on: act on it once all of it is there
            for_us = bool(text) and (wake.after(self.cfg.wake_phrase, text) is not None
                                     or not self.running and not self.asking and self._meant(text, began))
            after.set_result((text, began) if for_us else ("", 0.0))
            if for_us:
                return
        if not text:  # silence, or noise
            self._not_a_task(sentence)
            if not listening:
                self.emit({"type": "status", "text": "I didn't catch that"})
            return
        said = wake.after(self.cfg.wake_phrase, text)
        log.info("heard%s: %s", " its name" if said is not None else "", private(text))
        if QUIT.match(text) or said and QUIT_YOURSELF.match(said):
            self.quit()
            return
        if said == "":  # "Hey Sky." alone: show the bar; the next sentence is the task
            self.wake()
            self._not_a_task(sentence)
            if not self.running:
                self.emit({"type": "summon", "label": ""})
            return
        called = said is not None or began < self.awake_until
        text = said or text
        goes_on = began < self.more_until and not heard.is_video(text)
        if self.asking:
            self._answer(text, called, goes_on)
            return
        if self.running:
            if heard.is_stop(text):
                self.stop({"why": "Stopped"})
                return
            if not called and not goes_on and self.cfg.wake_word:
                log.info("not said to Skyhop")
                self._not_a_task(sentence)
                return
        elif not called and not self._meant(text, began):
            log.info("not said to Skyhop")
            self._not_a_task(sentence, text)
            return
        self.more_until = time.monotonic() + MORE_SECONDS
        self.emit({"type": "transcript", "text": text})
        self.run_task({"text": text, "spoken": True})  # a new task, or a change to the running one

    def _how_to_allow(self) -> str:
        """"Yes" works too, but so short a word is misheard more often (5 of 7 voices, against 7 of 7)."""
        return f"Say “{self.cfg.wake_phrase}, go ahead” or click Allow"

    def _answer(self, text: str, called: bool, goes_on: bool) -> None:
        """Something was said while a review is open. Allowing takes the wake word, since a video can say "yes" too;
        refusing is always safe."""
        allowed, instead = heard.verdict(text)
        if not called:
            if allowed is False and len(text.split()) <= SHORT_NO:
                if instead and goes_on:
                    self.run_task({"text": instead})
                self.confirm_answer({"ok": False})
            elif allowed:
                self.emit({"type": "status", "text": self._how_to_allow()})
            elif allowed is None and goes_on:  # the rest of the task, said as the question came up
                self.run_task({"text": text})
            return
        if allowed is None and len(text.split()) <= UNCLEAR:  # never guess a yes
            self.emit({"type": "status", "text": f"I didn't catch that. {self._how_to_allow()}"})
            return
        if allowed is None:  # neither: it is about the task
            self.run_task({"text": text})
            return
        if instead:  # "no, write to Alex": deny, and say what to do instead
            self.run_task({"text": instead})
        self.confirm_answer({"ok": allowed})

    def _meant(self, text: str, began: float) -> bool:
        """Whether a sentence without the wake word is for Skyhop, with no task running."""
        if heard.is_stop(text):
            return False  # said as a task ends: nothing is left to stop
        if began < self.awake_until or self.repeats(text) and (began < self.follow_until or not self.cfg.wake_word):
            return True
        if began < max(self.follow_until, self.more_until) and (
                heard.may_follow(text) or self.asked and heard.may_be_reply(text)):
            return True
        return not self.cfg.wake_word and heard.may_be_order(text)

    def quit(self) -> None:
        """The user said to close Skyhop: stop work, close the microphone, and tell the app to quit."""
        self.stop({"why": "Closing"})
        self.hush()
        self.muted = True
        self._end_listening()
        self.emit({"type": "quit"})

    def new_chat(self, _msg: dict) -> None:
        if not self.running and self.agent is not None:
            self.agent.reset()
            self.prewarm()

    # -- called by the agent thread --------------------------------------------

    def ask(self, description: str) -> bool:
        """Blocks the agent until the user presses Allow or Deny."""
        self._confirm.clear()
        self._confirm_ok = False
        self.asking = True
        self.emit({"type": "confirm", "text": description, **self.question})
        try:
            self._confirm.wait(CONFIRM_TIMEOUT)
        finally:
            self.asking = False
        return self._confirm_ok and not (self.agent and self.agent.stop_event.is_set())


COMMANDS: dict[str, Callable[[Engine, dict], Any]] = {
    "hello": Engine.hello,
    "settings.get": Engine.get_settings,
    "settings.save": Engine.save_settings,
    "preference.set": Engine.set_preference,
    "keys.unlock": Engine.unlock_keys,
    "keys.protect": Engine.protect_keys,
    "provider.check": Engine.check_provider,
    "voice.enable": Engine.enable_voice,
    "access.get": Engine.access,
    "access.screen": Engine.ask_screen,
    "access.shortcut": Engine.ask_shortcut,
    "plan.status": Engine.plan_status,
    "plan.install": Engine.plan_install,
    "plan.login": Engine.plan_login,
    "models.list": Engine.list_models,
    "microphones.list": Engine.list_microphones,
    "task.run": Engine.run_task,
    "task.stop": Engine.stop,
    "task.confirm": Engine.confirm_answer,
    "chat.new": Engine.new_chat,
    "history.list": Engine.list_history,
    "history.remove": Engine.remove_history,
    "history.clear": Engine.clear_history,
    "ai.try": Engine.try_ai,
    "voice.start": Engine.voice_start,
    "voice.stop": Engine.voice_stop,
    "voice.watch": Engine.watch,
    "voice.preview": Engine.preview_voice,
    "voice.hush": Engine.hush,
}

NOT_ALLOWED = "Skyhop may not see and control the screen yet. Press Allow in its setup window first."


def asks_itself() -> bool:
    """Windows lets every app see and control the screen, and asks the user nothing."""
    return sys.platform == "win32"


SLOW = {"access.screen", "access.shortcut", "voice.enable", "ai.try", "provider.check", "models.list", "plan.status", "plan.install", "plan.login", "keys.unlock", "keys.protect"}


def _voice_folder() -> str | None:
    tools = os.environ.get("SKYHOP_TOOLS")
    return os.path.join(tools, "voice") if tools else None


def use_voice_packages() -> None:
    folder = _voice_folder()
    if folder and os.path.isdir(folder) and folder not in sys.path:
        sys.path.append(folder)  # after the bundled packages, so it can't replace any of them
    if folder:
        from skyhop import voice

        voice.use_portaudio(folder)


def voice_ready() -> bool:
    from skyhop import parakeet, voice

    return voice.available() and parakeet.runtime_available() and parakeet.installed()


def fetch_voice(on_bytes: Callable[[int, int], None] = lambda done, total: None) -> None:
    """The microphone and speech packages, then the speech model; both checked against pinned hashes."""
    from skyhop import parakeet, plan, voice

    use_voice_packages()
    if voice.lacks_portaudio():
        plan.fetch("portaudio", _voice_folder())
        use_voice_packages()
    if not (voice.available() and parakeet.runtime_available()):
        plan.fetch("voice", _voice_folder())
        use_voice_packages()
        importlib.invalidate_caches()
    if voice.lacks_portaudio():
        raise RuntimeError("The sound library (PortAudio) could not be loaded on this computer")
    if not parakeet.installed():
        parakeet.install(on_bytes=on_bytes)


def _wire_voice(engine: Engine) -> None:
    """The microphone, and Parakeet to turn speech into text on this computer. Nothing said is sent anywhere."""
    from skyhop import parakeet, voice

    if engine.recorder is not None:
        return
    model = parakeet.Parakeet()
    model.warm()
    engine.transcribe = model.transcribe
    engine.recorder = voice.Recorder(engine.cfg.microphone)
    if engine.speaker is not None:
        engine.recorder.deaf = lambda: engine.speaker.speaking
        engine.recorder.on_drop = engine._dropped


def _close(client) -> None:
    getattr(client, "close", lambda: None)()  # a CLI that runs once per step has nothing to close


def _quietly(fn: Callable[[], Any]) -> None:
    try:
        fn()
    except Exception:  # the first task reports it properly
        log.warning("warm-up failed", exc_info=True)


class JsonOverlay:
    """The overlay as the agent sees it; every call becomes an event for the shell to draw."""

    def __init__(self, emit: Emit, on_say: Callable[[str], None] = lambda text: None) -> None:
        self.emit = emit
        self.on_say = on_say

    def _send(self, op: str, **args) -> None:
        self.emit({"type": "overlay", "op": op, "args": args})

    def point(self, x, y, label):
        self._send("point", x=x, y=y, label=label)

    def annotate(self, shape, geom, text, color):
        self._send("annotate", shape=shape, geom=geom, text=text, color=color)

    def say(self, text):
        self._send("say", text=text)
        self.on_say(text)

    def clear(self):
        self._send("clear")

    def pulse(self, x, y):
        self._send("pulse", x=x, y=y)

    def move(self, x, y):
        self._send("move", x=x, y=y)

    def style(self, background, color):
        self._send("style", background=background, color=color)


def _stdout_emitter() -> Emit:
    lock = threading.Lock()
    out = sys.stdout

    def emit(event: dict) -> None:
        line = json.dumps(event, ensure_ascii=False)
        with lock:
            out.write(line + "\n")
            out.flush()

    return emit


def serve() -> int:
    """Run the engine on stdin/stdout until the shell closes stdin."""
    from skyhop import context as ctx
    from skyhop.actions import Executor
    from skyhop.agent import Agent
    from skyhop import elements, safety
    from skyhop.elements import make_reader
    from skyhop.llm import make_client
    from skyhop.logs import setup_logging
    from skyhop.monitor import InputMonitor
    from skyhop.screen import capture, enable_dpi_awareness
    from skyhop.speech import make_speaker
    from skyhop.tools import ToolBox

    setup_logging()
    if sys.platform != "win32":  # a logout ends the engine this way; what it switched on is put back at exit
        for name in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(name, lambda *_: sys.exit(0))
    enable_dpi_awareness()  # capture, input and overlay all agree on physical pixels
    sys.stdout.reconfigure(encoding="utf-8")
    emit = _stdout_emitter()
    cfg = load_config()
    executor = Executor(cfg.mouse_speed)
    toolbox = ToolBox(executor, capture=lambda: capture(cfg.screenshot_max_width, cfg.grid and not toolbox.relative, cfg.hide_secrets),
                      overlay=JsonOverlay(emit, on_say=lambda text: engine.speak(text)), reader=make_reader(),
                      place=apps_seen.place, prompt_at=apps_seen.prompt_at, hide_secrets=lambda: cfg.hide_secrets)

    def make_brain(cfg: Config) -> Brain:
        return Brain(make_client(cfg), cfg.resolve()[1], cfg.relative_coordinates(), ai_name(cfg))

    def make_agent(engine: Engine) -> Agent:
        _, model, _ = engine.cfg.resolve()
        executor.mouse_speed = engine.cfg.mouse_speed
        toolbox.relative = engine.cfg.relative_coordinates()
        previous = engine.agent

        def confirm(description: str) -> bool:
            with monitor.paused():
                handle = ctx.foreground_handle()
                ok = engine.ask(description)
                ctx.focus_handle(handle)  # after a Deny too: the agent's next keys must not land in the bar
            return ok

        agent = Agent(make_client(engine.cfg), model, toolbox, max_steps=engine.cfg.max_steps,
                      keep_screenshots=engine.cfg.keep_screenshots, settle_seconds=engine.cfg.settle_seconds,
                      confirm=confirm, confirm_all=engine.cfg.confirm_all_actions,
                      always_pictures=engine.cfg.always_pictures, on_event=engine.on_agent_event,
                      on_step=engine.on_step, instructions=engine.cfg.instructions)
        agent.main.name = ai_name(engine.cfg)
        if previous is not None:  # same conversation, current system prompt
            agent.messages = [agent.messages[0], *previous.messages[1:]]
        return agent

    engine = Engine(cfg, emit, make_agent, make_brain=make_brain)
    recall = commands.Recall()

    def quick(text: str) -> str | None:
        """Open an app, or run an everyday command, at once and without the model."""
        from skyhop.apps import quick_open

        if engine.cfg.confirm_all_actions:
            return None
        hit = quick_open(text)
        if hit is not None:
            name, program = hit
            emit({"type": "tool", "text": f"Open {name}"})
            try:
                executor.open(program)
            except Exception as e:
                return f"Could not open {name}: {e}"
            return f"Opened {name}."
        command = recall.parse(text, time.monotonic())
        if command is None:
            return press_named(text)
        emit({"type": "tool", "text": command.done})
        if ctx.skyhop_in_front():  # the bar took the keyboard to show the last answer; these keys are for the app
            ctx.focus_handle(engine.context.get("handle"))
        try:
            commands.run(command, executor)
        except Exception as e:
            return f"Could not do that: {e}"
        return command.done

    def press_named(text: str) -> str | None:
        """"Click Save", "open the File menu": press the one control on screen with that name, without the model."""
        if toolbox.reader is None or elements.SAID.match(text.strip()) is None:
            return None
        screen, handle = elements.primary_screen(), engine.context.get("handle")
        try:  # the app in front; when that is Skyhop's own bar, the app it was summoned over
            listed = toolbox.reader.read(screen) or (toolbox.reader.read(screen, handle) if handle else [])
            el = elements.match(text, listed)
        except Exception:
            log.warning("could not read the controls on screen", exc_info=True)
            return None
        if el is None or safety.risky_control(elements.describe(el)):  # the model decides, and asks first
            return None
        emit({"type": "tool", "text": f"Press {elements.describe(el)}"})
        x, y = el.center
        toolbox.overlay.pulse(x, y)
        try:
            if toolbox.reader.press(el) is None:
                executor.click(x, y)
        except elements.Stale:  # it went away, or something covers it
            return None
        except Exception as e:
            return f"Could not press {el.name}: {e}"
        return f"Pressed {el.name}."

    engine.quick = quick

    def simple(text: str) -> bool:
        from skyhop.apps import quick_open

        return commands.parse(text) is not None or quick_open(text) is not None

    engine.simple = simple
    engine.repeats = lambda text: recall.repeats(text, time.monotonic())
    engine.speaker = make_speaker(cfg)
    use_voice_packages()
    if cfg.voice:
        def start_voice() -> None:
            from skyhop import parakeet, voice

            if voice.lacks_portaudio() and parakeet.installed():  # set up on a computer that had it, or before Skyhop brought it
                fetch_voice()
            if voice_ready():
                _wire_voice(engine)
                engine.listen()

        threading.Thread(target=_quietly, args=(start_voice,), daemon=True).start()

    def on_hotkey() -> None:
        if engine.running:
            engine.stop({"why": "Stopped"})
            return
        context: dict = {}
        try:
            context = {"window": ctx.active_window_title(), "handle": ctx.foreground_handle()}
            if engine.cfg.grab_selection:
                context["selection"] = ctx.grab_selection()
        except Exception:  # an error here would end the listener, and with it the shortcut and Esc
            log.warning("could not tell what the user is looking at", exc_info=True)
        engine.context = context
        label = [f"In: {context['window'][:60]}"] if context.get("window") else []
        if context.get("selection"):
            label.append(f"Selection: {len(context['selection'])} chars")
        emit({"type": "summon", "label": "  ".join(label)})
        engine.voice_start({})  # the shortcut wakes Skyhop: the next sentence needs no wake word

    def on_takeover(seconds: float) -> None:
        if engine.running and engine.agent is not None:
            engine.agent.hold(seconds)

    monitor = InputMonitor(cfg.hotkey, executor, on_hotkey=on_hotkey, on_stop=lambda why: engine.stop({"why": why}),
                           on_takeover=on_takeover, mouse_interrupt=cfg.mouse_interrupt)

    # Focus goes back to the user's app before the agent acts; Esc and mouse watch it.
    original_work = engine._work

    def work(text: str, context: dict) -> None:
        ctx.focus_handle(engine.context.get("handle"))
        monitor.arm()
        try:
            original_work(text, context)
        finally:
            monitor.disarm()

    engine._work = work  # type: ignore[method-assign]

    def on_saved(saved: Config) -> None:
        if saved.hotkey != monitor.hotkey:
            monitor.stop()
            monitor.hotkey = saved.hotkey
            monitor.start()
            if wayland.running() and not wayland.shortcut_allowed(saved.hotkey):
                threading.Thread(target=monitor.allow_shortcut, daemon=True).start()

    engine.allow_shortcut = monitor.allow_shortcut
    engine.on_saved = on_saved
    if wayland.running():
        wayland.desktop().on_end = lambda: engine.stop({"why": "You stopped sharing the screen"})
    monitor.start()
    see_through = ctx.see_through()
    emit({"type": "ready", **engine.hello({}), "see_through": see_through})

    def watch_desktop() -> None:
        nonlocal see_through
        for turn in itertools.count(1):
            time.sleep(2)
            if sys.platform.startswith("linux") and (now := ctx.see_through()) != see_through:  # KDE switches it off for a game
                see_through = now
                emit({"type": "desktop", "see_through": now})
            engine.check_microphone(time.monotonic())
            if turn % 3 == 0 and sys.platform.startswith("linux"):  # the sound server can change it under an open stream
                engine.look_at_microphone()

    threading.Thread(target=watch_desktop, daemon=True).start()
    engine.prewarm()
    for line in sys.stdin:
        if line.strip():
            engine.handle_line(line)
    monitor.stop()
    return 0
