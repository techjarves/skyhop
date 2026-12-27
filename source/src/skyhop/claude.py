"""Claude through its own API, spoken to like every other provider: `client.chat.completions.create(...)`.

Anthropic also takes OpenAI-style requests, but that way it reads the whole conversation afresh at every step and
thinks as long as it likes. Its own API keeps what it has read, and can be told to think less.

Only `llm.make_client` imports this module: importing `anthropic` takes about a second.
"""

from __future__ import annotations

import json
import logging
import re
import time
from types import SimpleNamespace
from typing import Any, Iterator

from anthropic import DEFAULT_CONNECTION_LIMITS, Anthropic, APIStatusError, BadRequestError, DefaultHttpxClient

from skyhop.elements import CONTROLS

log = logging.getLogger("skyhop.claude")

REPLY_TIMEOUT = 120
WARM_TIMEOUT = 10
KEEP_CONNECTION = 120.0  # see api_client
MAX_TOKENS = 32_000  # thinking counts too; a step uses a small part of it
KEEP = {"type": "ephemeral"}  # Claude keeps everything up to here for 5 minutes
# Another Claude takes over when a safety filter wrongly stops a harmless step, in the same reply.
FALLBACK = "server-side-fallback-2026-07-01"
HAS_FALLBACK = re.compile(r"claude-(?:(?:fable|mythos)-5|opus-5|sonnet-5-[5-9])")
NO_EFFORT = re.compile(r"claude-(?:3|haiku-4|sonnet-4-[05]\b|sonnet-4-2|opus-4-[01]\b|opus-4-2)")
DECLINED = "Claude declined this request. Try saying it another way."


def _blocks(content: Any) -> list[dict]:
    """A message's content as Claude's blocks. Claude refuses empty text."""
    if not isinstance(content, list):
        content = [{"type": "text", "text": content or ""}]
    blocks: list[dict] = []
    for part in content:
        if part.get("type") == "image_url":
            head, _, data = part["image_url"]["url"].partition(",")
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": head[5:].split(";")[0], "data": data}})
        elif str(part.get("text") or "").strip():
            blocks.append({"type": "text", "text": part["text"]})
    return blocks


def _arguments(text: str) -> dict:
    try:
        args = json.loads(text or "{}")
    except json.JSONDecodeError:
        return {}
    return args if isinstance(args, dict) else {}


def _changes(block: dict) -> bool:
    """Whether the agent takes this out of the conversation later: a look at a screen that will be gone."""
    return block["type"] == "image" or block["type"] == "text" and block["text"].startswith(CONTROLS)


def translate(messages: list[dict]) -> tuple[list[dict], list[dict]]:
    """The conversation as Claude's API takes it: the system prompt, and the messages.

    Claude's earlier thinking is left out. It is only valid while nothing before it changes, and the agent drops
    the looks at older screens.
    """
    system: list[dict] = []
    turns: list[dict] = []
    ids: dict[str, str] = {}
    calls = 0
    for message in messages:
        role = message["role"]
        if role == "system":
            system.extend(_blocks(message.get("content")))
            continue
        blocks = [] if role == "tool" else _blocks(message.get("content"))
        if role == "assistant":
            for call in message.get("tool_calls") or []:
                calls += 1  # other providers' ids may repeat, or hold characters Claude refuses
                ids[call["id"]] = f"call_{calls}"
                blocks.append({"type": "tool_use", "id": ids[call["id"]], "name": call["function"]["name"],
                               "input": _arguments(call["function"].get("arguments"))})
        elif role == "tool":
            if message["tool_call_id"] not in ids:
                continue
            blocks.append({"type": "tool_result", "tool_use_id": ids[message["tool_call_id"]],
                           "content": message.get("content") or "Done."})
        if not blocks:
            continue
        role = "assistant" if role == "assistant" else "user"
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(blocks)
        else:
            turns.append({"role": role, "content": blocks})
    if system:
        system[-1]["cache_control"] = KEEP
    last = None  # the last block that stays as it is
    for block in (block for turn in turns for block in turn["content"]):
        if _changes(block):
            break
        last = block
    if last is not None:
        last["cache_control"] = KEEP
    return system, turns


def _tools(tools: list[dict] | None) -> list[dict]:
    return [{"name": t["function"]["name"], "description": t["function"]["description"],
             "input_schema": t["function"]["parameters"]} for t in tools or []]


def _chunk(content: str | None = None, call: tuple[int, str, str, str] | None = None, usage: Any = None) -> SimpleNamespace:
    pieces = None
    if call is not None:
        index, call_id, name, arguments = call
        pieces = [SimpleNamespace(index=index, id=call_id, complete=True,
                                  function=SimpleNamespace(name=name, arguments=arguments))]
    delta = SimpleNamespace(content=content, tool_calls=pieces)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)] if content or pieces else [], usage=usage)


