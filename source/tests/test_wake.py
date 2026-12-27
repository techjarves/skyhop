"""Only "Hey Sky" starts a task, nothing said to Skyhop is lost, and typing is not speech."""

import json
import threading
import time

import numpy as np
import pytest

from conftest import reply, tool_call
from skyhop import heard, wake
from skyhop.config import Config, load_config
from skyhop.voice import QUIET_SECONDS, Recorder
from test_core import voice_block
from test_engine import Shell, always_on, with_voice


@pytest.mark.parametrize("said, rest", [
    ("Hey Sky, open Mail.", "open Mail."), ("hi skye open it", "open it"), ("Hey Sky.", ""),
    ("Hey Skyplay the second video", "play the second video"), ("and that is it. Hey Sky, pause", "pause"),
    ("Sky is blue today", None), ("Hey Skylar, come here", None), ("Skyscrapers are tall", None), ("Hey you", None),
])
def test_what_was_said_to_skyhop(said, rest):
    assert wake.after("Hey Sky", said) == rest


def test_one_word_counts_only_where_a_sentence_begins():
    assert wake.after("Computer", "Well, computer, open it") == "open it"
    assert wake.after("Computer", "my computer is slow") is None


def test_the_words_can_be_changed_but_not_to_something_that_would_misfire():
    assert wake.clean("  hey   Jarvis! ") == "hey Jarvis" and wake.clean("") == "Hey Sky"
    assert wake.clean("नमस्ते स्काई") == "नमस्ते स्काई"
    for bad in ("Sky", "open mail", "yes please", "one two three four five"):
        with pytest.raises(ValueError):
            wake.clean(bad)
    shell = always_on([reply("Opened.")])
    recorder = with_voice(shell, "Hey Sky, open it", "Hey Buddy, open the calendar")
    shell.send(type="settings.save", id=1, provider="openai", model="m", api_key="sk-test", wake_phrase="Hey Buddy")
    assert shell.reply_to(1)["ok"]
    shell.engine.listen()
    assert shell.next("recording")["phrase"] == "Hey Buddy"
    recorder.on_done()
    recorder.on_done()
    assert shell.next("transcript")["text"] == "open the calendar"


def test_settings_from_before_wait_for_the_wake_words(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"provider": "openai", "wake_word": False}))
    assert load_config(path).wake_word is True
    path.write_text(json.dumps({"provider": "openai", "wake_word": False, "wake_phrase": "Hey Sky"}))
    assert load_config(path).wake_word is False  # turned off since


def test_a_long_instruction_is_a_task():
    long = "open the mail and " + "tell Sam about the plan for the week " * 12
    shell = always_on([reply("Done.")])
    recorder = with_voice(shell, f"Hey Sky, {long}")
    shell.engine.listen()
    recorder.on_done()
    assert shell.next("transcript")["text"] == long.strip()


def test_pieces_of_one_long_instruction_become_one_task():
    shell = always_on([reply("Done.")])
    recorder = with_voice(shell, "so that was my day. Hey Sky, write to Sam that the", "meeting moved and", "ask for the slides.")
    shell.engine.listen()
    began = time.monotonic()
    for cut in (True, True, False):
        recorder.last = (began, cut)
        recorder.on_done()
    assert shell.next("transcript")["text"] == "write to Sam that the meeting moved and ask for the slides."
    shell.next("finished")
    assert len(shell.client.requests) == 1


def test_a_long_video_is_dropped_piece_by_piece():
    shell = always_on()
    recorder = with_voice(shell, "welcome back to the", "channel, open the app and")
    shell.engine.listen()
    for cut in (True, False):
        recorder.last = (time.monotonic(), cut)
        recorder.on_done()
    time.sleep(0.2)
    assert shell.client.requests == [] and not shell.engine.running


def running_task(*said, confirm_all=True):
    shell = always_on([reply(calls=[tool_call("1", "type_text", json.dumps({"text": "hi"}))]), reply("Done.")], confirm_all=confirm_all)
    recorder = with_voice(shell, "Hey Sky, write to Sam", *said)
    shell.engine.listen()
    recorder.on_done()
    shell.next("confirm")
    return shell, recorder


def test_a_yes_without_the_wake_words_allows_nothing_and_says_how():
    shell, recorder = running_task("Yes.", "Hey Sky, yes.")
    recorder.on_done()
    while "Hey Sky, go ahead" not in shell.next("status")["text"]:
        pass
    assert shell.engine.asking and shell.executor.calls == []
    recorder.on_done()
    shell.next("finished")
    assert [c[0] for c in shell.executor.calls] == ["type"]


def test_an_unclear_word_is_never_taken_for_a_yes():
    shell, recorder = running_task("Hey Sky, 1s.", "Hey Sky, know!")
    recorder.on_done()
    while "didn't catch" not in shell.next("status")["text"]:
        pass
    assert shell.engine.asking
    recorder.on_done()  # a "no" that was written down wrong
    shell.next("finished")
    assert shell.executor.calls == [] and "1s" not in json.dumps(shell.client.requests[1]["messages"])


