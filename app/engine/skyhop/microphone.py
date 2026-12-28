"""Which kind of microphone is in use: a Bluetooth headset, the computer's own, USB, or a phone.

The sound library knows only names, so the kind comes from the system. When it can't tell, the kind is "" and only the
name is shown.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import sys

log = logging.getLogger(__name__)
BLUETOOTH, BUILT_IN, USB, PHONE = "bluetooth", "builtin", "usb", "phone"
SOUNDS_BLUETOOTH = re.compile(r"bluetooth|bluez|hands-?free|airpods|\bbuds\b", re.I)
FOLLOWS = ("default", "pulse", "pipewire")  # Linux: names for whatever the desktop's sound server uses now


def describe(name: str) -> dict[str, str]:
    """{"name", "kind"} of the open microphone `name`, as the sound library calls it."""
    found = None
    try:
        if sys.platform == "darwin":
            found = name, _mac(name)
        elif sys.platform == "win32":
            found = name, _windows(name)
        else:
            found = _linux(name)
    except Exception:
        log.info("could not tell the kind of microphone", exc_info=True)
    name, kind = found or (name, "")
    if not kind and SOUNDS_BLUETOOTH.search(name):
        kind = BLUETOOTH
    return {"name": name, "kind": kind}


def _mac(name: str) -> str:
    import ctypes

    audio = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    text = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    text.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    text.CFRelease.argtypes = [ctypes.c_void_p]

    def get(thing: int, what: bytes, into) -> int:
        address = (ctypes.c_uint32 * 3)(int.from_bytes(what, "big"), int.from_bytes(b"glob", "big"), 0)
        size = ctypes.c_uint32(ctypes.sizeof(into))
        failed = audio.AudioObjectGetPropertyData(ctypes.c_uint32(thing), address, 0, None, ctypes.byref(size), ctypes.byref(into))
        return 0 if failed else size.value

    devices = (ctypes.c_uint32 * 256)()
    for device in devices[:get(1, b"dev#", devices) // 4]:  # 1: the sound system itself
        label, buffer, transport = ctypes.c_void_p(), ctypes.create_string_buffer(512), ctypes.c_uint32()
        if not get(device, b"lnam", label) or not label.value:
            continue
        text.CFStringGetCString(label, buffer, len(buffer), 0x08000100)  # UTF-8
        text.CFRelease(label)
        if buffer.value.decode("utf-8", "replace").strip() == name and get(device, b"tran", transport):
            return {b"blue": BLUETOOTH, b"blea": BLUETOOTH, b"bltn": BUILT_IN, b"usb ": USB,
                    b"ccwd": PHONE, b"ccwl": PHONE}.get(transport.value.to_bytes(4, "big"), "")
    return ""


def _windows(name: str) -> str:
    import winreg

    root = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
    device, interface = "{a45c254e-df1c-4efd-8020-67d146a850e0},2", "{b3f8fa53-0004-438e-9003-51a46e139bfc},6"
    enumerator = "{a45c254e-df1c-4efd-8020-67d146a850e0},24"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as folder:
        ids = [winreg.EnumKey(folder, n) for n in range(winreg.QueryInfoKey(folder)[0])]
    for one in ids:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{root}\{one}\Properties") as key:
                label = f"{winreg.QueryValueEx(key, device)[0]} ({winreg.QueryValueEx(key, interface)[0]})"
                bus = str(winreg.QueryValueEx(key, enumerator)[0]).upper()
        except OSError:
            continue
        if same_name(name, label):
            return BLUETOOTH if bus.startswith("BTH") else USB if bus.startswith("USB") else ""  # own or plugged in: it can't tell
    return ""


def same_name(name: str, label: str) -> bool:
    """MME, the oldest Windows sound system, cuts names to 31 characters."""
    return name == label or len(name) >= 30 and label.startswith(name)


def _linux(name: str) -> tuple[str, str] | None:
    def ask(*what: str) -> str:
        return subprocess.run(["pactl", *what], capture_output=True, text=True, timeout=3, check=True).stdout

    if shutil.which("pactl") is None:  # nobody else can say which one the sound server uses
        return name, USB if "usb" in name.lower() else ""
    if name.split(":")[0].strip().lower() not in FOLLOWS:
        return name, USB if "usb" in name.lower() else ""
    return from_sources(json.loads(ask("--format=json", "list", "sources")), ask("get-default-source").strip())


def from_sources(sources: list[dict], default: str) -> tuple[str, str] | None:
    source = next((s for s in sources if s.get("name") == default), None)
    if source is None:
        return None
    about = source.get("properties") or {}
    bus = str(about.get("device.bus") or "")
    if bus == "bluetooth" or default.startswith("bluez"):
        kind = BLUETOOTH
    elif bus == "usb":
        kind = USB
    else:
        kind = BUILT_IN if bus == "pci" or about.get("device.form_factor") == "internal" else ""
    return str(source.get("description") or default), kind
