import json
import queue
import threading
import time
from types import SimpleNamespace

import pytest

from conftest import FakeClient, FakeExecutor, make_shot, reply, tool_call
from skyhop.agent import Agent
from skyhop.config import Config
from skyhop.engine import QUIT, Engine, JsonOverlay
from skyhop.tools import ToolBox


class Shell:
    """Plays the desktop shell: sends JSON lines, collects the engine's events."""

    def __init__(self, replies=(), cfg=None, confirm_all=False):
        self.events = queue.Queue()
        self.executor = FakeExecutor()
        self.client = FakeClient(replies)
        self.saved = []
        cfg = cfg or Config(provider="openai", model="m", api_key="sk-test", confirm_all_actions=confirm_all)

        def make_agent(engine):
            box = ToolBox(self.executor, capture=make_shot, overlay=JsonOverlay(engine.emit, engine.speak),
                          sleep=lambda s: None)
            return Agent(self.client, "m", box, settle_seconds=0, confirm=engine.ask,
                         confirm_all=engine.cfg.confirm_all_actions, on_event=engine.on_agent_event,
                         on_step=engine.on_step)

        self.engine = Engine(cfg, self.events.put, make_agent, save=self.saved.append)

    def send(self, **msg):
        self.engine.handle_line(json.dumps(msg))

    def next(self, type_, timeout=5):
        while True:
            try:
                event = self.events.get(timeout=timeout)
            except queue.Empty:
                raise AssertionError(f"engine sent no {type_!r} event") from None
            if event["type"] == type_:
                return event

    def reply_to(self, id_):
        event = self.next("reply")
        assert event["id"] == id_
        return event


def test_task_clicks_and_finishes_with_the_answer():
    shell = Shell([
        reply(calls=[tool_call("1", "click", json.dumps({"x": 10, "y": 20}))]),
        reply("Done, I clicked it."),
    ])
    shell.send(type="task.run", text="click the button")
    assert shell.next("working")["on"] is True
    assert shell.next("finished")["answer"] == "Done, I clicked it."
    assert shell.executor.calls[0][:3] == ("click", 20, 40)  # screenshot was half size


def test_overlay_drawing_reaches_the_shell_in_screen_pixels():
    shell = Shell([
        reply(calls=[tool_call("1", "point", json.dumps({"x": 5, "y": 5, "label": "Here"}))]),
        reply("See the arrow."),
    ])
    shell.send(type="task.run", text="where is it")
    event = shell.next("overlay")
    assert event == {"type": "overlay", "op": "point", "args": {"x": 10, "y": 10, "label": "Here"}}
    shell.next("finished")


def test_sensitive_action_waits_for_the_user_and_can_be_denied():
    shell = Shell([
        reply(calls=[tool_call("1", "type_text", json.dumps({"text": "hello"}))]),
        reply("Okay, I won't."),
    ], confirm_all=True)
    shell.send(type="task.run", text="type hello")
    assert "hello" in shell.next("confirm")["text"]
    shell.send(type="task.confirm", ok=False)
    shell.next("finished")
    assert shell.executor.calls == []


def test_allowed_action_runs():
    shell = Shell([
        reply(calls=[tool_call("1", "type_text", json.dumps({"text": "hello"}))]),
        reply("Typed."),
    ], confirm_all=True)
    shell.send(type="task.run", text="type hello")
    shell.next("confirm")
    shell.send(type="task.confirm", ok=True)
    shell.next("finished")
    assert shell.executor.calls == [("type", "hello")]


def test_requests_get_replies_and_failures_do_not_kill_the_engine():
    shell = Shell()
    shell.send(type="nope", id=1)
    assert shell.reply_to(1)["ok"] is False
    shell.engine.handle_line("{not json")
    assert "Bad message" in shell.next("error")["text"]
    shell.send(type="hello", id=2)
    assert shell.reply_to(2)["ok"] is True


def test_saving_settings_puts_the_key_in_the_keychain_not_the_config(no_keychain):
    shell = Shell(cfg=Config(provider="openai"))
    shell.send(type="settings.save", id=1, provider="gemini", model="", api_key="AIza-secret", mouse_speed="fast")
    result = shell.reply_to(1)
    assert result["ok"] is True and result["result"]["ready"] is True
    assert no_keychain == {"gemini": "AIza-secret"}
    saved = shell.saved[-1]
    assert saved.provider == "gemini" and saved.api_key is None
    assert saved.mouse_speed == Config().mouse_speed  # unreadable value keeps the old one


def test_new_shortcut_is_saved_and_reregistered():
    shell = Shell()
    registered = []
    shell.engine.on_saved = lambda cfg: registered.append(cfg.hotkey)
    shell.send(type="settings.save", id=1, provider="openai", hotkey="<CTRL>+<shift>+o")
    assert shell.reply_to(1)["ok"] is True
    assert registered == ["<ctrl>+<shift>+o"]


@pytest.mark.parametrize("bad", [
    {"provider": "openai", "base_url": "file:///etc/passwd"},
    {"provider": "openai", "hotkey": "o"},
    {"provider": "openai", "hotkey": "<ctrl>+<alt>"},
    {"provider": "openai", "hotkey": "<ctrl>+<nope>"},
    {"provider": "gemini", "base_url": "ftp://example.com"},
    {"provider": ""},
    {"provider": None},
    {"provider": "stt"},  # the speech-to-text key's account
    {"provider": "Acme Corp"},
    {"provider": "acme/../other"},
    {"provider": "acme", "base_url": "http://localhost:9999/v1", "hotkey": "o"},  # a key is not kept for a refused save
])
def test_bad_settings_are_refused(bad, no_keychain):
    shell = Shell()
    before = vars(shell.engine.cfg).copy()
    shell.send(type="settings.save", id=1, api_key="sk-new", **bad)
    assert shell.reply_to(1)["ok"] is False
    assert shell.saved == []
    assert vars(shell.engine.cfg) == before
    assert no_keychain == {}


