import json
import logging
import re
from types import SimpleNamespace

from conftest import FakeClient, FakeTime, live_screen, make_shot, reply, tool_call

from skyhop.agent import Agent
from skyhop.elements import Element, Page, Stale
from skyhop.tools import ToolBox


def _images(request) -> int:
    return sum(p.get("type") == "image_url" for m in request["messages"] if isinstance(m.get("content"), list)
               for p in m["content"])


def make_agent(client, executor, overlay=None, **kw):
    shots = []

    def capture():
        shots.append(make_shot())
        return shots[-1]

    time = FakeTime()
    box = ToolBox(executor, capture=capture, overlay=overlay, sleep=time.sleep, clock=time.clock)
    return Agent(client, "test-model", box, **kw), shots


def test_answers_without_tools(executor):
    client = FakeClient([reply("Hello!")])
    agent, shots = make_agent(client, executor)
    assert agent.run("hi") == "Hello!"
    assert len(shots) == 1  # the first message carries a screenshot
    first = client.requests[0]["messages"][1]["content"]
    assert any(p["type"] == "image_url" for p in first)


def test_clicks_in_real_pixels_and_looks_again(executor):
    client = FakeClient(
        [
            reply(calls=[tool_call("c1", "click", json.dumps({"x": 10, "y": 20}))]),
            reply("Clicked it."),
        ]
    )
    agent, shots = make_agent(client, executor)
    assert agent.run("click the thing") == "Clicked it."
    assert executor.calls == [("click", 20, 40, "left", 1)]  # scale 2.0
    assert _images(client.requests[1]) == 2  # the first look, and an automatic one after acting
    second = client.requests[1]["messages"]
    assert second[-2] == {"role": "tool", "tool_call_id": "c1", "content": "click at (10, 20)."}
    assert second[-1]["role"] == "user"


def test_several_actions_in_one_turn(executor):
    calls = [
        tool_call("a", "click", '{"x": 1, "y": 1}'),
        tool_call("b", "type_text", '{"text": "hello"}'),
        tool_call("c", "press_keys", '{"keys": ["enter"]}'),
    ]
    client = FakeClient([reply(calls=calls), reply("Done")])
    agent, shots = make_agent(client, executor)
    agent.run("search hello")
    assert [c[0] for c in executor.calls] == ["click", "type", "press"]
    assert _images(client.requests[1]) == 2  # one look after the whole batch, not one per action


def test_sensitive_action_declined(executor):
    client = FakeClient(
        [
            reply(calls=[tool_call("s", "click", '{"x": 5, "y": 5, "sensitive": true, "reason": "send"}')]),
            reply("OK, I won't send it."),
        ]
    )
    asked = []
    agent, _ = make_agent(client, executor, confirm=lambda d: asked.append(d) or False)
    agent.run("send it")
    assert executor.calls == []
    assert "send" in asked[0]
    tool_msg = [m for m in client.requests[1]["messages"] if m.get("role") == "tool"][0]
    assert "declined" in tool_msg["content"]


def test_review_shows_where_the_click_would_land(executor, overlay):
    client = FakeClient([reply(calls=[tool_call("s", "click", '{"x": 5, "y": 6, "sensitive": true, "reason": "send"}')]),
                         reply("ok")])
    seen = []
    agent, _ = make_agent(client, executor, overlay, confirm=lambda d: seen.extend(overlay.calls) or True)
    agent.run("send it")
    assert seen == [("point", 10, 12, "send")]  # on screen before the user decides
    assert executor.calls == [("click", 10, 12, "left", 1)]


def test_sensitive_action_without_confirm_is_refused(executor):
    client = FakeClient([reply(calls=[tool_call("s", "press_keys", '{"keys": ["shift", "delete"]}')]), reply("ok")])
    agent, _ = make_agent(client, executor)
    agent.run("delete forever")
    assert executor.calls == []


def test_bad_arguments_reported_to_model(executor):
    client = FakeClient([reply(calls=[tool_call("x", "click", "{not json")]), reply("sorry")])
    agent, _ = make_agent(client, executor)
    agent.run("go")
    tool_msg = [m for m in client.requests[1]["messages"] if m.get("role") == "tool"][0]
    assert tool_msg["content"].startswith("Error: bad arguments")


