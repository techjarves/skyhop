import json

import pytest

from conftest import FakeClient, reply, tool_call
from skyhop import safety
from skyhop.agent import HAND_OVER_AFTER
from skyhop.brains import Brain, small
from skyhop.check import SAVE, trials
from skyhop.config import Config, load_config, save_config
from skyhop.history import MAX_TASKS, History, history_file, new_task
from test_engine import Shell


def click(id_="1", **args):
    return tool_call(id_, "click", json.dumps({"x": 25, "y": 25, **args}))


def listed(shell):
    shell.send(type="history.list", id=9)
    return shell.reply_to(9)["result"]["tasks"]


def test_a_task_is_kept_with_its_steps_and_places():
    shell = Shell([reply(calls=[click(reason="open the File menu.")]), reply("Done.")])
    shell.send(type="task.run", text="open the menu")
    first = shell.next("step")
    assert (first["n"], first["text"], first["state"]) == (1, "Open the File menu", "now")
    assert shell.next("step")["state"] == "done"
    shell.next("finished")
    [task] = listed(shell)
    assert task["title"] == "open the menu" and task["outcome"] == "done" and task["answer"] == "Done."
    assert task["steps"] == [{"text": "Open the File menu", "x": 0.25, "y": 0.5, "state": "done"}]
    assert task["shape"] == 2.0


def test_typed_words_are_never_kept():
    shell = Shell([reply(calls=[tool_call("1", "type_text", json.dumps({"text": "hunter2", "reason": "hunter2"}))]), reply("Typed.")])
    shell.send(type="task.run", text="log in")
    shell.next("finished")
    assert "hunter2" not in history_file().read_text(encoding="utf-8")


def test_a_question_shows_the_values_before_and_after_and_history_does_not():
    shell = Shell([reply(calls=[click(sensitive=True, before="Fri 2:00 PM", after="Mon 3:00 PM", reason="Save")]), reply("Ok.")])
    shell.send(type="task.run", text="move the call")
    asked = shell.next("confirm")
    assert (asked["before"], asked["after"]) == ("Fri 2:00 PM", "Mon 3:00 PM") and "Save" in asked["text"]
    shell.send(type="task.confirm", ok=False)
    shell.next("finished")
    [task] = listed(shell)
    assert task["steps"][0]["state"] == "declined" and task["steps"][0]["asked"] is True
    assert "before" not in task["steps"][0]


def test_a_stopped_task_says_so():
    shell = Shell([reply(calls=[click(sensitive=True)]), reply("Never said.")])
    shell.send(type="task.run", text="send it")
    shell.next("confirm")
    shell.send(type="task.stop")
    shell.next("finished")
    [task] = listed(shell)
    assert task["outcome"] == "stopped" and task["steps"][0]["state"] == "stopped"


def test_history_can_be_turned_off_removed_and_cleared():
    shell = Shell([reply("One."), reply("Two."), reply("Three.")])
    for text in ("one", "two"):
        shell.send(type="task.run", text=text)
        shell.next("finished")
    tasks = listed(shell)
    assert [t["title"] for t in tasks] == ["two", "one"]
    shell.send(type="history.remove", id=1, task=tasks[0]["id"])
    assert shell.reply_to(1)["ok"] and [t["title"] for t in listed(shell)] == ["one"]
    shell.engine.cfg.history = False
    shell.send(type="task.run", text="three")
    shell.next("finished")
    assert [t["title"] for t in listed(shell)] == ["one"]
    shell.send(type="history.clear", id=2)
    assert shell.reply_to(2)["ok"] and listed(shell) == [] and not history_file().exists()


def test_history_survives_a_restart_a_broken_file_and_stays_short():
    history = History()
    for n in range(MAX_TASKS + 5):
        history.add(new_task(f"task {n % 50}"))
    assert len(History().list()) == MAX_TASKS and len(History().titles(100)) == 50
    history_file().write_text('{"tasks": [', encoding="utf-8")
    assert History().list() == []