def test_fetching_models_sends_the_env_key_only_to_the_active_provider(monkeypatch, no_keychain):
    import skyhop.llm

    sent = []
    monkeypatch.setattr(skyhop.llm, "list_models", lambda base, key: sent.append((base, key)) or ["m"])
    monkeypatch.setenv("SKYHOP_API_KEY", "sk-env")
    shell = Shell(cfg=Config(provider="acme", base_url="http://localhost:9999/v1", model="m"))
    for n, msg in enumerate([
        {"provider": "acme"},  # its own endpoint: the env key is its key
        {"provider": "acme", "base_url": "https://elsewhere.example/v1"},  # typed in: no env key
        {"provider": "openai"},  # another provider: its preset endpoint and its own key only
    ], 1):
        shell.send(type="models.list", id=n, **msg)
        assert shell.reply_to(n)["ok"] is True
    assert sent == [("http://localhost:9999/v1", "sk-env"), ("https://elsewhere.example/v1", ""),
                    ("https://api.openai.com/v1", "")]


def test_settings_list_plans_first_and_flag_saved_keys(no_keychain):
    no_keychain["groq"] = "gsk"
    shell = Shell()
    shell.send(type="settings.get", id=1)
    providers = shell.reply_to(1)["result"]["providers"]
    assert [p["kind"] for p in providers[:3]] == ["plan", "plan", "plan"]
    by_id = {p["id"]: p for p in providers}
    assert by_id["groq"]["has_key"] is True and by_id["openai"]["has_key"] is False
    assert "installed" in by_id["chatgpt"]