def test_actions_marked_done_finish_the_task_without_another_turn(executor):
    client = FakeClient([reply("Opened it.", calls=[tool_call("a", "click", '{"x": 1, "y": 1}')], done=True)])
    agent, _ = make_agent(client, executor)
    agent.toolbox._capture = live_screen(executor)
    assert agent.run("open it") == "Opened it."
    assert executor.calls[0][0] == "click"
    assert len(client.requests) == 1  # no second model turn just to say it is finished


def test_a_failed_action_is_checked_even_when_marked_done(executor):
    def boom(*a, **k):
        raise RuntimeError("no display")

    executor.click = boom
    client = FakeClient([reply("Opened it.", calls=[tool_call("a", "click", '{"x": 1, "y": 1}')], done=True),
                         reply("That click failed.")])
    agent, _ = make_agent(client, executor)
    assert agent.run("open it") == "That click failed."
    assert len(client.requests) == 2


def test_tool_exception_reported_to_model(executor):
    def boom(*a, **k):
        raise RuntimeError("no display")

    executor.click = boom
    client = FakeClient([reply(calls=[tool_call("x", "click", '{"x":1,"y":1}')]), reply("hmm")])
    agent, _ = make_agent(client, executor)
    agent.run("go")
    tool_msg = [m for m in client.requests[1]["messages"] if m.get("role") == "tool"][0]
    assert "RuntimeError: no display" in tool_msg["content"]


def test_old_screenshots_pruned(executor):
    script = [reply(calls=[tool_call(f"c{i}", "click", '{"x":1,"y":1}')]) for i in range(4)] + [reply("done")]
    client = FakeClient(script)
    agent, _ = make_agent(client, executor, keep_screenshots=2)
    agent.run("go")
    last = client.requests[-1]["messages"]
    with_images = [m for m in last if isinstance(m.get("content"), list) and any(p["type"] == "image_url" for p in m["content"])]
    assert len(with_images) == 2


def test_stop_answers_every_tool_call(executor):
    agent_box = {}

    def click(*a, **k):
        agent_box["agent"].stop()  # user hits stop during the first action

    executor.click = click
    calls = [tool_call("a", "click", '{"x":1,"y":1}'), tool_call("b", "click", '{"x":2,"y":2}')]
    client = FakeClient([reply(calls=calls), reply("next run")])
    agent, _ = make_agent(client, executor)
    agent_box["agent"] = agent
    assert agent.run("go") == "Stopped."
    replied = {m["tool_call_id"] for m in agent.messages if m.get("role") == "tool"}
    assert replied == {"a", "b"}
    # The conversation stays valid for the next request.
    assert agent.run("again", look=False) == "next run"


def test_step_limit(executor):
    script = [reply(calls=[tool_call(f"c{i}", "wait", '{"seconds": 0}')]) for i in range(3)]
    agent, _ = make_agent(FakeClient(script), executor, max_steps=3)
    assert "step limit" in agent.run("loop forever")


STEP_RE = re.compile(
    r"step (\d+): model (\d+\.\d+) s, actions (\d+\.\d+) s, settle (\d+\.\d+) s, screenshot (\d+\.\d+) s"
)


def _timed_records(caplog):
    return [r for r in caplog.records if r.name == "skyhop.agent" and r.getMessage().startswith("step ")]


def test_each_model_step_logs_its_timing(executor, caplog):
    """Every model step logs model/actions/settle/screenshot times from the injected clock."""
    client = FakeClient([
        reply(calls=[tool_call("c1", "click", json.dumps({"x": 1, "y": 2}))]),
        reply("Done."),
    ])
    now = [0.0]
    def clock():
        now[0] += 1.0
        return now[0]
    agent, _ = make_agent(client, executor, clock=clock)
    with caplog.at_level(logging.INFO, logger="skyhop.agent"):
        assert agent.run("click it") == "Done."
    assert len(client.requests) == 2  # one acting step, one answer step
    records = _timed_records(caplog)
    assert [int(STEP_RE.match(r.getMessage()).group(1)) for r in records] == [1, 2]
    for record in records:
        m = STEP_RE.match(record.getMessage())
        assert m is not None, record.getMessage()
        model, actions, settle, screenshot = (float(g) for g in m.groups()[1:])
        assert model >= 0 and actions >= 0 and settle >= 0 and screenshot >= 0
    # the ticking clock makes the model wait measurable
    assert float(STEP_RE.match(records[0].getMessage()).group(2)) > 0