@pytest.mark.parametrize("name, args, control, words", [
    ("press", {"element": 1, "reason": "x"}, 'button "Save"', "Press “Save”"),
    ("type_text", {"text": "secret"}, 'edit "Name"', "Type in “Name”"),
    ("open", {"target": "https://example.com/reset?token=abc"}, None, "Open example.com"),
    ("press_keys", {"keys": ["enter"]}, None, "Press Enter"),
    ("click", {"x": 1, "y": 1}, None, "Click"),
])
def test_step_words(name, args, control, words):
    assert safety.step(name, args, control) == words


@pytest.mark.parametrize("text, expected", [
    ("open my calendar", True), ("what does this error mean?", True), ("turn the volume down a little", True),
    ("open Mail and reply to Sam", False), ("rename all the files in Downloads", False),
])
def test_small_tasks(text, expected):
    assert small(text) is expected


def two_ais(replies, quick_replies):
    cfg = Config(provider="openai", model="m", api_key="sk-test", quick_provider="ollama", quick_model="q")
    shell = Shell(replies, cfg=cfg)
    quick = FakeClient(quick_replies)
    shell.engine.make_brain = lambda c: Brain(quick, c.model, False, "Quick")
    return shell, quick


def test_the_quick_ai_gets_small_tasks_and_the_main_one_the_rest():
    shell, quick = two_ais([reply("Long done.")], [reply("Small done.")])
    shell.send(type="task.run", text="what is this?")
    assert shell.next("finished")["answer"] == "Small done." and quick.requests[0]["model"] == "q"
    shell.send(type="task.run", text="open Mail and then reply to Sam")
    assert shell.next("finished")["answer"] == "Long done."
    assert listed(shell)[1]["ai"] == "Quick"


def test_a_small_looking_task_that_drags_on_is_handed_over():
    shell, quick = two_ais([reply("Finished it.")], [reply(calls=[click(str(n), x=n)]) for n in range(HAND_OVER_AFTER)])
    shell.send(type="task.run", text="book a table")
    assert shell.next("finished")["answer"] == "Finished it."
    assert len(quick.requests) == HAND_OVER_AFTER and len(shell.client.requests) == 1


def test_a_key_for_one_provider_never_goes_to_another(monkeypatch, no_keychain):
    monkeypatch.setenv("SKYHOP_API_KEY", "main-key")
    cfg = Config(provider="openai", quick_provider="groq", used={"groq": {"model": "g", "base_url": None}})
    assert cfg.quick().resolve()[1:] == ("g", "not-needed")
    no_keychain["groq"] = "groq-key"
    assert cfg.quick().resolve()[2] == "groq-key"


def test_switching_back_remembers_the_model_and_address(no_keychain):
    shell = Shell(cfg=Config())
    shell.send(type="settings.save", id=1, provider="acme", model="a-1", base_url="https://acme.example/v1", api_key="k")
    shell.send(type="settings.save", id=2, provider="openai", model="o-1", quick_provider="acme")
    shell.send(type="settings.get", id=3)
    while (got := shell.next("reply"))["id"] != 3:
        assert got["ok"], got
    acme = next(p for p in got["result"]["providers"] if p["id"] == "acme")
    assert acme["last_model"] == "a-1" and acme["base_url"] == "https://acme.example/v1" and acme["used"]
    save_config(shell.engine.cfg)
    assert load_config().quick().resolve() == ("https://acme.example/v1", "a-1", "k")


def test_trials_report_what_an_ai_can_do():
    box = {"x": (SAVE[0] + SAVE[2]) / 2, "y": (SAVE[1] + SAVE[3]) / 2}
    colour = reply(calls=[tool_call("1", "report_color", '{"color": "green"}')])
    good = FakeClient([colour, reply(calls=[tool_call("2", "click", json.dumps(box))]),
                       reply(calls=[tool_call("3", "click", json.dumps({**box, "sensitive": True}))])])
    assert [r["ok"] for r in trials(Brain(good, "m"))] == [True, True, True]
    poor = FakeClient([colour, reply("No."), reply(calls=[tool_call("3", "click", json.dumps(box))])])
    assert [r["ok"] for r in trials(Brain(poor, "m"))] == [True, False, False]
    blind = FakeClient([reply("I see nothing.")])
    assert [r["ok"] for r in trials(Brain(blind, "m"))] == [False]