class Reply:
    """A reply as it comes in, in the shape of OpenAI's stream. Each call is given out once, whole."""

    def __init__(self, stream: Any) -> None:
        self.stream = stream

    def __iter__(self) -> Iterator[SimpleNamespace]:
        name, call_id, pieces, index, said = "", "", None, 0, False
        read = kept = 0
        for event in self.stream:
            if event.type == "message_start":
                usage = event.message.usage
                kept = usage.cache_read_input_tokens or 0
                read = (usage.input_tokens or 0) + kept + (usage.cache_creation_input_tokens or 0)
                yield _chunk()  # Claude has read the request
            elif event.type == "content_block_start" and event.content_block.type == "tool_use":
                name, call_id, pieces = event.content_block.name, event.content_block.id, []
            elif event.type == "content_block_delta" and event.delta.type == "text_delta":
                said = said or bool(event.delta.text)
                yield _chunk(event.delta.text)
            elif event.type == "content_block_delta" and event.delta.type == "input_json_delta" and pieces is not None:
                pieces.append(event.delta.partial_json)
            elif event.type == "content_block_stop" and pieces is not None:
                yield _chunk(call=(index, call_id, name, "".join(pieces)))
                index, pieces = index + 1, None
            elif event.type == "message_delta":
                if event.delta.stop_reason == "refusal" and not index:
                    yield _chunk(f"\n{DECLINED}" if said else DECLINED)
                yield _chunk(usage=SimpleNamespace(prompt_tokens=read, cached_tokens=kept,
                                                   completion_tokens=event.usage.output_tokens or 0))

    def close(self) -> None:
        self.stream.close()

    def whole(self) -> SimpleNamespace:
        content, calls = "", []
        for chunk in self:
            for choice in chunk.choices:
                content += choice.delta.content or ""
                calls += [SimpleNamespace(id=c.id, type="function", function=c.function) for c in choice.delta.tool_calls or []]
        message = SimpleNamespace(content=content, tool_calls=calls or None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class ClaudeClient:
    def __init__(self, api_key: str, effort: str = "low", api: Any = None) -> None:
        limits = type(DEFAULT_CONNECTION_LIMITS)(
            max_connections=DEFAULT_CONNECTION_LIMITS.max_connections,
            max_keepalive_connections=DEFAULT_CONNECTION_LIMITS.max_keepalive_connections, keepalive_expiry=KEEP_CONNECTION)
        self.api = api or Anthropic(api_key=api_key, base_url="https://api.anthropic.com", timeout=REPLY_TIMEOUT,
                                    http_client=DefaultHttpxClient(limits=limits, timeout=REPLY_TIMEOUT))
        self.effort = effort
        self.refused: set[tuple[str, str]] = set()  # (model, extra): what this model does not take
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self._open_until = 0.0

    def _extras(self, model: str) -> dict[str, dict]:
        """What makes a request faster or safer, but not every model takes."""
        extras = {}
        if not NO_EFFORT.search(model):
            extras["effort"] = {"output_config": {"effort": self.effort}}
        if HAS_FALLBACK.search(model):
            extras["fallbacks"] = {"betas": [FALLBACK], "fallbacks": "default"}
        return {name: extra for name, extra in extras.items() if (model, name) not in self.refused}

    def _create(self, *, model: str, messages: list[dict], tools: list[dict] | None = None, stream: bool = False, **_: Any) -> Any:
        system, turns = translate(messages)
        request: dict[str, Any] = {"model": model, "max_tokens": MAX_TOKENS, "messages": turns, "stream": True}
        if system:
            request["system"] = system
        if tools:
            request["tools"] = _tools(tools)
        while True:
            extras = self._extras(model)
            try:
                reply = Reply(self.api.beta.messages.create(**request, **{k: v for extra in extras.values() for k, v in extra.items()}))
                break
            except BadRequestError as e:  # a model newer or older than this code: try again without what it named
                said = str(e).lower()
                named = [name for name in extras if name in said or name == "effort" and "output_config" in said]
                if not named:
                    raise
                log.info("%s does not take %s", model, named[0])
                self.refused.add((model, named[0]))
        self._open_until = time.monotonic() + KEEP_CONNECTION
        return reply if stream else reply.whole()

    def warm(self, model: str | None = None, *_ahead: Any) -> None:
        """Open the connection ahead of the first task. Only the key and the model's name are sent, and it costs nothing."""
        if not model or time.monotonic() < self._open_until:
            return
        try:
            self.api.with_options(timeout=WARM_TIMEOUT, max_retries=0).models.retrieve(model)
        except APIStatusError:  # a bad key or name, which the first task reports: it is connected
            pass
        self._open_until = time.monotonic() + KEEP_CONNECTION

    def close(self) -> None:
        self.api.close()