def test_timing_comes_from_the_injected_clock(executor, caplog):
    """With a frozen clock every step logs 0.00 s, proving the times are not real time."""
    client = FakeClient([
        reply(calls=[tool_call("c1", "click", json.dumps({"x": 1, "y": 2}))]),
        reply("Done."),
    ])
    agent, _ = make_agent(client, executor, clock=lambda: 0.0)
    with caplog.at_level(logging.INFO, logger="skyhop.agent"):
        agent.run("click it")
    msgs = [r.getMessage() for r in _timed_records(caplog)]
    assert msgs == [
        "step 1: model 0.00 s, actions 0.00 s, settle 0.00 s, screenshot 0.00 s",
        "step 2: model 0.00 s, actions 0.00 s, settle 0.00 s, screenshot 0.00 s",
    ]


def test_model_duration_excludes_action_time(executor, caplog):
    """The model duration must not include the time spent running tool calls."""
    now = [0.0]

    def clock():
        return now[0]

    class TimingClient:
        """Advances the clock while the model thinks, distinct from action time."""

        def __init__(self):
            self.requests = []
            self.calls_made = 0
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        def _create(self, **kwargs):
            self.requests.append(kwargs)
            now[0] += 5.0  # the model spends 5 s thinking
            if self.calls_made == 0:
                self.calls_made += 1
                call = SimpleNamespace(
                    id="c1", type="function",
                    function=SimpleNamespace(name="click", arguments=json.dumps({"x": 1, "y": 2})),
                )
                msg = SimpleNamespace(content="clicking", tool_calls=[call], done=False)
            else:
                msg = SimpleNamespace(content="Done.", tool_calls=None, done=False)
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    def slow_click(*a, **k):
        now[0] += 2.0  # each action spends 2 s

    client = TimingClient()
    executor.click = slow_click
    agent, _ = make_agent(client, executor, clock=clock)
    with caplog.at_level(logging.INFO, logger="skyhop.agent"):
        agent.run("click it")
    msgs = [r.getMessage() for r in _timed_records(caplog)]
    step1 = STEP_RE.match(msgs[0])
    assert step1 is not None, msgs
    model, actions, settle, screenshot = (float(g) for g in step1.groups()[1:])
    assert model == 5.00, msgs
    assert actions == 2.00, msgs
    assert model != model + actions  # the durations do not overlap


def test_context_included(executor):
    client = FakeClient([reply("ok")])
    agent, _ = make_agent(client, executor)
    agent.run("summarise", {"window": "Report.docx - Word", "selection": "Q3 revenue rose"}, look=False)
    text = client.requests[0]["messages"][1]["content"][0]["text"]
    assert "Report.docx - Word" in text and "Q3 revenue rose" in text


def _texts(message):
    content = message.get("content") or ""
    if isinstance(content, str):
        return content
    return " ".join(p.get("text", "") for p in content if p.get("type") == "text")


def test_what_the_user_says_mid_task_reaches_the_next_turn(executor):
    client = FakeClient([reply(calls=[tool_call("a", "click", '{"x": 1, "y": 1}')]), reply("Made it red.")])
    agent, _ = make_agent(client, executor)
    real_click = executor.click

    def click_and_hear(*a):
        real_click(*a)
        agent.steer("actually make it red")

    executor.click = click_and_hear
    assert agent.run("make the title bigger") == "Made it red."
    heard = [m for m in client.requests[1]["messages"] if "actually make it red" in _texts(m)]
    assert len(heard) == 1 and heard[0]["role"] == "user"


