"""User configuration, stored as JSON in ~/.skyhop/config.json."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path


def config_dir() -> Path:
    return Path(os.environ.get("SKYHOP_HOME", Path.home() / ".skyhop"))


def config_file() -> Path:
    return config_dir() / "config.json"


# provider -> (base_url, default model, env var holding the API key)
# Every one of these speaks the OpenAI-compatible Chat Completions API, so any
# model with vision and tool calling works. Providers not listed here still work
# as custom providers: `skyhop init --provider <name> --base-url <url> --model <id>`.
PRESETS: dict[str, tuple[str, str, str | None]] = {
    "openai": ("https://api.openai.com/v1", "gpt-6.2-sol", "OPENAI_API_KEY"),
    "anthropic": ("https://api.anthropic.com/v1/", "claude-sonnet-5-6", "ANTHROPIC_API_KEY"),
    "gemini": (
        "https://generativelanguage.googleapis.com/v1beta/openai/",
        "gemini-4-hydrogen",
        "GEMINI_API_KEY",
    ),
    "deepseek": ("https://api.deepseek.com/v1", "deepseek-v4.1-flash", "DEEPSEEK_API_KEY"),
    "xai": ("https://api.x.ai/v1", "grok-4.7", "XAI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "meta-llama/llama-4-scout-17b-16e-instruct", "GROQ_API_KEY"),
    "mistral": ("https://api.mistral.ai/v1", "mistral-medium-latest", "MISTRAL_API_KEY"),
    "together": ("https://api.together.xyz/v1", "Qwen/Qwen2.5-VL-72B-Instruct", "TOGETHER_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "anthropic/claude-sonnet-5.6", "OPENROUTER_API_KEY"),
    "ollama": ("http://localhost:11434/v1", "qwen3-vl:8b-instruct", None),
    "lmstudio": ("http://localhost:1234/v1", "local-model", None),
    "fireworks": ("https://api.fireworks.ai/inference/v1", "accounts/fireworks/models/llama4-maverick-instruct-basic", "FIREWORKS_API_KEY"),
    "deepinfra": ("https://api.deepinfra.com/v1/openai", "meta-llama/Llama-4-Maverick-17B-128E-Instruct-FP8", "DEEPINFRA_API_KEY"),
    "github": ("https://models.github.ai/inference", "openai/gpt-4.1", "GITHUB_TOKEN"),
    "nvidia": ("https://integrate.api.nvidia.com/v1", "nvidia/nemotron-3.5-super-vl-120b-a12b", "NVIDIA_API_KEY"),
}

# Printed (and shown in Settings) as the quickest way in: a free key, no card.
FREE_TIER_HINT = {
    "gemini": "free tier at aistudio.google.com/apikey",
    "nvidia": "free credits at build.nvidia.com",
    "github": "free with a GitHub account at models.github.ai",
}


# Models that give positions from 0 to 1000 across the screenshot, whatever they are told.
RELATIVE_MODELS = re.compile(r"qwen-?3-?vl|gemini", re.I)


@dataclass
class Config:
    provider: str = "openai"
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None

    quick_provider: str = ""  # a second AI for small tasks; empty: the one above does everything
    quick_model: str | None = None
    used: dict[str, dict] = field(default_factory=dict)  # provider -> the model and address it was last used with

    hotkey: str = "<ctrl>+<alt>+<space>"
    max_steps: int = 30
    effort: str = "low"  # how long Claude thinks before each step: "low", "medium" or "high"
    screenshot_max_width: int = 1280
    grid: bool = True
    coordinates: str = "auto"  # how the model gives positions: "pixels", "relative" (0 to 1000), or by its name
    settle_seconds: float = 1.5  # most time to wait for the screen to settle after acting
    keep_screenshots: int = 2

    mouse_speed: float = 0.0  # seconds per move of the user's pointer; 0 = instant, the overlay cursor shows the way
    confirm_all_actions: bool = False
    always_pictures: bool = False  # send the AI a picture at every step, also when the list of what is on screen is enough
    mouse_interrupt: bool = True
    grab_selection: bool = True
    hide_secrets: bool = True  # password managers are black in the pictures the AI gets
    voice: bool = False  # the microphone stays closed until the user turns voice on in Settings
    access: bool = False  # the user let Skyhop see and control the screen, on Windows, which has no such question itself
    onboarded: bool = False  # the setup screens were finished
    theme: str = "system"  # "system", "light" or "dark"
    wake_word: bool = True  # a new task starts with the words below; False: any order or question starts one
    wake_phrase: str = "Hey Sky"
    microphone: str = ""  # input device name; empty means the system default microphone
    history: bool = True  # keep the steps of each task on the drive, for Home and History
    instructions: str = ""  # the user's own rules, added to every task
    speak_captions: bool = True  # say on-screen captions out loud, when the speak extra is installed
    speaker_voice: str = "alba"  # a Pocket TTS voice; Settings lists them

    stt_model: str = "whisper-1"
    speech_model: str = "parakeet"  # on this PC: "parakeet", or "whisper" for Whisper base.en only
    stt_base_url: str | None = None
    stt_api_key: str | None = None

    def with_ai(self, provider: str, model: str | None = None) -> "Config":
        """The same settings with another AI, at the address it was last used with."""
        if provider == self.provider:
            return replace(self, model=model or self.model)
        before = self.used.get(provider) or {}
        env = PRESETS[provider][2] if provider in PRESETS else None
        # Spelled out, because SKYHOP_API_KEY and a typed key belong to the main provider and must not go to this one.
        key = (os.environ.get(env) if env else None) or _keychain(provider) or "not-needed"
        return replace(self, provider=provider, model=model or before.get("model"), base_url=before.get("base_url"), api_key=key)

    def quick(self) -> "Config | None":
        """The AI for small tasks, or None when the main one does them too."""
        if not self.quick_provider or (self.quick_provider == self.provider and self.quick_model in (None, "", self.model)):
            return None
        return self.with_ai(self.quick_provider, self.quick_model)

    def resolve(self) -> tuple[str, str, str]:
        """Return (base_url, model, api_key) after applying presets and env vars.

        Providers in PRESETS use their preset endpoint and default model. Anything
        else (a custom provider, e.g. a private OpenAI-compatible endpoint) takes
        its base URL and model from the config file, both of which are required.
        """
        from skyhop.bridges import BACKENDS

        if self.provider in BACKENDS:  # the vendor's CLI signs in; no key, its own default model
            return "", self.model or "", "subscription"
        preset = PRESETS.get(self.provider)
        if preset is None:
            base = self.base_url or ""
            model = self.model or ""
            if not base:
                raise ValueError("Add the address of your AI, such as https://api.example.com/v1")
            if not model:
                raise ValueError("Add the name of the model to use")
            key = (
                self.api_key
                or os.environ.get("SKYHOP_API_KEY")
                or _keychain(self.provider)
                or "not-needed"
            )
            return base, model, key
        base, model, env = preset
        key = (
            self.api_key
            or os.environ.get("SKYHOP_API_KEY")
            or (os.environ.get(env) if env else None)
            or _keychain(self.provider)
            or "not-needed"
        )
        model = self.model or model
        if not model:
            raise ValueError("Add the name of the model to use")
        return self.base_url or base, model, key

    def relative_coordinates(self) -> bool:
        if self.coordinates in ("pixels", "relative"):
            return self.coordinates == "relative"
        return RELATIVE_MODELS.search(self.resolve()[1]) is not None

    def resolve_stt(self) -> tuple[str, str]:
        base, _, key = self.resolve()
        return self.stt_base_url or base, self.stt_api_key or _keychain("stt") or key


def _keychain(name: str) -> str | None:
    from skyhop.secrets import get_key

    return get_key(name)


_ENV_OVERRIDES = {
    "SKYHOP_PROVIDER": "provider",
    "SKYHOP_MODEL": "model",
    "SKYHOP_BASE_URL": "base_url",
}


def load_config(path: Path | None = None) -> Config:
    path = path or config_file()
    data: dict = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    known = {f.name for f in fields(Config)}
    if "wake_phrase" not in data:  # from before "Hey Sky", when a video could start a task
        data.pop("wake_word", None)
    cfg = Config(**{k: v for k, v in data.items() if k in known})
    if "access" not in data:  # set up before this was asked, and used since
        cfg.access = cfg.onboarded
    for env, attr in _ENV_OVERRIDES.items():
        if os.environ.get(env):
            setattr(cfg, attr, os.environ[env])
    return cfg


def save_config(cfg: Config, path: Path | None = None) -> Path:
    path = path or config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Secrets never get written by us; keep keys in environment variables.
    data = {k: v for k, v in asdict(cfg).items() if k not in ("api_key", "stt_api_key")}
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path
