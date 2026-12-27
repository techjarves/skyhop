"""Ending a task in the same reply as its last step, repeats, and replies that break off."""

import json

import pytest
from conftest import FakeClient, FakeTime, live_screen, make_shot, reply, tool_call

from skyhop.agent import STUCK, Agent
from skyhop.check import explain, passing, trouble
from skyhop.elements import Element, Page
from skyhop.tools import ToolBox

FILL = ["one", "two", "three", "four", "five", "six"]


def step(name, n="s", **args):
    return tool_call(n, name, json.dumps(args))


def finish(answer="Saved it."):
    return step("finish", "f", answer=answer)


class Window:
    """A window whose text is given, and changes when something is done to it."""

    def __init__(self, executor, *pages):
        self.executor, self.pages = executor, pages

    def page(self, bounds):
        lines = self.pages[min(len(self.executor.calls), len(self.pages) - 1)]
        save = Element("button", "Save", True, (0, 0, 20, 20))
        return Page([*lines, save], title="Notes", covered=1.0, inside=9)

    def check(self, el): pass
    def press(self, el): return self.executor.calls.append(("press", el.name)) or "press"


def agent_for(executor, *replies, capture=make_shot, reader=None):
    client, time = FakeClient(replies), FakeTime()
    box = ToolBox(executor, capture=capture, sleep=time.sleep, clock=time.clock, reader=reader)
    return Agent(client, "m", box, confirm=lambda text: True), client


def told(client, call="f"):
    return [m["content"] for m in client.requests[-1]["messages"] if m.get("tool_call_id") == call]


def test_the_last_step_and_the_answer_come_in_one_reply(executor):
    agent, client = agent_for(executor, reply(calls=[step("click", x=5, y=5), finish()]), capture=live_screen(executor))
    heard = []
    agent.on_event = lambda kind, text: heard.append((kind, text))
    assert agent.run("save it") == "Saved it." and len(client.requests) == 1
    assert heard[-1] == ("answer", "Saved it.") and "finish" not in str(heard)
    assert agent.messages[-1] == {"role": "tool", "tool_call_id": "f", "content": "Finished."}  # the next task can follow


def test_a_window_that_changed_is_enough(executor):
    agent, client = agent_for(executor, reply(calls=[step("press", element=1), finish()]), reader=Window(executor, FILL, [*FILL, "Saved"]))
    assert agent.run("save it") == "Saved it." and len(client.requests) == 1


def test_a_last_step_that_changed_nothing_is_looked_at(executor):
    agent, client = agent_for(executor, reply(calls=[step("click", x=5, y=5), finish()]), reply("It did not react."))
    assert agent.run("save it") == "It did not react."
    assert told(client) == ["Not finished yet: the last step changed nothing on the screen. Look at the screen now."]


def test_of_several_steps_the_last_one_counts(executor):
    """Typing changed the picture, Enter did nothing: the list knows."""
    page = [*FILL, "typed words"]
    agent, client = agent_for(executor, reply(calls=[step("press", "a", element=1), step("press_keys", "b", keys=["enter"]), finish()]),
                              reply("Enter did nothing."), capture=live_screen(executor), reader=Window(executor, FILL, page, page))
    assert agent.run("search") == "Enter did nothing."


def test_a_message_that_needs_an_answer_is_looked_at(executor):
    agent, client = agent_for(executor, reply(calls=[step("press", element=1), finish()]), reply("The disk is full."),
                              reader=Window(executor, FILL, [*FILL, "Could not save the file"]))
    assert agent.run("save it") == "The disk is full."
    assert "a message on the screen" in told(client)[0]


def test_such_words_on_another_page_mean_nothing(executor):
    news = [f"Story {word} about an error" for word in "abcdefghijklmnopqrstuvwxyzABCDEF"]
    agent, client = agent_for(executor, reply(calls=[step("press", element=1), finish("Opened the news.")]), reader=Window(executor, FILL, news))
    assert agent.run("open the news") == "Opened the news." and len(client.requests) == 1


def test_an_app_that_is_there_is_not_waited_for_again(executor):
    agent, _ = agent_for(executor, reply(calls=[step("open", "a", target="Notes"), step("wait", "b", seconds=3), step("press_keys", "c", keys=["mod", "c"])]),
                         reply("Copied."), reader=Window(executor, FILL, [*FILL, "Notes"]))
    start = agent.toolbox.clock()
    agent.run("copy it")
    assert agent.toolbox.clock() - start < 2


def test_a_shortcut_may_show_nothing(executor):
    agent, client = agent_for(executor, reply(calls=[step("press_keys", keys=["mod", "c"]), finish("Copied.")]))
    assert agent.run("copy it") == "Copied." and len(client.requests) == 1


def test_a_paste_has_to_show(executor):
    """Seen for real: Enter worked, the paste after it did not, and the task said it was done."""
    page = [*FILL, "socks"]
    agent, client = agent_for(executor, reply(calls=[step("press_keys", "a", keys=["enter"]), step("press_keys", "b", keys=["mod", "v"]), finish("Pasted.")]),
                              reply("The paste did not work."), capture=live_screen(executor), reader=Window(executor, page, page, page))
    assert agent.run("paste it") == "The paste did not work."
    assert "changed nothing" in told(client)[0]