def test_user_taking_over_pauses_the_batch_then_it_looks_again_and_goes_on(executor):
    now = [0.0]
    client = FakeClient(
        [
            reply(calls=[tool_call("a", "click", '{"x": 1, "y": 1}'), tool_call("b", "type_text", '{"text": "hi"}')]),
            reply("Done."),
        ]
    )
    shots = []

    def capture():
        shots.append(make_shot())
        return shots[-1]

    box = ToolBox(executor, capture=capture, sleep=lambda s: now.__setitem__(0, now[0] + s))
    agent = Agent(client, "test-model", box, clock=lambda: now[0])
    real_click = executor.click

    def click_then_user_grabs_mouse(*a):
        real_click(*a)
        agent.hold(1.5)

    executor.click = click_then_user_grabs_mouse
    assert agent.run("say hi") == "Done."
    assert [c[0] for c in executor.calls] == ["click"]  # the typing waited for the user
    assert now[0] >= 1.5  # and the agent waited until they were quiet
    second = client.requests[1]["messages"]
    skipped = [m for m in second if m.get("tool_call_id") == "b"]
    assert "took over" in skipped[0]["content"]
    assert "used the computer" in _texts(second[-1])
    assert any(p["type"] == "image_url" for p in second[-1]["content"])  # a fresh look after the pause


def test_stop_ends_a_pause(executor):
    client = FakeClient([reply(calls=[tool_call("a", "click", '{"x": 1, "y": 1}')])])
    box = ToolBox(executor, capture=make_shot, sleep=lambda s: agent.stop())
    agent = Agent(client, "test-model", box, clock=lambda: 0.0)
    executor.click = lambda *a: agent.hold(5)
    assert agent.run("click") == "Stopped."


def test_custom_instructions_join_the_system_prompt(executor):
    client = FakeClient([reply("Namaste.")])
    time = FakeTime()
    box = ToolBox(executor, capture=make_shot, sleep=time.sleep, clock=time.clock)
    agent = Agent(client, "test-model", box, instructions="Answer in Hindi.")
    agent.run("hi")
    assert "Answer in Hindi." in client.requests[0]["messages"][0]["content"]


def test_the_model_is_told_the_scale_it_should_use(executor):
    for relative, scale in ((False, "are pixels in"), (True, "from 0 to 1000")):
        client = FakeClient([reply("Hi.")])
        agent, _ = make_agent(client, executor)
        agent.toolbox.relative = relative
        agent.reset()
        agent.run("hello")
        assert scale in client.requests[0]["messages"][0]["content"]


def _chunk(content=None, index=None, id=None, name=None, arguments=None):
    calls = None
    if name is not None or arguments is not None:
        calls = [SimpleNamespace(index=index, id=id, function=SimpleNamespace(name=name, arguments=arguments))]
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content, tool_calls=calls))])


class StreamingClient:
    """Streams scripted replies chunk by chunk, noting what the executor had done before each chunk."""

    def __init__(self, executor, *replies):
        self.executor = executor
        self.replies = list(replies)
        self.done_before = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, stream=False, **_):
        assert stream
        chunks = self.replies.pop(0)

        def play():
            for chunk in chunks:
                self.done_before.append(len(self.executor.calls))
                yield chunk
        return play()


def test_each_streamed_call_runs_before_the_reply_has_finished(executor):
    first = [_chunk(index=0, id="a", name="click", arguments='{"x": 1,'), _chunk(index=0, arguments=' "y": 2}'),
             _chunk(index=1, id="b", name="type_text", arguments='{"text": "hi"}'), _chunk(content="")]
    client = StreamingClient(executor, first, [_chunk(content="Typed it.")])
    agent, _ = make_agent(client, executor)
    assert agent.run("type hi") == "Typed it."
    assert executor.calls == [("click", 2, 4, "left", 1), ("type", "hi")]
    assert client.done_before[3] == 1  # the click was done while the model was still writing
    calls = [m for m in agent.messages if m.get("tool_calls")][0]["tool_calls"]
    assert [(c["id"], c["function"]["arguments"]) for c in calls] == [("a", '{"x": 1, "y": 2}'), ("b", '{"text": "hi"}')]


def test_streamed_calls_without_an_index_are_kept_apart(executor):
    first = [_chunk(id="a", name="press_keys", arguments='{"keys": ["ctrl", "t"]}'),
             _chunk(id="b", name="type_text", arguments='{"text": "news"}')]
    agent, _ = make_agent(StreamingClient(executor, first, [_chunk(content="Done.")]), executor)
    agent.run("new tab, type news")
    assert executor.calls == [("press", ("ctrl", "t")), ("type", "news")]


