"""What the setup screens rely on: the live model test, preferences and the passphrase."""

import json
from types import SimpleNamespace

import pytest

from conftest import FakeClient, reply, tool_call
from skyhop import check
from skyhop.config import Config
from test_engine import Shell


def answers(color):
    return FakeClient([reply(calls=[tool_call("1", "report_color", json.dumps({"color": color}))])])


def test_a_model_that_sees_and_calls_tools_passes():
    check.check_model(answers("green"), "m", "green")


def test_a_model_that_cannot_see_or_cannot_call_tools_is_refused():
    with pytest.raises(check.CheckFailed, match="vision"):
        check.check_model(answers("red"), "m", "green")
    with pytest.raises(check.CheckFailed, match="tools"):
        check.check_model(FakeClient([reply("It is green.")]), "m", "green")


@pytest.mark.parametrize("status, words", [(401, "did not accept this key"), (402, "no credit"), (404, "model name")])
def test_provider_errors_become_advice(status, words):
    def create(**_):
        raise type("APIStatusError", (Exception,), {"status_code": status})("nope")

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    with pytest.raises(check.CheckFailed, match=words):
        check.check_model(client, "m")


def test_checking_a_provider_saves_nothing(monkeypatch, no_keychain):
    monkeypatch.setattr("skyhop.llm.make_client", lambda cfg: answers("green"))
    shell = Shell(cfg=Config(provider="openai"))
    shell.send(type="provider.check", id=1, provider="deepseek", api_key="dummy")
    assert shell.reply_to(1)["result"]["ok"] is True
    assert shell.saved == [] and no_keychain == {}


def test_a_saved_key_never_goes_to_an_address_typed_just_now(monkeypatch, no_keychain):
    no_keychain["openai"] = "dummy-saved"
    seen = []
    monkeypatch.setattr("skyhop.llm.make_client", lambda cfg: seen.append(cfg.resolve()) or answers("green"))
    shell = Shell(cfg=Config(provider="openai"))
    shell.send(type="provider.check", id=1, provider="openai", base_url="https://elsewhere.example/v1")
    shell.reply_to(1)
    assert all("dummy-saved" not in used for used in seen)


def test_voice_is_off_until_the_user_turns_it_on():
    assert Config().voice is False
    shell = Shell()
    shell.engine.recorder = SimpleNamespace(heard_at=0)
    shell.engine.transcribe = lambda wav: ""
    shell.engine.check_microphone(100.0)
    shell.send(type="voice.start")
    assert shell.engine.recording is False


def test_theme_is_saved_at_once_and_checked():
    shell = Shell()
    shell.send(type="preference.set", id=1, theme="dark")
    assert shell.reply_to(1)["ok"] and shell.saved[-1].theme == "dark"
    shell.send(type="preference.set", id=2, theme="pink")
    assert shell.reply_to(2)["ok"] is False
