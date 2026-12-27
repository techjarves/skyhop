"""Claude's own API, through Anthropic's real package and a made-up server."""

import json

import httpx2
import pytest
from anthropic import Anthropic, APIStatusError

from skyhop.claude import DECLINED, ClaudeClient, translate
from skyhop.config import Config
from skyhop.elements import CONTROLS
from skyhop.llm import make_client
from skyhop.tools import SCHEMAS

PICTURE = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}}


def text(words):
    return {"type": "text", "text": words}


def said(*blocks, stop="tool_use", cut=False, **usage):
    """The events of one reply. A block is words, or (tool, arguments as JSON)."""
    use = {"input_tokens": 100, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 0, "output_tokens": 1, **usage}
    yield {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-6",
                                                "content": [], "stop_reason": None, "stop_sequence": None, "usage": use}}
    yield {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}}
    yield {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "x"}}
    yield {"type": "content_block_stop", "index": 0}
    for n, block in enumerate(blocks, 1):
        if isinstance(block, str):
            yield {"type": "content_block_start", "index": n, "content_block": text("")}
            yield {"type": "content_block_delta", "index": n, "delta": {"type": "text_delta", "text": block}}
        else:
            yield {"type": "content_block_start", "index": n, "content_block": {"type": "tool_use", "id": f"toolu_{n}", "name": block[0], "input": {}}}
            for piece in (block[1][:5], block[1][5:]):
                yield {"type": "content_block_delta", "index": n, "delta": {"type": "input_json_delta", "partial_json": piece}}
            if cut and n == len(blocks):
                break
        yield {"type": "content_block_stop", "index": n}
    yield {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 42}}
    yield {"type": "message_stop"}


def server(*answers):
    """A client whose requests get these answers: events, or (status, message)."""
    asked, left = [], list(answers)

    def answer(request):
        asked.append((request, json.loads(request.content or b"{}")))
        one = left.pop(0)
        if isinstance(one, tuple):
            return httpx2.Response(one[0], json={"type": "error", "error": {"type": "invalid_request_error", "message": one[1]}})
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in one)
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    api = Anthropic(api_key="k", max_retries=0, http_client=httpx2.Client(transport=httpx2.MockTransport(answer)))
    return ClaudeClient("k", api=api), asked


def ask(client, model="claude-opus-5-6", **more):
    return client.chat.completions.create(model=model, messages=[{"role": "user", "content": "hi"}], **more)


def test_the_conversation_is_put_in_claudes_words():
    system, turns = translate([
        {"role": "system", "content": "Be quick."},
        {"role": "user", "content": [text("open it"), PICTURE, text(f"{CONTROLS}\n1 button")]},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "a b", "function": {"name": "press", "arguments": '{"element": 1}'}},
            {"id": "c", "function": {"name": "wait", "arguments": "{broken"}}]},
        {"role": "tool", "tool_call_id": "a b", "content": "Pressed."},
        {"role": "tool", "tool_call_id": "c", "content": ""},
        {"role": "user", "content": [text("Screen now")]},
        {"role": "assistant", "content": ""},
    ])
    assert system == [{**text("Be quick."), "cache_control": {"type": "ephemeral"}}]
    assert [t["role"] for t in turns] == ["user", "assistant", "user"]  # the empty reply is left out
    assert turns[0]["content"][1]["source"] == {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}
    assert [b["input"] for b in turns[1]["content"]] == [{"element": 1}, {}]
    assert [b["type"] for b in turns[2]["content"]] == ["tool_result", "tool_result", "text"]
    assert [b["tool_use_id"] for b in turns[2]["content"][:2]] == [b["id"] for b in turns[1]["content"]] == ["call_1", "call_2"]