def test_stopping_mid_stream_leaves_every_call_answered(executor):
    first = [_chunk(index=0, id="a", name="click", arguments='{"x": 1, "y": 1}'),
             _chunk(index=1, id="b", name="click", arguments='{"x": 2, "y": 2}'), _chunk(index=2, id="c", name="click",
                                                                                     arguments='{"x": 3, "y": 3}')]
    client = StreamingClient(executor, first)
    agent, _ = make_agent(client, executor)
    real_click = executor.click
    executor.click = lambda *a, **k: (real_click(*a, **k), agent.stop())
    assert agent.run("click three times") == "Stopped."
    assert len(executor.calls) == 1
    asked = {c["id"] for m in agent.messages for c in m.get("tool_calls") or []}
    answered = {m["tool_call_id"] for m in agent.messages if m.get("role") == "tool"}
    assert asked and asked == answered


def test_the_list_of_controls_goes_with_each_screenshot_and_leaves_with_it(executor):
    from skyhop.elements import Element

    class Reader:
        def read(self, screen):
            return [Element("button", "Send", True, (10, 10, 30, 30))]

    client = FakeClient([reply(calls=[tool_call(str(i), "scroll", '{"amount": -5}')]) for i in range(3)] + [reply("Done")])
    agent, _ = make_agent(client, executor)
    agent.toolbox.reader = Reader()
    agent.run("read it all")
    last = client.requests[-1]["messages"]
    lists = [p["text"] for m in last if isinstance(m.get("content"), list) for p in m["content"]
             if p.get("text", "").startswith("Controls on screen")]
    assert len(lists) == 2 and '#1 button "Send" @10,10' in lists[-1]  # only with the screenshots still kept


def test_pressing_a_send_button_waits_for_review_even_unflagged(executor):
    from skyhop.elements import Element

    class Reader:
        def read(self, screen):
            return [Element("button", "Send", True, (10, 10, 30, 30)), Element("tab", "Inbox", True, (40, 10, 60, 30))]

        def check(self, el):
            pass

        def press(self, el):
            executor.calls.append(("press", el.name))
            return "invoke"

    client = FakeClient([reply(calls=[tool_call("a", "press", '{"element": 2}'), tool_call("b", "press", '{"element": 1}')]),
                         reply("ok")])
    asked = []
    agent, _ = make_agent(client, executor, confirm=lambda d: asked.append(d) or False)
    agent.toolbox.reader = Reader()
    agent.run("open the inbox and send it")
    assert asked == ['Press button "Send"']  # the tab needed no review
    assert executor.calls == [("press", "Inbox")]


def test_clicking_a_listed_send_button_waits_for_review_too(executor):
    from skyhop.elements import Element

    send = Element("button", "Send", True, (10, 10, 30, 30))
    asked = []
    client = FakeClient([reply(calls=[tool_call("a", "click", '{"x": 10, "y": 10}')]), reply("ok")])
    agent, _ = make_agent(client, executor, confirm=lambda d: asked.append(d) or False)
    agent.toolbox.reader = SimpleNamespace(read=lambda screen: [send])
    agent.run("send it")
    assert len(asked) == 1 and executor.calls == []


def test_enter_is_not_pressed_after_a_typing_that_failed(executor):
    from skyhop.elements import Element

    def refuse(el):
        raise RuntimeError("the field did not take the keyboard; click it first")

    calls = [tool_call("a", "type_text", '{"element": 1, "text": "hi"}'), tool_call("b", "press_keys", '{"keys": ["enter"]}')]
    client = FakeClient([reply(calls=calls), reply("ok")])
    agent, shots = make_agent(client, executor)
    agent.toolbox.reader = SimpleNamespace(read=lambda screen: [Element("field", "Body", True, (0, 0, 90, 20))],
                                           check=lambda el: None, focus=refuse)
    agent.run("write hi")
    assert executor.calls == []
    answers = [m["content"] for m in client.requests[1]["messages"] if m.get("role") == "tool"]
    assert answers[1].startswith("Not run") and _images(client.requests[1]) == 2  # and it looks again


def test_an_allowed_click_on_a_menu_item_presses_the_item(executor):
    from skyhop.elements import Element

    item, pressed = Element("menuitem", "Move to Trash", True, (10, 10, 30, 30)), []
    client = FakeClient([reply(calls=[tool_call("a", "click", '{"x": 10, "y": 10}')]), reply("ok")])
    agent, _ = make_agent(client, executor, confirm=lambda d: True)
    agent.toolbox.reader = SimpleNamespace(read=lambda screen: [item], check=lambda el: None,
                                           press=lambda el: pressed.append(el.name) or "press")
    agent.run("delete it")
    assert pressed == ["Move to Trash"] and executor.calls == []  # allowing it closed the menu: no click there


