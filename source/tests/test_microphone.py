import sys

import pytest

from skyhop import microphone
from skyhop.microphone import describe, from_sources, same_name


def test_the_name_tells_when_the_system_does_not(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(microphone, "_windows", lambda name: "")
    assert describe("Headset (Sony Hands-Free AG Audio)")["kind"] == "bluetooth"
    assert describe("Microphone Array (Realtek(R) Audio)") == {"name": "Microphone Array (Realtek(R) Audio)", "kind": ""}


def test_a_system_that_does_not_answer_leaves_the_name(monkeypatch):
    def fail(name):
        raise OSError("no registry")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(microphone, "_windows", fail)
    assert describe("Mic") == {"name": "Mic", "kind": ""}


def test_windows_names_cut_short_still_match():
    label = "Headset Microphone (Jabra Evolve2 65)"
    assert same_name(label, label) and same_name(label[:31], label)
    assert not same_name("Headset", label)


@pytest.mark.parametrize("name,properties,kind", [
    ("bluez_input.AA_BB", {}, "bluetooth"), ("x", {"device.bus": "bluetooth"}, "bluetooth"), ("alsa_input.usb-1", {"device.bus": "usb"}, "usb"),
    ("alsa_input.pci-1", {"device.bus": "pci"}, "builtin"), ("tunnel", {}, "")])
def test_linux_sources(name, properties, kind):
    sources = [{"name": "other"}, {"name": name, "description": "Mine", "properties": properties}]
    assert from_sources(sources, name) == ("Mine", kind)
    assert from_sources(sources, "gone") is None