def test_the_same_id_twice_is_two_calls():
    turn = [{"role": "assistant", "content": "", "tool_calls": [{"id": "call_0", "function": {"name": "wait", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "call_0", "content": "Waited."}]
    _, turns = translate([{"role": "user", "content": "go"}, *turn, *turn])
    assert [t["content"][0]["id"] for t in turns if t["role"] == "assistant"] == ["call_1", "call_2"]
    assert turns[-1]["content"][0]["tool_use_id"] == "call_2"


def test_only_what_stays_is_kept_for_the_next_step():
    def marked(messages):
        return [b.get("text") for t in translate(messages)[1] for b in t["content"] if "cache_control" in b]

    old = {"role": "user", "content": [text("open it"), text("[older list removed]")]}
    assert marked([old, {"role": "assistant", "content": "Yes."}, {"role": "user", "content": [text("Screen now"), text(f"{CONTROLS}\n1")]}]) == ["Screen now"]
    assert marked([{"role": "user", "content": [PICTURE, text("x")]}]) == []


def test_a_reply_streams_calls_whole_and_counts_tokens():
    client, asked = server(said("On it.", ("press", '{"element": 3}'), ("screenshot", "")))
    chunks = list(ask(client, tools=SCHEMAS, stream=True))
    pieces = [c.choices[0].delta for c in chunks if c.choices]
    assert pieces[0].content == "On it."
    calls = [p.tool_calls[0] for p in pieces[1:]]
    assert [(c.function.name, c.function.arguments, c.complete) for c in calls] == [("press", '{"element": 3}', True), ("screenshot", "", True)]
    assert vars(chunks[-1].usage) == {"prompt_tokens": 1000, "cached_tokens": 900, "completion_tokens": 42}
    request, body = asked[0]
    assert request.url.host == "api.anthropic.com" and request.url.path == "/v1/messages"
    assert body["output_config"] == {"effort": "low"} and body["fallbacks"] == "default" and body["stream"] is True
    assert "server-side-fallback-2026-07-01" in request.headers["anthropic-beta"]
    assert {"name", "description", "input_schema"} == set(body["tools"][0])


def test_the_whole_reply_at_once():
    client, _ = server(said(("report_color", '{"color": "green"}')))
    message = ask(client).choices[0].message
    assert message.tool_calls[0].function.name == "report_color" and message.content == ""


def test_a_call_cut_off_part_way_is_never_run():
    client, _ = server(said(("type_text", '{"text": "hal'), stop="max_tokens", cut=True))
    assert ask(client).choices[0].message.tool_calls is None


def test_a_declined_request_says_so():
    client, _ = server(said(stop="refusal"))
    assert ask(client).choices[0].message.content == DECLINED


def test_what_a_model_does_not_take_is_left_out_from_then_on():
    client, asked = server((400, "fallbacks: this model has no fallback"), (400, "output_config.effort is not supported"),
                           said("Hi."), said("Hi again."))
    assert ask(client).choices[0].message.content == "Hi."
    ask(client)
    assert ["output_config" in body for _, body in asked] == [True, True, False, False]
    assert ["fallbacks" in body for _, body in asked] == [True, False, False, False]


def test_other_errors_come_through():
    client, asked = server((400, "messages: too long"))
    with pytest.raises(APIStatusError):
        ask(client)
    assert len(asked) == 1


@pytest.mark.parametrize("model, effort, fallback", [
    ("claude-opus-5-6", True, True), ("claude-sonnet-5-6", True, True), ("claude-fable-5-2", True, True), ("claude-haiku-5-5", True, False),
    ("claude-sonnet-5", True, False), ("claude-opus-4-8", True, False), ("claude-sonnet-4-6", True, False), ("claude-opus-4-5-20251101", True, False),
    ("claude-haiku-4-5", False, False), ("claude-sonnet-4-5-20250929", False, False), ("claude-opus-4-1", False, False),
    ("claude-sonnet-4-20250514", False, False)])
def test_each_model_gets_what_it_takes(model, effort, fallback):
    extras = ClaudeClient("k", api=object())._extras(model)
    assert ("effort" in extras, "fallbacks" in extras) == (effort, fallback)


def test_warming_asks_only_about_the_model():
    client, asked = server((404, "no such model"), said("Hi."))
    client.warm("claude-opus-5-6", [{"role": "user", "content": "private"}])
    client.warm("claude-opus-5-6")
    assert len(asked) == 1 and asked[0][0].url.path == "/v1/models/claude-opus-5-6" and asked[0][1] == {}


def test_claude_goes_direct_and_the_rest_do_not():
    assert isinstance(make_client(Config(provider="anthropic", api_key="k")), ClaudeClient)
    assert make_client(Config(provider="anthropic", api_key="k", effort="high")).effort == "high"
    assert not isinstance(make_client(Config(provider="deepseek", api_key="k")), ClaudeClient)


def test_without_the_package_claude_still_works(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "skyhop.claude", None)
    assert make_client(Config(provider="anthropic", api_key="k")).base_url.host == "api.anthropic.com"