# -- the list first ---------------------------------------------------------------


class PageReader:
    """Shows `pages` one after the other, a new one each time something is pressed."""

    def __init__(self, *pages):
        self.pages, self.pressed, self.reads = list(pages), [], 0

    def page(self, screen):
        self.reads += 1
        return self.pages[0]

    def read(self, screen):
        return self.page(screen).elements

    def check(self, el):
        if not any(el is one for one in self.pages[0].elements):
            raise Stale()

    def press(self, el):
        self.pressed.append(el.name)
        if len(self.pages) > 1:
            self.pages.pop(0)
        return "press"

    def focus(self, el):
        pass


def web_page(*names, texts=("one", "two", "three", "four"), covered=0.9):
    controls = [Element("button", name, True, (n * 10, 0, n * 10 + 8, 8)) for n, name in enumerate(names)]
    return Page([*controls, *texts], covered=covered, inside=len(controls) + len(texts))


def list_agent(client, executor, reader, **kw):
    agent, shots = make_agent(client, executor, **kw)
    agent.toolbox.reader = reader
    agent.reset()
    return agent


def press(n=1, **args):
    return tool_call(f"p{n}", "press", json.dumps(args or {"element": 1}))


def test_the_list_goes_without_a_picture_when_it_says_enough(executor):
    client = FakeClient([reply(calls=[press()]), reply("Done")])
    agent = list_agent(client, executor, PageReader(web_page("Videos"), web_page("Popular")))
    agent.run("open the videos tab")
    assert [_images(r) for r in client.requests] == [0, 0]
    last = client.requests[1]["messages"][-1]["content"]
    assert '#1 button "Popular"' in last[-1]["text"] and "- one" in last[-1]["text"]
    assert sum("Controls on screen" in json.dumps(m) for m in client.requests[1]["messages"][1:]) == 1  # the old list is gone


def test_a_picture_goes_along_when_the_list_is_not_enough(executor):
    thin = web_page("Close", covered=0.1)
    for pages, calls, task in (
        ((thin, thin), [press()], "press it"),  # most of the window is not described
        ((web_page("A"), web_page("A")), [press()], "press it"),  # the list did not change
        ((web_page("A"), web_page("B")), [press(element=9)], "press it"),  # it failed
        ((web_page("A"), web_page("B")), [press(), tool_call("s", "screenshot", "{}")], "press it"),  # it asked
        ((web_page("A"), web_page("B")), [press(), tool_call("c", "click", '{"x": 1, "y": 1}')], "press it"),  # by eye
    ):
        client = FakeClient([reply(calls=calls), reply("Done")])
        list_agent(client, executor, PageReader(*pages)).run(task)
        assert any(p["type"] == "image_url" for p in client.requests[1]["messages"][-1]["content"])
    client = FakeClient([reply("Blue.")])
    list_agent(client, executor, PageReader(web_page("A"))).run("what colour is this?")
    assert _images(client.requests[0]) == 1


def test_pictures_at_every_step_when_the_user_wants_them(executor):
    client = FakeClient([reply(calls=[press()]), reply("Done")])
    agent = list_agent(client, executor, PageReader(web_page("A"), web_page("B")), always_pictures=True)
    agent.run("press it")
    assert [_images(r) for r in client.requests] == [1, 2]
    assert "The list comes first" not in agent.messages[0]["content"]


def test_a_control_of_the_next_page_is_pressed_by_its_name_in_the_same_turn(executor):
    client = FakeClient([reply(calls=[press(1), press(2, name="Popular")]), reply("Done")])
    reader = PageReader(web_page("Videos"), web_page("Latest", "Popular"))
    list_agent(client, executor, reader).run("the popular videos")
    assert reader.pressed == ["Videos", "Popular"] and len(client.requests) == 2


def test_a_name_that_two_controls_have_is_not_pressed(executor):
    client = FakeClient([reply(calls=[press(1, name="Open")]), reply("Which one?")])
    reader = PageReader(web_page("Open", "Open"))
    list_agent(client, executor, reader).run("open it")
    assert reader.pressed == []