def test_nvidia_is_offered_as_an_api_provider_with_a_vision_model():
    shell = Shell(cfg=Config(provider="nvidia"))
    shell.send(type="settings.get", id=1)
    by_id = {p["id"]: p for p in shell.reply_to(1)["result"]["providers"]}
    nvidia = by_id["nvidia"]
    assert nvidia["kind"] == "api"
    assert nvidia["default_model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert nvidia["base_url"] == "https://integrate.api.nvidia.com/v1"
    assert nvidia["custom"] is False
    assert "build.nvidia.com" in nvidia["help"]
    assert "free" in nvidia["hint"]


def test_nvidia_resolves_its_key_from_the_environment(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test")
    base, model, key = Config(provider="nvidia").resolve()
    assert base == "https://integrate.api.nvidia.com/v1"
    assert model == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert key == "nvapi-test"


def test_free_tier_hints_are_listed_for_the_providers_that_have_one():
    shell = Shell()
    shell.send(type="settings.get", id=1)
    by_id = {p["id"]: p for p in shell.reply_to(1)["result"]["providers"]}
    assert "free" in by_id["gemini"]["hint"]
    assert by_id["openai"]["hint"] == ""  # no free tier: nothing to promise


def test_a_saved_custom_provider_is_marked_custom():
    shell = Shell(cfg=Config(provider="openai"))
    shell.send(type="settings.save", id=1, provider="on-prem", base_url="http://localhost:8080/v1",
               model="local-v1")
    shell.reply_to(1)
    shell.send(type="settings.get", id=2)
    by_id = {p["id"]: p for p in shell.reply_to(2)["result"]["providers"]}
    assert by_id["on-prem"]["custom"] is True
    assert by_id["openai"]["custom"] is False


def test_a_typed_endpoint_never_receives_another_providers_saved_key(monkeypatch, no_keychain):
    import skyhop.llm

    sent = []
    monkeypatch.setattr(skyhop.llm, "list_models", lambda base, key: sent.append((base, key)) or ["m"])
    no_keychain["acme"] = "sk-saved"
    shell = Shell(cfg=Config(provider="acme", base_url="http://localhost:9999/v1", model="m"))
    shell.send(type="models.list", id=1, provider="acme", base_url="https://someone-else.example/v1")
    shell.reply_to(1)
    assert sent == [("https://someone-else.example/v1", "")]  # the saved key stays with its own endpoint


def test_a_custom_provider_can_be_saved_with_its_own_key_and_base_url(no_keychain):
    shell = Shell(cfg=Config(provider="openai"))
    shell.send(type="settings.save", id=1, provider="acme", base_url="http://localhost:9999/v1",
               model="acme-v1", api_key="sk-acme")
    result = shell.reply_to(1)
    assert result["ok"] is True
    assert no_keychain == {"acme": "sk-acme"}
    saved = shell.saved[-1]
    assert saved.provider == "acme" and saved.base_url == "http://localhost:9999/v1"
    assert saved.model == "acme-v1" and saved.api_key is None  # keys never land in config.json


def test_a_custom_provider_is_listed_in_settings_without_a_key():
    shell = Shell(cfg=Config(provider="openai"))
    shell.send(type="settings.save", id=1, provider="on-prem", base_url="http://localhost:8080/v1",
               model="local-v1")
    assert shell.reply_to(1)["ok"] is True
    shell.send(type="settings.get", id=2)
    by_id = {p["id"]: p for p in shell.reply_to(2)["result"]["providers"]}
    assert by_id["on-prem"]["kind"] == "api"
    assert by_id["on-prem"]["base_url"] == "http://localhost:8080/v1"
    assert by_id["on-prem"]["has_key"] is False


def test_no_model_configured_says_so_instead_of_running():
    shell = Shell(cfg=Config(provider="openai"))
    shell.send(type="task.run", text="anything")
    assert "Settings" in shell.next("status")["text"]
    assert "Settings" in shell.next("finished")["answer"]  # all the strip shows once the task is over
    assert shell.client.requests == []


def test_switching_provider_closes_the_old_client_and_warms_the_new_one(no_keychain):
    shell = Shell()
    warmed, closed = [], []
    shell.client.warm = lambda *ahead: warmed.append(True)
    shell.client.close = lambda: closed.append(True)
    shell.engine.prewarm()
    shell.send(type="settings.save", id=1, provider="gemini", api_key="AIza")
    assert shell.reply_to(1)["ok"] is True
    assert closed == [True]
    deadline = time.monotonic() + 2
    while not warmed and time.monotonic() < deadline:  # warm-up runs on its own thread
        time.sleep(0.01)
    assert warmed


def test_a_client_replaced_while_it_was_warming_up_is_closed_again():
    shell = Shell()
    old, warming, go_on, closed = shell.client, threading.Event(), threading.Event(), []
    old.warm = lambda *ahead: (warming.set(), go_on.wait(2))
    old.close = lambda: closed.append(go_on.is_set())
    shell.engine.prewarm()
    assert warming.wait(2)
    shell.client = FakeClient([])
    shell.send(type="settings.save", id=1, provider="gemini", api_key="AIza")
    assert shell.reply_to(1)["ok"] is True
    go_on.set()
    deadline = time.monotonic() + 2
    while len(closed) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert closed == [False, True]  # at the save, and once more after the late warm-up


def test_a_new_chat_warms_its_conversation():
    shell = Shell()
    shell.engine.prewarm()
    warmed = []
    shell.client.warm = lambda model, messages, tools: warmed.append(len(messages))
    shell.send(type="chat.new", id=1)
    shell.reply_to(1)
    deadline = time.monotonic() + 2
    while not warmed and time.monotonic() < deadline:  # warm-up runs on its own thread
        time.sleep(0.01)
    assert warmed == [1]  # only the system prompt: the conversation is fresh

def test_simple_commands_are_answered_without_the_model():
    shell = Shell()
    shell.engine.quick = lambda text: "Opened chrome." if text == "open chrome" else None
    shell.send(type="task.run", text="open chrome")
    assert shell.next("finished")["answer"] == "Opened chrome."
    assert shell.client.requests == []


class FakeRecorder:
    """Each take() hands over the next sentence; on_done() plays the speaker going quiet."""

    def __init__(self):
        self.on_done = self.on_pause = self.on_talk = None
        self.open = False
        self.version = 0
        self.heard_at = 0.0  # when sound last came in
        self.starts = self.refreshed = 0
        self.broken = False  # no microphone to open
        self.microphone = ""
        self.quiet, self.began, self.last, self.waits = 0.7, 0.0, (time.monotonic(), False), []

    def wait(self, version, quiet, longest):
        self.waits.append((quiet, longest))

    def microphones(self):
        return ["USB headset", "Laptop microphone"]

    def start(self, on_level, on_done, continuous=False, on_pause=None, on_talk=None):
        self.starts += 1
        if self.broken:
            raise OSError("no input device")
        on_level(0.05)
        self.on_done, self.on_pause, self.on_talk = on_done, on_pause, on_talk
        self.open = True

    def refresh(self):
        self.refreshed += 1

    def take(self):
        return b"wav"

    def so_far(self):
        return b"so far"

    def stop(self):
        self.open = False
        return b"wav"


def with_voice(shell, *said):
    shell.engine.cfg.voice = True
    sentences = list(said)
    shell.engine.recorder = FakeRecorder()
    shell.engine.transcribe = lambda wav: sentences.pop(0) if sentences else ""
    return shell.engine.recorder


def test_speaking_runs_the_task_when_the_speaker_goes_quiet():
    shell = Shell([reply("Hello there.")])
    recorder = with_voice(shell, "say hello")
    shell.send(type="voice.start")
    assert shell.next("recording")["on"] is True
    assert shell.next("level")["value"] == 0.05
    recorder.on_done()  # silence detected
    assert shell.next("transcript")["text"] == "say hello"
    assert shell.next("finished")["answer"] == "Hello there."
    assert "say hello" in json.dumps(shell.client.requests[0]["messages"])


def test_cancelled_recording_runs_nothing():
    shell = Shell()
    with_voice(shell, "delete everything")
    shell.send(type="voice.start")
    shell.send(type="voice.stop", cancel=True)
    assert shell.next("recording")["on"] is True
    assert shell.next("recording")["on"] is False
    with pytest.raises(AssertionError):
        shell.next("transcript", timeout=0.3)
    assert shell.client.requests == []


def test_silence_is_not_a_task():
    shell = Shell()
    with_voice(shell, "")
    shell.send(type="voice.start")
    shell.send(type="voice.stop")
    assert "catch" in shell.next("status")["text"]
    assert shell.client.requests == []


def test_talking_or_typing_during_a_task_steers_it_instead_of_starting_another():
    shell = Shell([
        reply(calls=[tool_call("1", "type_text", json.dumps({"text": "hello"}))]),
        reply("Made it red."),
    ], confirm_all=True)
    shell.send(type="task.run", text="make the title bigger")
    shell.next("confirm")  # the task is mid-way
    shell.send(type="task.run", text="actually make it red")
    shell.send(type="task.confirm", ok=True)
    assert shell.next("finished")["answer"] == "Made it red."
    assert len(shell.client.requests) == 2
    assert "actually make it red" in json.dumps(shell.client.requests[1]["messages"])


def test_custom_instructions_are_saved_and_checked():
    shell = Shell()
    shell.send(type="settings.save", id=1, provider="openai", instructions="  Answer in Hindi.  ")
    assert shell.reply_to(1)["ok"] is True
    assert shell.saved[-1].instructions == "Answer in Hindi."
    shell.send(type="settings.get", id=2)
    assert shell.reply_to(2)["result"]["config"]["instructions"] == "Answer in Hindi."
    shell.send(type="settings.save", id=3, provider="openai", instructions="x" * 5000)
    assert shell.reply_to(3)["ok"] is False


def test_it_keeps_listening_so_a_second_sentence_changes_the_running_task():
    shell = Shell([
        reply(calls=[tool_call("1", "type_text", json.dumps({"text": "Dear Sam"}))]),
        reply("Wrote it to Alex."),
    ], confirm_all=True)
    recorder = with_voice(shell, "write an email to Sam", "and send it to Alex")
    shell.send(type="voice.start")
    recorder.on_done()  # first sentence: the task starts
    assert shell.next("transcript")["text"] == "write an email to Sam"
    shell.next("confirm")  # mid-task, still listening
    assert recorder.open
    recorder.on_done()  # second sentence
    time.sleep(0.2)  # a review is open, but this is not a yes or a no: it waits for the next turn
    shell.send(type="task.confirm", ok=True)
    assert shell.next("finished")["answer"] == "Wrote it to Alex."
    assert "and send it to Alex" in json.dumps(shell.client.requests[1]["messages"])




def always_on(replies=(), wake_word=True, confirm_all=False):
    cfg = Config(provider="openai", model="m", api_key="sk-test", wake_word=wake_word,
                 confirm_all_actions=confirm_all)
    return Shell(replies, cfg=cfg)


def test_always_on_acts_only_on_sentences_that_start_with_the_wake_word():
    shell = always_on([reply("Opened it.")])
    recorder = with_voice(shell, "turn that music down", "Hey Sky, open the downloads folder")
    shell.engine.listen()
    recorder.on_done()  # someone in the room, not talking to Skyhop
    recorder.on_done()
    assert shell.next("transcript")["text"] == "open the downloads folder"
    assert shell.next("finished")["answer"] == "Opened it."
    assert len(shell.client.requests) == 1
    assert "turn that music down" not in json.dumps(shell.client.requests[0]["messages"])


def test_saying_only_the_wake_word_takes_the_next_sentence():
    shell = always_on([reply("Done.")])
    recorder = with_voice(shell, "Hey Sky.", "what time is it")
    shell.engine.listen()
    recorder.on_done()
    recorder.on_done()
    assert shell.next("transcript")["text"] == "what time is it"
    shell.next("finished")


def test_after_an_answer_the_next_order_needs_no_wake_word():
    shell = always_on([reply("Searched."), reply("Scrolled."), reply("Playing.")])
    recorder = with_voice(shell, "Hey Sky, search for tech service", "so anyway I told him it was fine",
                          "Now scroll to the fifth video", "play that one")
    shell.engine.listen()
    recorder.on_done()
    assert shell.next("follow")["seconds"] > 0
    recorder.on_done()  # someone in the room, or the video
    recorder.on_done()
    shell.next("follow")
    recorder.on_done()  # and each answer opens the next moment
    shell.next("follow")
    assert [r["messages"][-1]["role"] for r in shell.client.requests] and len(shell.client.requests) == 3
    assert "told him" not in json.dumps(shell.client.requests[-1]["messages"])


def test_the_moment_after_an_answer_ends():
    shell = always_on([reply("Searched.")])
    recorder = with_voice(shell, "Hey Sky, search for tech service", "scroll to the fifth video")
    shell.engine.listen()
    recorder.on_done()
    shell.next("follow")
    shell.engine.follow_until = shell.engine.more_until = 0.0
    shell.engine._hear(b"wav", True)
    assert not shell.engine.running and len(shell.client.requests) == 1


def test_the_moment_after_an_answer_starts_when_skyhop_stops_talking():
    shell = always_on([reply("It is sunny in Pune today.")])
    shell.engine.speaker, shell.engine.cfg.speak_captions = FakeSpeaker(), True
    recorder = with_voice(shell, "Hey Sky, what is the weather")
    shell.engine.listen()
    recorder.on_done()
    shell.next("follow")
    deadline = time.monotonic() + 5
    while not shell.engine.speaker.said and time.monotonic() < deadline:
        time.sleep(0.01)
    shell.engine.follow_until = 0.0  # a long answer took all of it
    shell.engine.speaker.on_state("speaking")
    assert shell.engine.follow_until == 0.0
    shell.engine.speaker.on_state("done")
    assert shell.engine.follow_until > time.monotonic()


def test_a_typed_task_does_not_open_the_microphone_to_the_room():
    shell = always_on([reply("Searched.")])
    with_voice(shell, "scroll to the fifth video")
    shell.engine.listen()
    shell.send(type="task.run", text="search for tech service")
    shell.next("finished")
    shell.engine._hear(b"wav", True)
    assert not shell.engine.running and len(shell.client.requests) == 1


def test_the_wake_word_run_together_with_the_next_word_still_counts():
    shell = always_on([reply("Done.")])
    recorder = with_voice(shell, "Skyscrapers are tall", "Hey Skyscroll down to the fifth video.")
    shell.engine.listen()
    recorder.on_done()
    recorder.on_done()
    assert shell.next("transcript")["text"] == "scroll down to the fifth video."
    shell.next("finished")


def test_without_the_wake_word_setting_an_order_is_a_task_and_talk_is_not():
    shell = always_on([reply("Opened."), reply("Sunny."), reply("Done.")], wake_word=False)
    recorder = with_voice(shell, "Hello everyone and welcome back to my channel.", "Open the calendar.",
                          "What's the weather today?", "Hey Sky, the usual please")
    shell.engine.listen()
    recorder.on_done()
    for said in ("Open the calendar.", "What's the weather today?", "the usual please"):  # "Sky" still marks anything as a task
        recorder.on_done()
        assert shell.next("transcript")["text"] == said
        shell.next("finished")
    assert "welcome back" not in json.dumps(shell.client.requests[-1]["messages"])


def test_in_another_language_every_sentence_may_be_a_task(monkeypatch):
    monkeypatch.setenv("SKYHOP_LANGUAGES", "es-ES,en-US")
    shell = always_on([reply("Hecho.")], wake_word=False)
    recorder = with_voice(shell, "abre el calendario")
    shell.engine.listen()
    recorder.on_done()
    assert shell.next("transcript")["text"] == "abre el calendario"
    shell.next("finished")


def test_after_the_shortcut_any_sentence_is_a_task():
    shell = always_on([reply("Done.")], wake_word=False)
    recorder = with_voice(shell, "the usual please")
    shell.send(type="voice.start")
    shell.next("recording")
    recorder.on_done()
    assert shell.next("transcript")["text"] == "the usual please"
    shell.next("finished")


def test_without_the_wake_word_setting_a_plain_order_is_a_task():
    shell = always_on([reply("Done.")], wake_word=False)
    recorder = with_voice(shell, "open notepad please")
    shell.engine.listen()
    recorder.on_done()
    assert shell.next("transcript")["text"] == "open notepad please"
    shell.next("finished")


def heard_from(shell):
    heard = []
    transcribe = shell.engine.transcribe
    shell.engine.transcribe = lambda wav: heard.append(wav) or transcribe(wav)
    return heard


def test_the_sentence_is_transcribed_while_the_speaker_pauses():
    shell = always_on([reply("Done.")], wake_word=False)
    recorder = with_voice(shell, "open notepad please")
    heard = heard_from(shell)
    shell.engine.listen()
    recorder.on_pause(b"so far", recorder.version)
    recorder.on_done()  # the pause turned out to be the end
    assert shell.next("transcript")["text"] == "open notepad please"
    assert heard == [b"so far"]  # transcribed once, before the sentence ended


def test_speaking_again_after_a_pause_transcribes_the_whole_sentence():
    shell = always_on([reply("Done.")], wake_word=False)
    recorder = with_voice(shell, "open", "open notepad please")
    heard = heard_from(shell)
    shell.engine.listen()
    recorder.on_pause(b"open", recorder.version)
    recorder.version += 1  # the speaker went on
    recorder.on_done()
    assert shell.next("transcript")["text"] == "open notepad please"
    assert heard == [b"open", b"wav"]


@pytest.mark.parametrize("said", ["Quit Skyhop.", "close sky hop", "Hey Sky, quit.", "Hey Sky, shut down"])
def test_saying_quit_skyhop_closes_the_app(said):
    shell = always_on()
    recorder = with_voice(shell, said)
    shell.engine.listen()
    recorder.on_done()
    shell.next("quit")
    assert not recorder.open


@pytest.mark.parametrize("said", ["quit", "close the window", "Hey Sky, close the tab"])
def test_other_closing_words_are_not_a_quit(said):
    assert not QUIT.match(said)


def test_a_microphone_that_stops_sending_sound_is_opened_again():
    shell = always_on()
    recorder = with_voice(shell)
    shell.engine.listen()
    recorder.heard_at = 100.0
    shell.engine.check_microphone(now=101.0)  # sound came in a moment ago
    assert recorder.starts == 1
    shell.engine.check_microphone(now=110.0)  # unplugged, or the PC slept
    assert recorder.starts == 2 and recorder.open and recorder.refreshed == 1


def test_a_microphone_that_failed_to_open_is_tried_again_and_reported_once():
    shell = always_on()
    recorder = with_voice(shell)
    recorder.broken = True
    shell.engine.listen()
    shell.engine.check_microphone(now=10.0)
    recorder.broken = False  # plugged back in
    shell.engine.check_microphone(now=20.0)
    assert recorder.open
    shell.next("error")
    errors = [e for e in iter(lambda: shell.events.get_nowait() if not shell.events.empty() else None, None)
              if e["type"] == "error"]
    assert errors == []  # one error for the whole outage, not one every check


def test_the_windows_are_told_which_microphone_is_open(monkeypatch):
    from skyhop import microphone

    monkeypatch.setattr(microphone, "describe", lambda name: {"name": name, "kind": "bluetooth"})
    shell = always_on()
    recorder = with_voice(shell)
    recorder.using = lambda: "AirPods"
    shell.engine.listen()
    said = shell.next("microphone")
    assert (said["name"], said["kind"]) == ("AirPods", "bluetooth")
    assert shell.engine.hello({})["microphone"] == {"name": "AirPods", "kind": "bluetooth"}


def test_a_muted_microphone_stays_muted():
    shell = always_on()
    recorder = with_voice(shell)
    shell.engine.listen()
    shell.send(type="voice.stop", cancel=True)
    shell.next("recording")
    shell.engine.check_microphone(now=1000.0)
    assert recorder.starts == 1 and not recorder.open


def test_silence_never_ends_always_on_listening():
    shell = always_on()
    recorder = with_voice(shell)
    shell.engine.listen()
    recorder.on_done()
    recorder.on_done()
    time.sleep(0.2)
    assert recorder.open


def test_yes_and_no_answer_a_review_by_voice():
    shell = always_on([
        reply(calls=[tool_call("1", "type_text", json.dumps({"text": "hi"}))]),
        reply(calls=[tool_call("2", "type_text", json.dumps({"text": "bye"}))]),
        reply("One typed, one not."),
    ], confirm_all=True)
    recorder = with_voice(shell, "Hey Sky, type hi and bye", "Hey Sky, yes please", "no")
    shell.engine.listen()
    recorder.on_done()
    shell.next("confirm")
    recorder.on_done()  # "yes please"
    shell.next("confirm")
    recorder.on_done()  # "no"
    shell.next("finished")
    assert [c[0] for c in shell.executor.calls] == ["type"]


def test_talk_that_starts_like_a_yes_allows_nothing():
    shell = always_on([reply(calls=[tool_call("1", "type_text", json.dumps({"text": "hi"}))]), reply("Not typed.")],
                      confirm_all=True)
    recorder = with_voice(shell, "Hey Sky, type hi", "Okay, so today we are going to look at the new phone", "no")
    shell.engine.listen()
    recorder.on_done()
    shell.next("confirm")
    recorder.on_done()  # the video
    recorder.on_done()  # "no"
    shell.next("finished")
    assert shell.executor.calls == []


def test_dont_send_it_never_reaches_the_ai_as_send_it():
    shell = always_on([reply(calls=[tool_call("1", "type_text", json.dumps({"text": "hi"}))]), reply("Not typed.")],
                      confirm_all=True)
    recorder = with_voice(shell, "Hey Sky, type hi", "Hey Sky, don't delete the file")
    shell.engine.listen()
    recorder.on_done()
    shell.next("confirm")
    recorder.on_done()
    shell.next("finished")
    assert shell.executor.calls == [] and "don't delete the file" in json.dumps(shell.client.requests[1]["messages"])


@pytest.mark.parametrize("wake_word", [True, False])
def test_a_short_answer_to_skyhops_question_is_heard(wake_word):
    shell = always_on([reply("Should I send it to Sam or Alex?"), reply("Sent.")], wake_word=wake_word)
    recorder = with_voice(shell, "Hey Sky, write to my friend", "Hello everyone and welcome back to my channel, today is big", "Alex.")
    shell.engine.listen()
    recorder.on_done()
    shell.next("follow")
    recorder.on_done()
    recorder.on_done()
    assert shell.next("transcript")["text"] == "Alex."
    shell.next("finished")


def test_a_typed_task_uses_up_the_shortcut():
    shell = always_on([reply("Opened.")], wake_word=False)
    with_voice(shell, "Hello everyone and welcome back to my channel.")
    shell.send(type="voice.start")
    shell.next("recording")
    shell.send(type="task.run", text="open youtube please now")
    shell.next("finished")
    shell.engine._hear(b"wav", True)
    assert not shell.engine.running and len(shell.client.requests) == 1


def test_talk_during_a_typed_task_does_not_make_it_a_spoken_one():
    shell = always_on([reply("Done.")])
    with_voice(shell)
    shell.engine.listen()
    shell.engine.running, shell.engine.agent = True, SimpleNamespace(steer=lambda text: None)
    shell.engine.run_task({"text": "so anyway", "spoken": True})
    assert shell.engine.spoken is False


def test_again_and_stop_with_nothing_running():
    shell = always_on([reply("Done.")], wake_word=False)
    with_voice(shell)
    now = time.monotonic()
    assert not shell.engine._meant("Again.", now) and not shell.engine._meant("Stop.", now)
    shell.engine.repeats = lambda text: text == "Again."
    assert shell.engine._meant("Again.", now)


def test_stopping_a_task_keeps_always_on_listening():
    shell = always_on([reply(calls=[tool_call("1", "type_text", json.dumps({"text": "x"}))])], confirm_all=True)
    recorder = with_voice(shell, "Hey Sky, type x")
    shell.engine.listen()
    recorder.on_done()
    shell.next("confirm")
    shell.send(type="task.stop")
    shell.next("finished")
    assert recorder.open


def test_no_with_a_correction_denies_and_passes_the_correction_on():
    shell = always_on([
        reply(calls=[tool_call("1", "type_text", json.dumps({"text": "Dear Sam"}))]),
        reply("Wrote to Alex instead."),
    ], confirm_all=True)
    recorder = with_voice(shell, "Hey Sky, write to Sam", "no, write to Alex")
    shell.engine.listen()
    recorder.on_done()
    shell.next("confirm")
    recorder.on_done()
    assert shell.next("finished")["answer"] == "Wrote to Alex instead."
    assert shell.executor.calls == []
    assert "write to Alex" in json.dumps(shell.client.requests[1]["messages"])


def test_the_log_says_what_happened_but_not_what_was_said(caplog, monkeypatch):
    monkeypatch.delenv("SKYHOP_LOG_WORDS", raising=False)
    caplog.set_level("DEBUG")
    shell = Shell([reply("Your card ends in 4111.")])
    recorder = with_voice(shell, "my card number is 4111")
    shell.send(type="voice.start")
    recorder.on_done()
    shell.next("finished")
    _logged(caplog, "answer after")
    assert "4111" not in caplog.text
    assert "heard: (22 characters)" in caplog.text and "task: (22 characters)" in caplog.text


def test_words_are_logged_when_asked_for(caplog, monkeypatch):
    monkeypatch.setenv("SKYHOP_LOG_WORDS", "1")
    caplog.set_level("INFO")
    shell = Shell([reply("Three.")])
    shell.send(type="task.run", text="what time is it")
    shell.next("finished")
    _logged(caplog, "answer after")
    assert "task: what time is it" in caplog.text and ": Three." in caplog.text


def _logged(caplog, text):
    end = time.monotonic() + 5
    while text not in caplog.text:
        assert time.monotonic() < end, f"never logged {text!r}"
        time.sleep(0.005)


def test_microphone_choice_is_saved_listed_and_reopens_the_mic():
    shell = Shell()
    recorder = with_voice(shell, "say hello")
    shell.send(type="voice.start")
    assert shell.next("recording")["on"] is True
    shell.next("level")
    starts = recorder.starts
    shell.send(type="settings.save", id=1, provider="openai", microphone="  USB headset  ")
    assert shell.reply_to(1)["ok"] is True
    assert shell.saved[-1].microphone == "USB headset"
    assert recorder.starts == starts + 1  # reopened at once, no restart
    assert recorder.microphone == "USB headset"
    shell.send(type="settings.get", id=2)
    assert shell.reply_to(2)["result"]["config"]["microphone"] == "USB headset"
    shell.send(type="microphones.list", id=3)
    assert shell.reply_to(3)["result"] == ["USB headset", "Laptop microphone"]
    # Saving again without a microphone field keeps the choice (older shells).
    shell.send(type="settings.save", id=4, provider="openai")
    assert shell.reply_to(4)["ok"] is True
    assert shell.saved[-1].microphone == "USB headset"


def test_changing_the_microphone_drops_a_pause_transcript_from_the_old_one():
    shell = Shell()
    recorder = with_voice(shell, "the old sentence")
    shell.send(type="voice.start")
    assert shell.next("recording")["on"] is True
    shell.next("level")
    recorder.on_pause(b"wav", recorder.version)  # speaker paused; early transcript ready
    assert shell.engine.early is not None
    shell.send(type="settings.save", id=1, provider="openai", microphone="USB headset")
    assert shell.reply_to(1)["ok"] is True
    # The restart must not let the next sentence submit the old transcript.
    assert shell.engine.early is None


def test_overlapping_listen_calls_open_the_microphone_once():
    import threading

    shell = Shell()
    recorder = with_voice(shell, "say hello")
    threads = [threading.Thread(target=shell.engine.listen) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert recorder.starts == 1


def _until(condition, timeout=5):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


class FakeSpeaker:
    def __init__(self):
        self.said, self.hushed, self.speaking, self.voice = [], 0, False, "alba"

    def preview(self, voice, on_state):
        for state in ("loading", "speaking", "done"):
            on_state(state)

    def say(self, text, on_state=lambda state: None):
        self.said.append(text)
        self.on_state = on_state

    def hush(self):
        self.hushed += 1


def talking(replies=(), **cfg):
    shell = Shell(replies, cfg=Config(provider="openai", model="m", api_key="sk-test", **cfg))
    shell.engine.speaker = FakeSpeaker()
    return shell, shell.engine.speaker


def captioned(answer="Done."):
    """The model shows a caption, then says something along with its next action, then answers."""
    return [reply(calls=[tool_call("1", "say", json.dumps({"text": "Opening your mail."}))]),
            reply("Now the newest one.", calls=[tool_call("2", "press_keys", json.dumps({"keys": ["enter"]}))]),
            reply(answer)]


def test_captions_are_spoken_and_a_bare_done_after_them_is_not():
    shell, speaker = talking(captioned("Done."))
    shell.send(type="task.run", text="open my newest mail")
    assert shell.next("finished")["answer"] == "Done."
    time.sleep(0.05)
    assert speaker.said == ["Opening your mail.", "Now the newest one."]


def test_an_answer_is_shown_at_the_bottom_and_spoken():
    shell, speaker = talking([reply("I've opened Excel for you."), reply("It is empty.")])
    for task, answer in (("open excel", "I've opened Excel for you."), ("what is in it", "It is empty.")):
        shell.send(type="task.run", text=task)
        shell.next("finished")
        assert shell.next("overlay") == {"type": "overlay", "op": "say", "args": {"text": answer}}
        end = time.monotonic() + 5  # it is said right after it is shown
        while speaker.said[-1:] != [answer] and time.monotonic() < end:
            time.sleep(0.005)
        assert speaker.said[-1] == answer


def test_errors_and_a_stopped_task_are_not_spoken():
    shell, speaker = talking([])  # no reply left: the client raises
    shell.send(type="task.run", text="hello")
    assert "went wrong" in shell.next("finished")["answer"]
    shell, stopped = talking([reply(calls=[tool_call("1", "type_text", json.dumps({"text": "hi"}))])],
                             confirm_all_actions=True)
    shell.send(type="task.run", text="type hi")
    shell.next("confirm")
    shell.send(type="task.stop")
    shell.next("finished")
    time.sleep(0.05)
    assert speaker.said == stopped.said == []


def test_captions_stay_silent_when_turned_off():
    shell, speaker = talking(captioned(), speak_captions=False)
    shell.send(type="task.run", text="open my newest mail")
    shell.next("finished")
    assert speaker.said == []


def test_stopping_the_task_stops_the_voice():
    shell, speaker = talking([reply(calls=[tool_call("1", "type_text", json.dumps({"text": "hi"}))])],
                             confirm_all_actions=True)
    shell.send(type="task.run", text="type hi")
    shell.next("confirm")
    before = speaker.hushed
    shell.send(type="task.stop")
    assert speaker.hushed == before + 1


def test_a_caption_that_races_a_stop_is_not_spoken():
    # The task is marked stopped before the voice is hushed, so a caption that arrives in between is refused.
    shell, speaker = talking([reply(calls=[tool_call("1", "type_text", json.dumps({"text": "hi"}))])],
                             confirm_all_actions=True)
    shell.send(type="task.run", text="type hi")
    shell.next("confirm")
    hush = speaker.hush

    def caption_arrives_then_hush():
        shell.engine.speak("Typing hi.")
        hush()

    speaker.hush = caption_arrives_then_hush
    shell.send(type="task.stop")
    shell.next("status")
    assert "Typing hi." not in speaker.said


def test_talking_to_skyhop_hushes_it():
    shell, speaker = talking([reply("Hi.")])
    shell.send(type="voice.start")
    assert speaker.hushed == 1
    shell.send(type="task.run", text="hello")
    assert speaker.hushed == 2


def test_muting_the_microphone_or_turning_captions_off_hushes_it_too():
    shell, speaker = talking()
    shell.send(type="voice.stop", cancel=True)
    assert speaker.hushed == 1
    shell.send(type="settings.save", provider="openai", speak_captions=False)
    assert speaker.hushed == 2
    shell.send(type="voice.hush")  # the settings window closed during a preview
    assert speaker.hushed == 3


def test_a_caption_that_comes_after_stop_is_not_spoken():
    shell, speaker = talking([reply("Hi.")])
    shell.send(type="task.run", text="hello")
    shell.next("finished")
    _until(lambda: speaker.said == ["Hi."])
    shell.engine.agent.stop()
    shell.engine.on_agent_event("assistant", "One more thing.")
    assert speaker.said == ["Hi."]


def test_a_voice_can_be_heard_and_chosen_in_settings():
    shell, speaker = talking()
    shell.send(type="settings.get", id=1)
    assert "marius" in shell.reply_to(1)["result"]["voices"]
    shell.send(type="voice.preview", voice="marius")
    assert shell.next("preview") == {"type": "preview", "voice": "marius", "state": "loading"}
    assert speaker.voice == "alba"  # heard, not chosen yet
    shell.send(type="settings.save", id=2, provider="openai", speaker_voice="marius")
    assert shell.reply_to(2)["ok"] is True
    assert speaker.voice == "marius" and shell.saved[-1].speaker_voice == "marius"


def test_an_unknown_voice_is_refused():
    shell, speaker = talking()
    shell.send(type="settings.save", id=1, provider="openai", speaker_voice="../secrets")
    assert shell.reply_to(1)["ok"] is False and speaker.voice == "alba"
    shell.send(type="voice.preview", id=2, voice="hf://someone/else.wav")
    assert shell.reply_to(2)["ok"] is False


def test_speaking_can_be_turned_off_in_settings():
    shell, _ = talking()
    shell.send(type="settings.save", id=1, provider="openai", speak_captions=False)
    assert shell.reply_to(1)["ok"] is True
    shell.send(type="settings.get", id=2)
    result = shell.reply_to(2)["result"]
    assert result["config"]["speak_captions"] is False and result["can_speak"] is True


def quick_voice(shell, *said):
    """A computer that writes words down in no time, so there is no rest between two looks."""
    recorder = with_voice(shell, *said)
    shell.send(type="voice.start")
    shell.send(type="voice.watch", on=True)
    return recorder


def test_words_show_while_they_are_said():
    shell = Shell([reply("Hello.")])
    recorder = quick_voice(shell, "Hey Sky, open", "Hey Sky, open YouTube", "Hey Sky, open YouTube please")
    recorder.on_talk()
    first = shell.next("hearing")
    assert (first["text"], first["over"]) == ("open", False)  # as the task will read
    shell.engine.words_after = 0.0
    recorder.on_talk()
    assert shell.next("hearing")["text"] == "open YouTube"
    recorder.on_done()
    assert shell.next("transcript")["text"] == "open YouTube please"


def test_words_not_said_to_skyhop_show_too_and_noise_clears_them():
    shell = Shell([])
    shell.engine.cfg.wake_word = False
    recorder = quick_voice(shell, "the battery lasts two days", "")
    shell.engine.awake_until = 0.0
    recorder.on_done()
    left = shell.next("hearing")
    assert (left["text"], left["over"]) == ("the battery lasts two days", True)
    recorder.on_done()
    assert shell.next("hearing")["text"] == ""


def test_words_written_down_late_do_not_show():
    """After the sentence ended, or when newer words already show."""
    shell = Shell([])
    recorder = quick_voice(shell)
    old, new = shell.engine._draft(), shell.engine._draft()
    shell.engine._show_words(new, "open the calendar")
    shell.engine._show_words(old, "open the")
    assert shell.next("hearing")["text"] == "open the calendar"
    late = shell.engine._draft()
    shell.engine._sentence_over()
    shell.engine._show_words(late, "open the calendar now")
    with pytest.raises(AssertionError):
        shell.next("hearing", timeout=0.2)
    assert recorder.open


def test_words_are_only_written_down_early_when_they_can_be_seen():
    shell = Shell([])
    recorder = quick_voice(shell)
    heard = []
    shell.engine.transcribe = lambda wav: heard.append(wav) or "open"
    shell.send(type="voice.watch", on=False)
    recorder.on_talk()
    assert not heard
    shell.send(type="voice.watch", on=True)
    for busy in ("running", "asking"):
        setattr(shell.engine, busy, True)
        recorder.on_talk()
        setattr(shell.engine, busy, False)
    assert not heard
    recorder.on_talk()
    assert heard == [b"so far"]


def test_an_older_sentence_does_not_clear_the_words_being_said():
    """Twenty seconds of quiet are written down too, and the user may start speaking meanwhile."""
    shell = Shell([])
    shell.engine.cfg.wake_word = False
    recorder = quick_voice(shell)
    shell.engine.awake_until = 0.0
    quiet = shell.engine._sentence_over()
    shell.engine._show_words(shell.engine._draft(), "open the")
    assert shell.next("hearing")["text"] == "open the"
    for old in ("", "the battery lasts two days"):
        shell.engine.transcribe = lambda wav, old=old: old
        shell.engine._hear(b"wav", True, None, quiet)
    with pytest.raises(AssertionError):
        shell.next("hearing", timeout=0.2)
    assert recorder.open


def test_a_slow_computer_does_not_write_long_sentences_down_early(monkeypatch):
    """It would hold up the transcript that starts the task."""
    shell = Shell([])
    recorder = quick_voice(shell)
    now = [100.0]
    monkeypatch.setattr("skyhop.engine.time.monotonic", lambda: now[0])
    looks = []

    def slow(wav):
        looks.append(now[0])
        now[0] += len(wav) / 1000
        return "open"

    shell.engine.transcribe = slow
    for n in range(1, 60):
        recorder.so_far = lambda n=n: b"x" * 50 * n
        recorder.on_talk()
        now[0] += 0.4
    # They come further apart as they take longer, and stop at the first that takes too long.
    gaps = [b - a for a, b in zip(looks, looks[1:])]
    assert 4 <= len(looks) <= 12 and gaps[-1] > gaps[0] and looks[-1] < now[0] - 8
    recorder.so_far = lambda: b"x" * 400
    recorder.on_talk()
    assert len(looks) == len(gaps) + 1
    for _ in range(9):
        shell.engine._sentence_over()
    recorder.on_talk()
    assert len(looks) == len(gaps) + 2  # perhaps it was only busy: tried again some sentences later


def test_words_skyhop_talks_over_leave_the_field():
    shell = Shell([])
    quick_voice(shell)
    late = shell.engine._draft()
    shell.engine._show_words(late, "open the")
    assert shell.next("hearing")["text"] == "open the"
    shell.engine._dropped()
    gone = shell.next("hearing")
    assert (gone["text"], gone["over"]) == ("", True)
    shell.engine._show_words(late, "open the door")
    with pytest.raises(AssertionError):
        shell.next("hearing", timeout=0.2)


def test_on_windows_no_task_starts_before_the_user_allows_it(monkeypatch):
    monkeypatch.setattr("skyhop.engine.asks_itself", lambda: True)
    shell = Shell([reply("Done.")])
    shell.send(type="access.get", id=1)
    assert shell.reply_to(1)["result"] == {"system": "windows", "screen": False}
    shell.send(type="task.run", text="scroll down")  # a quick command presses keys without the AI
    assert "Press Allow" in shell.next("finished")["answer"]
    shell.send(type="task.run", text="say done")
    assert "Press Allow" in shell.next("finished")["answer"]
    assert not shell.client.requests and not shell.executor.calls

    shell.send(type="access.screen", id=2)
    assert shell.reply_to(2)["result"] == {"system": "windows", "screen": True, "problem": ""}
    assert shell.saved[-1].access
    shell.send(type="task.run", text="say done")
    assert shell.next("finished")["answer"] == "Done."


def test_elsewhere_nothing_is_asked():
    shell = Shell()
    shell.send(type="access.get", id=1)
    assert shell.reply_to(1)["result"] == {"system": "", "screen": True}