def test_what_follows_a_spoken_task_is_not_taken_for_talk():
    assert heard.may_follow("Tell him that I will be ten minutes late.") and not heard.is_order("Tell him that I will be late.")
    assert heard.is_video("Welcome back to my channel") and not heard.is_video("and tell him I will be late")
    shell = always_on([reply("Sent."), reply("Sent that too.")])
    recorder = with_voice(shell, "Hey Sky, write to Sam", "Tell him that I will be ten minutes late.")
    shell.engine.listen()
    recorder.on_done()
    shell.next("finished")
    recorder.last = (time.monotonic(), False)
    recorder.on_done()
    assert shell.next("finished")["answer"] == "Sent that too."


def test_after_hey_sky_alone_a_yes_allows():
    shell, recorder = running_task("Hey Sky.", "Yes.")
    recorder.on_done()
    time.sleep(0.1)
    recorder.on_done()
    shell.next("finished")
    assert [c[0] for c in shell.executor.calls] == ["type"]


def test_a_plain_no_refuses():
    shell, recorder = running_task("No.")
    recorder.on_done()
    shell.next("finished")
    assert shell.executor.calls == []


def test_talk_in_the_room_does_not_change_a_running_task():
    shell, recorder = running_task("I told him we would be late", "and copy Alex")
    shell.engine.more_until = 0.0  # a while after the task was said
    recorder.on_done()
    time.sleep(0.1)
    shell.engine.more_until = time.monotonic() + 5  # and right after it
    recorder.on_done()
    time.sleep(0.1)
    shell.send(type="task.confirm", ok=True)
    shell.next("finished")
    sent = json.dumps(shell.client.requests[1]["messages"])
    assert "and copy Alex" in sent and "late" not in sent


def test_only_what_is_said_to_skyhop_shows_while_it_is_said():
    shell = always_on()
    recorder = with_voice(shell, "the weather is nice", "Hey Sky, open the")
    shell.engine.listen()
    shell.send(type="voice.watch", on=True)
    recorder.on_pause(b"wav", 1)
    recorder.on_pause(b"wav", 2)
    assert shell.next("hearing")["text"] == "open the"


def test_it_waits_longer_for_someone_who_is_thinking():
    shell = always_on()
    recorder = with_voice(shell, "someone else talking", "Hey Sky, send a mail to", "Hey Sky, scroll down", "Hey Sky, open my calendar")
    shell.engine.simple = lambda text: text == "scroll down"
    shell.engine.listen()
    for version in range(4):
        recorder.on_pause(b"wav", version)
    assert [quiet for quiet, _ in recorder.waits] == [heard.GOES_ON, heard.COMPLETE, heard.SHORT]
    assert recorder.quiet > QUIET_SECONDS


def feed(rec, blocks, start=0.0):
    for i, block in enumerate(blocks):
        rec._chunk(block, start + i * 0.05)
    return start + len(blocks) * 0.05


VOICE, QUIET = voice_block(0.1), np.zeros((800, 1), dtype="int16")


def keys():
    """50 ms with a key press in it: loud, and without a pitch."""
    noise = np.random.default_rng(1).normal(0, 1, 800) * np.exp(-np.arange(800) / 100)
    return (noise / np.abs(noise).max() * 16000).astype("int16").reshape(-1, 1)


def test_typing_is_not_speech_and_does_not_keep_a_sentence_open():
    rec, done = Recorder(), threading.Event()
    rec._arm(None, done.set, True, None, 0.0)
    now = feed(rec, [keys(), QUIET, QUIET] * 40)
    assert not done.wait(0.1) and not rec._detector.heard
    now = feed(rec, [VOICE] * 20, now)
    feed(rec, [keys(), QUIET] * 12, now)
    assert done.wait(2)


def test_a_sentence_can_be_given_more_time_until_it_ends():
    rec, ends = Recorder(), []
    rec._arm(None, lambda: ends.append(rec.last), True, None, 0.0)
    now = feed(rec, [VOICE] * 20 + [QUIET] * 8)
    rec.wait(rec.version, 2.0, 60.0)
    now = feed(rec, [QUIET] * 20, now)
    time.sleep(0.1)
    assert ends == []  # over a second of quiet
    now = feed(rec, [VOICE] * 10 + [QUIET] * 45, now)
    time.sleep(0.1)
    assert len(ends) == 1 and ends[0][1] is False
    now = feed(rec, [VOICE] * 20 + [QUIET] * 17, now)
    time.sleep(0.1)
    assert len(ends) == 2  # the next one is judged as usual


def test_a_sentence_that_starts_after_a_long_quiet_is_not_cut():
    rec, ends = Recorder(), []
    rec._arm(None, lambda: ends.append(rec.last), True, None, 0.0)
    now = feed(rec, [QUIET] * 380)  # 19 seconds
    now = feed(rec, [VOICE] * 100, now)
    time.sleep(0.1)
    assert ends == [] and len(rec._chunks) < 130
    feed(rec, [VOICE] * 320, now)  # 21 seconds of talk
    time.sleep(0.1)
    assert len(ends) == 1 and ends[0][1] is True  # it goes on in the next piece