def test_a_risky_control_pressed_by_name_waits_for_review(executor):
    asked = []
    client = FakeClient([reply(calls=[press(1), press(2, name="Send")]), reply("ok")])
    reader = PageReader(web_page("Write"), web_page("Send"))
    list_agent(client, executor, reader, confirm=lambda d: asked.append(d) or False).run("write it")
    assert reader.pressed == ["Write"] and "Send" in asked[0]


def test_waiting_ends_when_the_new_page_holds_still(executor):
    client = FakeClient([reply(calls=[press(), tool_call("w", "wait", '{"seconds": 8}')]), reply("Done")])
    agent = list_agent(client, executor, PageReader(web_page("A"), web_page("B")))
    start = agent.toolbox.clock()
    agent.run("go")
    assert agent.toolbox.clock() - start < 3


def test_what_is_in_a_field_reaches_the_model_and_not_the_steps(executor):
    page = web_page("A")
    page.items.append(Element("field", "To", True, (0, 50, 90, 60), state='[contains "sam@example.com"]'))
    client = FakeClient([reply(calls=[tool_call("t", "type_text", '{"text": "x", "element": 2}')]), reply("Done")])
    steps = []
    list_agent(client, executor, PageReader(page), on_step=lambda step, q: steps.append(dict(step))).run("write to Sam")
    assert "sam@example.com" in json.dumps(client.requests[0]["messages"]) and "sam@example.com" not in json.dumps(steps)


