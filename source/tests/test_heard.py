import time

import pytest

from skyhop.heard import is_order, is_stop, may_be_reply, verdict


@pytest.mark.parametrize("said", [
    "Next video.", "Next.", "Next one", "Previous.", "Number 3.", "Video 4", "The last one.", "The one on the right.", "The third one.",
    "Rewind 10 seconds.", "Watch the second video.", "Share this video with Sam.", "Print this page.", "I'd like to open my email.",
    "Um, open the settings.", "Hey can you play some music?", "Great, now open the second link.", "Let's open YouTube.",
    "What's 2.5 times 4?", "What's the weather like tomorrow", "Do I have any meetings today?", "Hit the like button.",
    "Look at this page and tell me the price.", "Take a screenshot", "Look up trains to Mumbai", "Go to my inbox", "Go back"])
def test_orders(said):
    assert is_order(said)


@pytest.mark.parametrize("said", [
    "The first one is the camera.", "The next video is going to be even better.", "Let's go.", "I want to start by saying thank you.",
    "Click the link in the description below.", "Use code TECH10 at checkout for 10% off.", "Type 2 diabetes is a serious disease.",
    "Write that down.", "Cut!", "Delete.", "Enter.", "What is it?", "What's going on?", "Take a deep breath.", "Go home.",
    "Look how small it is.", "Tell her to call me back.", "Stop talking."])
def test_talk(said):
    assert not is_order(said)


@pytest.mark.parametrize("said,allowed,instead", [
    ("Yes.", True, ""), ("Yes please", True, ""), ("Yes, go ahead and send it please.", True, ""), ("Um, yes.", True, ""),
    ("Okay, stop.", False, ""), ("Yeah, no.", False, ""), ("Okay, don't send it.", False, ""), ("Yes, but not yet.", False, ""),
    ("No.", False, ""), ("No, write to Alex.", False, "write to Alex"), ("no write to Alex", False, "write to Alex"),
    ("Don’t delete the file.", False, "Don't delete the file."), ("No one knows why this happened.", False, ""),
    ("Okay, so today we are going to look at the new phone", None, ""), ("Okay, let's go.", None, ""), ("The blue one", None, "")])
def test_answers_to_a_review(said, allowed, instead):
    assert verdict(said) == (allowed, instead)

    assert is_stop("Stop.") and is_stop("cancel it please") and not is_stop("stop the video")
    assert may_be_reply("Tomorrow at five.") and not may_be_reply("Make sure to subscribe.")


def test_long_input_is_quick():
    start = time.monotonic()
    for said in ("so " * 20000, "next " * 20000, "what's " + "a.b" * 50000):
        is_order(said)
        verdict(said)
    assert time.monotonic() - start < 2
