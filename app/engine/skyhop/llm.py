"""One client for every provider: the OpenAI-compatible chat completions API, Claude's own API, or a vendor CLI."""

from __future__ import annotations

import logging
import re
from urllib.parse import urlparse

from skyhop.config import Config

log = logging.getLogger("skyhop.llm")


def make_client(cfg: Config):
    from skyhop.bridges import BACKENDS, CliClient

    if cfg.provider in BACKENDS:
        backend = BACKENDS[cfg.provider]
        return backend.client(backend) if backend.client else CliClient(backend)
    base_url, _, key = cfg.resolve()
    if _is_claude(base_url):
        try:
            from skyhop.claude import ClaudeClient

            return ClaudeClient(key, cfg.effort)
        except ImportError:  # set up before Skyhop came with Anthropic's package: the slower way still works
            log.warning("Claude's own API is not available; using the OpenAI-style one", exc_info=True)
    from skyhop.api_client import connect

    return connect(base_url, key)


def _is_claude(base_url: str) -> bool:
    return urlparse(base_url).hostname == "api.anthropic.com"


# Models that can't look at a screen and answer: they would only clutter the list.
NOT_FOR_CHAT = re.compile(r"embed|whisper|tts|dall-e|moderation|transcribe|realtime|audio|imagen|veo", re.I)


def list_models(base_url: str, api_key: str) -> list[str]:
    """Model ids the endpoint offers to this key, newest first where it says when they came out."""
    from openai import OpenAI

    key = api_key or "not-needed"
    # Anthropic takes OpenAI-style chat requests, but its model list wants its own headers.
    own = {"x-api-key": key, "anthropic-version": "2023-06-01"} if _is_claude(base_url) else {}
    client = OpenAI(base_url=base_url, api_key=key, timeout=15, max_retries=1, default_headers=own)
    models = [m for m in client.models.list(extra_query={"limit": 1000} if own else {}) if not NOT_FOR_CHAT.search(m.id)]
    if own:
        return [m.id for m in models]  # already newest first
    return [m.id for m in sorted(models, key=lambda m: (-(getattr(m, "created", None) or 0), m.id))]


def make_stt_client(cfg: Config):
    from openai import OpenAI

    base_url, key = cfg.resolve_stt()
    return OpenAI(base_url=base_url, api_key=key, timeout=60)