def test_a_command_line_ai_is_not_shown_an_old_picture():
    from skyhop.bridges import newest_image

    picture = {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,aGk="}}]}
    listed = {"role": "user", "content": [{"type": "text", "text": "Controls on screen (number, kind, name, centre):\n#1"}]}
    assert newest_image([picture]) == b"hi" and newest_image([picture, listed]) is None


class LatePages(PageReader):
    """The page changes `after` seconds of the test's own clock have gone by since a press."""

    def __init__(self, clock, *pages, after=1.0):
        super().__init__(*pages)
        self.clock, self.after, self.due = clock, after, None

    def page(self, screen):
        if self.due is not None and self.clock() >= self.due:
            self.due = None
            self.pages.pop(0)
        return self.pages[0]

    def press(self, el):
        self.pressed.append((el.name, self.pages[0].title))
        if len(self.pages) > 1:
            self.due = self.clock() + self.after
        return "press"


def late_agent(client, executor, *pages, after=1.0, **kw):
    agent = list_agent(client, executor, None, **kw)
    agent.toolbox.reader = LatePages(agent.toolbox.clock, *pages, after=after)
    agent.reset()
    return agent, agent.toolbox.reader


def titled(title, page):
    page.title = title
    return page


def test_a_name_both_pages_have_is_pressed_on_the_new_one(executor):
    client = FakeClient([reply(calls=[press(1), press(2, name="Subscribe")]), reply("Done")])
    agent, reader = late_agent(client, executor, titled("results", web_page("Tech", "Subscribe")),
                               titled("channel", web_page("Home", "Videos", "Subscribe")))
    agent.run("subscribe")
    assert reader.pressed == [("Tech", "results"), ("Subscribe", "channel")]


def test_nothing_is_pressed_by_name_when_the_page_did_not_change(executor):
    client = FakeClient([reply(calls=[press(1), press(2, name="Subscribe")]), reply("Hm")])
    agent, reader = late_agent(client, executor, titled("results", web_page("Tech", "Subscribe")))
    agent.run("subscribe")
    assert [name for name, _ in reader.pressed] == ["Tech"]


def test_stop_and_taking_over_end_the_search_for_a_name(executor):
    for act in ("stop", "hold"):
        client = FakeClient([reply(calls=[press(1), press(2, name="Popular")]), reply("ok")])
        agent, reader = late_agent(client, executor, web_page("Videos"), web_page("Popular"), after=2.0)
        sleep = agent.toolbox.sleep

        def nap(seconds, agent=agent, act=act, sleep=sleep):
            sleep(seconds)
            if len(agent.toolbox.reader.pressed) == 1 and not agent._held():
                agent.stop() if act == "stop" else agent.hold(0.3)

        agent.toolbox.sleep = nap
        agent.run("popular videos")
        assert [name for name, _ in reader.pressed] == ["Videos"], act


def test_waiting_counts_from_the_last_action_of_the_turn(executor):
    """Typing opens suggestions; that is not the page Enter brings."""
    client = FakeClient([reply(calls=[press(1), tool_call("w", "wait", '{"seconds": 8}')]), reply("Done")])
    agent, reader = late_agent(client, executor, web_page("A"), web_page("B"), after=3.0)
    start = agent.toolbox.clock()
    agent.run("go")
    assert 3 < agent.toolbox.clock() - start < 6 and '"B"' in client.requests[1]["messages"][-1]["content"][-1]["text"]


def test_text_is_never_typed_at_a_button(executor):
    for args in ({"element": 1, "text": "hi there"}, {"name": "Delete", "text": "hi there"}):
        client = FakeClient([reply(calls=[tool_call("t", "type_text", json.dumps(args))]), reply("ok")])
        list_agent(client, executor, PageReader(web_page("Delete"))).run("comment")
        assert not any(c[0] == "type" for c in executor.calls)


def test_yes_to_a_dialog_nobody_has_read_waits_for_a_look(executor):
    client = FakeClient([reply(calls=[press(1), press(2, name="OK")]), reply("ok")])
    reader = PageReader(web_page("Save"), web_page("OK", "Cancel", texts=("Delete 214 messages for good?", "a", "b")))
    list_agent(client, executor, reader).run("save it")
    assert reader.pressed == ["Save"]


def test_a_number_and_a_name_that_disagree_go_by_the_name(executor):
    for args in ({"element": 1, "name": "Next"}, {"element": None, "name": "Next"}):
        client = FakeClient([reply(calls=[press(**args)]), reply("ok")])
        reader = PageReader(web_page("Cancel", "Next"), web_page("Z"))
        list_agent(client, executor, reader).run("go on")
        assert reader.pressed == ["Next"]


def test_a_list_cut_short_takes_a_picture_and_a_clock_does_not_count_as_a_change(executor):
    cut = web_page("B")
    cut.cut = True
    client = FakeClient([reply(calls=[press()]), reply("Done")])
    list_agent(client, executor, PageReader(web_page("A"), cut)).run("press it")
    assert _images(client.requests[1]) == 1
    client = FakeClient([reply(calls=[press()]), reply("Done")])
    list_agent(client, executor, PageReader(web_page("A", texts=("12:01", "b", "c", "d")), web_page("A", texts=("12:02", "b", "c", "d")))).run("press it")
    assert _images(client.requests[1]) == 1


def test_an_old_picture_leaves_when_a_newer_list_comes_alone(executor):
    client = FakeClient([reply(calls=[press()]), reply("Done")])
    list_agent(client, executor, PageReader(web_page("A", covered=0.1), web_page("B"))).run("press it")
    assert [_images(r) for r in client.requests] == [1, 0]


def test_a_small_change_of_the_old_page_is_not_the_new_one(executor):
    """"Loading" shows, or suggestions close, long before the page comes."""
    old = titled("results", web_page("Tech", "Subscribe"))
    for calls in ([press(1), press(2, name="Subscribe")], [press(1), tool_call("w", "wait", '{"seconds": 8}')]):
        client = FakeClient([reply(calls=calls), reply("Done")])
        agent, reader = late_agent(client, executor, old, titled("channel", web_page("Home", "Videos", "Subscribe", texts=("a", "b", "new"))), after=2.0)
        plain = reader.page

        def page(screen, reader=reader, plain=plain):
            found = plain(screen)
            if found is old and reader.pressed:
                return Page(found.items[:-1], title="results", covered=0.9, inside=9)
            return found

        reader.page = page
        agent.run("subscribe")
        assert ("Subscribe", "results") not in reader.pressed and '"Videos"' in client.requests[1]["messages"][-1]["content"][-1]["text"]


def test_stop_during_the_look_before_an_action_ends_it(executor):
    client = FakeClient([reply(calls=[press(1), press(2, element=2)]), reply("ok")])
    reader = PageReader(web_page("One", "Two"))
    agent = list_agent(client, executor, reader)
    plain = reader.page
    reader.page = lambda screen: (agent.stop() if reader.pressed else None) or plain(screen)
    agent.run("press both")
    assert reader.pressed == ["One"]