def test_a_late_step_does_not_pass_for_the_last_one(executor):
    """What Enter does shows a moment later, after the paste was sent."""
    agent, client = agent_for(executor, reply(calls=[step("press_keys", "a", keys=["enter"]), step("press_keys", "b", keys=["mod", "v"]), finish("Pasted.")]),
                              reply("The paste did not work."))
    clock = agent.toolbox.clock
    done = []

    class Late(Window):
        def page(self, bounds):
            if executor.calls and not done:
                done.append(clock())
            shown = done and clock() - done[0] >= 0.1
            return Page([*FILL, *(["new line"] if shown else [])], title="Notes", covered=1.0, inside=9)
    agent.toolbox.reader = Late(executor)
    assert agent.run("paste it") == "The paste did not work."


def test_asking_for_a_look_is_not_finishing(executor):
    agent, client = agent_for(executor, reply(calls=[step("screenshot"), finish()]), reply("It is blue."))
    assert agent.run("what colour is it") == "It is blue."
    assert "you asked for the screen" in told(client)[0]


def test_finish_alone_is_an_answer(executor):
    agent, client = agent_for(executor, reply(calls=[finish("It is noon.")]))
    assert agent.run("what time is it") == "It is noon." and len(client.requests) == 1


def test_a_step_that_failed_or_was_declined_is_not_finishing(executor):
    agent, client = agent_for(executor, reply(calls=[step("click", x=5, y=5, sensitive=True), finish("Sent.")]), reply("I did not send it."))
    agent.confirm = lambda text: False
    assert agent.run("send it") == "I did not send it."
    assert "a step did not work" in told(client)[0]


def test_words_said_during_the_last_reply_are_not_lost(executor):
    agent, client = agent_for(executor, reply("All done."), reply("Closed it too."))
    create = client._create

    def talk(**request):
        if not client.requests:
            agent.steer("and close it")
        return create(**request)
    client.chat.completions.create = talk
    assert agent.run("save it") == "Closed it too."
    assert "and close it" in str(client.requests[1]["messages"][-1])


def test_the_bridges_keep_their_own_way(executor):
    agent, client = agent_for(executor, reply("Hi."))
    client.says_done = True
    agent.reset()
    agent.run("hi")
    assert "finish" not in str([t["function"]["name"] for t in client.requests[0]["tools"]]) and "`finish`" not in agent.messages[0]["content"]


def test_the_same_step_without_effect_is_not_run_for_ever(executor):
    again = [reply(calls=[step("click", str(n), x=5, y=5, reason=f"try {n}")]) for n in range(9)]
    agent, client = agent_for(executor, *again)
    assert agent.run("press it") == STUCK
    assert len(executor.calls) == 2 and len(client.requests) == 5
    assert "did exactly this 2 times" in told(client, "2")[0]


def test_a_repeat_that_does_something_goes_on(executor):
    pages = [reply(calls=[step("press_keys", str(n), keys=["pagedown"])]) for n in range(6)]
    agent, _ = agent_for(executor, *pages, reply("At the end."), capture=live_screen(executor))
    assert agent.run("scroll") == "At the end." and len(executor.calls) == 6


def test_the_same_key_many_times_in_one_turn_is_one_try(executor):
    agent, _ = agent_for(executor, reply(calls=[step("press_keys", str(n), keys=["down"]) for n in range(8)]), reply("There."))
    assert agent.run("go down 8") == "There." and len(executor.calls) == 8


def test_volume_can_go_up_step_by_step(executor):
    agent, _ = agent_for(executor, *[reply(calls=[step("press_keys", str(n), keys=["volumeup"])]) for n in range(5)], reply("Louder."))
    assert agent.run("louder") == "Louder." and len(executor.calls) == 5


class RemoteProtocolError(Exception):
    pass


class Breaks:
    """A stream that gives some of its reply and then breaks off."""

    def __init__(self, whole, error=RemoteProtocolError("peer closed connection")):
        self.whole, self.error = whole, error

    def __iter__(self):
        from types import SimpleNamespace as S

        message = self.whole.choices[0].message
        for n, call in enumerate(message.tool_calls or []):
            yield S(choices=[S(delta=S(content=None, tool_calls=[S(index=n, id=call.id, complete=True, function=call.function)]))])
        yield S(choices=[S(delta=S(content=message.content, tool_calls=None))])
        raise self.error

    def close(self): pass


def test_a_reply_that_breaks_off_is_asked_for_again(executor):
    agent, client = agent_for(executor, Breaks(reply("Half an ans")), reply("The whole answer."))
    assert agent.run("tell me") == "The whole answer." and len(client.requests) == 2


def test_but_never_after_something_was_done(executor):
    agent, client = agent_for(executor, Breaks(reply(calls=[step("click", x=5, y=5)])), reply("Never asked."))
    with pytest.raises(RemoteProtocolError):
        agent.run("send it")
    assert len(client.requests) == 1 and len(executor.calls) == 1


def test_it_is_asked_for_again_only_once(executor):
    agent, client = agent_for(executor, Breaks(reply("a")), Breaks(reply("b")), reply("c"))
    with pytest.raises(RemoteProtocolError):
        agent.run("tell me")
    assert len(client.requests) == 2


def status(code, text=""):
    return type("APIStatusError", (Exception,), {"status_code": code})(text)


def test_what_may_pass_by_itself():
    assert passing(status(529)) and passing(status(500)) and passing(status(200, "overloaded_error"))
    assert not passing(status(401)) and not passing(status(429)) and not passing(ValueError("overloaded"))


def test_errors_in_words_for_the_user():
    assert "too busy" in explain(status(529)) and "credit" in trouble(status(402))
    assert "internet" in trouble(RemoteProtocolError("peer closed"))
    assert trouble(ValueError("no screen")) == "Something went wrong: no screen"
