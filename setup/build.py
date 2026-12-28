"""Build Skyhop's runtime for the computer it is running on.

Everything is here once, for all systems: downloads (resumed, checked against SHA-256), unpacking,
packages, and storing the result in a form that an exFAT drive can hold. setup.py runs it and shows
how far it is; nothing in this file prints. Changing this file makes every computer build again.

  Windows  plain folders in runtime/windows-x64, run in place
  macOS    one read-only disk image, runtime/macos-*/skyhop.dmg
  Linux    one archive, runtime/linux-x64/skyhop.tar, unpacked to the user's cache folder

Only the standard library is used: nothing is installed yet when this starts.
"""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

CHUNK = 1 << 18
TRIES = 5
GB = 1 << 30
SENTINEL = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"  # marks Electron's fuse block, see electron/fuses
# RunAsNode, CookieEncryption, NodeOptions, NodeCliInspect: off, so nothing can borrow Skyhop's
# permissions by starting its program with other code.
FUSES_OFF = (0, 1, 2, 3)


class SetupError(Exception):
    """Something the user can act on; shown without a traceback."""


# report(step, share, label): how far one step is, from 0 to 1. Steps are named in progress.py.
Report = Callable[[str, float, str], None]


def quiet(step: str, share: float, label: str) -> None:
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def download(part: dict, folder: Path, opener=urllib.request.urlopen, sleep=time.sleep,
             on_share: Callable[[float], None] = lambda share: None) -> Path:
    """Fetch one file, carrying on where an earlier try stopped. A file with the wrong hash is never kept."""
    folder.mkdir(parents=True, exist_ok=True)
    name = part["url"].rsplit("/", 1)[1].replace("%2B", "+")
    target, partial = folder / name, folder / (name + ".part")
    if target.exists() and sha256(target) == part["sha256"]:
        return target
    problem = ""
    for attempt in range(TRIES):
        if attempt:
            sleep(2 ** attempt)
        have = partial.stat().st_size if partial.exists() else 0
        if have > part["size"]:
            partial.unlink()
            have = 0
        if have < part["size"]:
            request = urllib.request.Request(part["url"], headers={"User-Agent": "portable-setup"})
            if have:
                request.add_header("Range", f"bytes={have}-")
            try:
                with opener(request, timeout=60) as reply:
                    resumed = have and getattr(reply, "status", 200) == 206
                    done = have if resumed else 0
                    with partial.open("ab" if resumed else "wb") as out:
                        while block := reply.read(CHUNK):
                            out.write(block)
                            done += len(block)
                            on_share(min(done / part["size"], 1.0))
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                problem = str(e)
                continue
            if partial.stat().st_size < part["size"]:
                problem = "the connection closed early"
                continue
        if sha256(partial) != part["sha256"]:
            partial.unlink()
            problem = "the file did not match its checksum"
            continue
        os.replace(partial, target)
        return target
    raise SetupError(f"Could not download {part['label']}: {problem}. "
                     "Check the internet connection and try again. It carries on where it stopped.")


def _inside(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise SetupError(f"Unsafe path in an archive: {name}")
    return path


def unpack(archive: Path, target: Path, strip: int = 0) -> None:
    """Unpack a .tar.gz or .zip, dropping `strip` leading folders. Keeps symlinks and permissions."""
    target.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        if sys.platform == "darwin":  # keeps the framework links inside an app
            subprocess.run(["/usr/bin/ditto", "-xk", str(archive), str(target)], check=True)
            return
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                parts = info.filename.split("/")[strip:]
                if not parts or not "/".join(parts):
                    continue
                path = _inside(target, "/".join(parts))
                if info.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, path.open("wb") as out:
                    shutil.copyfileobj(src, out, CHUNK)
                mode = info.external_attr >> 16 & 0o777
                if mode and os.name != "nt":
                    path.chmod(mode)
        return
    with tarfile.open(archive) as t:
        members = []
        for m in t.getmembers():
            parts = m.name.split("/")[strip:]
            if not parts:
                continue
            m.name = "/".join(parts)
            if m.islnk():
                m.linkname = "/".join(m.linkname.split("/")[strip:])
            members.append(m)
        t.extractall(target, members=members, filter="tar")


def set_fuses(binary: Path) -> None:
    """Turn off the Electron switches that let other programs run code as Skyhop."""
    data = bytearray(binary.read_bytes())
    at, found = data.find(SENTINEL), 0
    while at != -1:
        block = at + len(SENTINEL)
        if data[block] != 1:
            raise SetupError("This Electron build has an unknown fuse format")
        count = data[block + 1]
        for index in FUSES_OFF:
            if index < count and data[block + 2 + index] in b"01":
                data[block + 2 + index] = ord("0")
        found += 1
        at = data.find(SENTINEL, block)
    if not found:
        raise SetupError("This Electron build has no fuse block")
    binary.write_bytes(data)


def runtime_python(stage: Path) -> Path:
    return stage / "python" / ("python.exe" if os.name == "nt" else "bin/python3")


def install_packages(stage: Path, setup: Path, system: str) -> None:
    """The engine and what it needs, from hash-locked lists, into the runtime's own Python."""
    python = runtime_python(stage)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PIP_", "PYTHON"))}
    pip = [str(python), "-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "install", "--no-deps",
           "--only-binary", ":all:", "--no-cache-dir", "--no-warn-script-location", "-q"]
    done = subprocess.run([*pip, "--require-hashes", "--find-links", str(setup / "wheels"),
                           "-r", str(setup / "locks" / f"{system}.txt")],
                          env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        raise SetupError("Could not install Skyhop's packages:\n" + done.stderr[-1500:])


def copy_app(app: Path, stage: Path, resources: Path) -> None:
    """Skyhop's own code: the interface inside Electron, the engine inside Python."""
    for target in (resources / "app", engine_folder(stage)):
        if target.exists():
            shutil.rmtree(target)
    shutil.copytree(app / "desktop", resources / "app", ignore=shutil.ignore_patterns("._*", ".DS_Store"))
    shutil.copytree(app / "engine" / "skyhop", engine_folder(stage), ignore=shutil.ignore_patterns("__pycache__", "._*"))
    (resources / "default_app.asar").unlink(missing_ok=True)


def engine_folder(stage: Path) -> Path:
    if os.name == "nt":
        return stage / "python" / "Lib" / "site-packages" / "skyhop"
    return stage / "python" / "lib" / "python3.12" / "site-packages" / "skyhop"


def brand_mac(stage: Path, app: Path, version: str) -> Path:
    """Electron.app becomes Skyhop.app, so macOS asks for permissions in Skyhop's name, and is signed
    on this Mac. The signature stays the same as long as the image does, and so do the permissions."""
    bundle = stage / "Skyhop.app"
    os.rename(stage / "Electron.app", bundle)
    os.rename(bundle / "Contents/MacOS/Electron", bundle / "Contents/MacOS/Skyhop")
    info = bundle / "Contents/Info.plist"
    plist = plistlib.loads(info.read_bytes())
    plist.update({
        "CFBundleName": "Skyhop", "CFBundleDisplayName": "Skyhop", "CFBundleExecutable": "Skyhop",
        "CFBundleIdentifier": "local.skyhop.app", "CFBundleShortVersionString": version, "CFBundleVersion": version,
        "CFBundleIconFile": "skyhop.icns", "LSUIElement": True,  # runs on with no window open; the app adds its Dock icon itself
        "NSMicrophoneUsageDescription": "Skyhop listens for spoken tasks while voice is turned on.",
        "NSAppleEventsUsageDescription": "Skyhop opens and controls apps for the tasks you give it.",
    })
    plist.pop("ElectronAsarIntegrity", None)
    plist.pop("CFBundleIconName", None)
    info.write_bytes(plistlib.dumps(plist))
    shutil.copy(app / "desktop" / "assets" / "skyhop.icns", bundle / "Contents/Resources/skyhop.icns")
    return bundle


def sign_mac(bundle: Path) -> None:
    subprocess.run(["/usr/bin/codesign", "--force", "--deep", "--sign", "-", str(bundle)], check=True, capture_output=True)
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)], check=True, capture_output=True)


def compile_python(stage: Path) -> None:
    """Write .pyc files now: the runtime is read-only later, and starting without them is slow."""
    subprocess.run([str(runtime_python(stage)), "-I", "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash",
                    str(engine_folder(stage).parent)], capture_output=True)


def need_space(folder: Path, bytes_needed: int, what: str) -> None:
    free = shutil.disk_usage(folder).free
    if free < bytes_needed:
        raise SetupError(f"Not enough free space {what}: {bytes_needed / GB:.1f} GB needed, {free / GB:.1f} GB free.")


def clean(stage: Path) -> None:
    """Clear what an earlier try left behind. Python stays: it is running this."""
    for entry in stage.iterdir():
        if entry.name == "python":
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def build(root: Path, system: str, stage: Path, cache: Path, report: Report = quiet) -> None:
    setup, app = root / "setup", root / "app"
    manifest = json.loads((setup / "manifest.json").read_text(encoding="utf-8"))
    parts = manifest["systems"][system]
    home = root / "runtime" / system
    home.mkdir(parents=True, exist_ok=True)
    need_space(home, int(1.2 * GB), "on the Skyhop drive")
    need_space(stage, int(2.5 * GB) if system != "windows-x64" else int(1.2 * GB), "for setup")

    clean(stage)
    for key in ("electron", "node", "git"):
        step, doing = f"download:{key}", f"Downloading {parts[key]['label']}"
        report(step, 0, doing)
        archive = download(parts[key], cache, on_share=lambda share, step=step, doing=doing: report(step, share, doing))
        report(f"unpack:{key}", 0, f"Unpacking {parts[key]['label']}")
        where = stage if key == "electron" and system.startswith("macos") else stage / key
        unpack(archive, where, parts[key].get("strip", 0))
        if not os.environ.get("SKYHOP_KEEP_DOWNLOADS"):
            archive.unlink()

    report("packages", 0, "Adding Skyhop's packages")
    install_packages(stage, setup, system)
    report("prepare", 0, "Preparing Skyhop")
    if system.startswith("macos"):
        bundle = brand_mac(stage, app, manifest["version"])
        copy_app(app, stage, bundle / "Contents/Resources")
        set_fuses(bundle / "Contents/Frameworks/Electron Framework.framework/Versions/A/Electron Framework")
        compile_python(stage)
        sign_mac(bundle)
        for extra in ("LICENSE", "LICENSES.chromium.html", "version"):
            if (stage / extra).exists():
                os.rename(stage / extra, stage / f"electron-{extra}")
        report("save", 0, "Saving to the drive")
        image, fresh = home / "skyhop.dmg", home / "skyhop-new.dmg"
        fresh.unlink(missing_ok=True)
        done = subprocess.run(["/usr/bin/hdiutil", "create", "-quiet", "-fs", "APFS", "-format", "ULFO", "-volname",
                               f"Skyhop {manifest['version']}", "-srcfolder", str(stage), str(fresh)],
                              capture_output=True, text=True)
        if done.returncode:
            raise SetupError(f"Could not write the disk image: {done.stderr.strip()}")
        os.replace(fresh, image)
    else:
        electron = stage / "electron"
        binary = electron / ("electron.exe" if os.name == "nt" else "electron")
        set_fuses(binary)
        os.rename(binary, binary.with_name("Skyhop.exe" if os.name == "nt" else "skyhop"))
        copy_app(app, stage, electron / "resources")
        compile_python(stage)
        if system == "linux-x64":
            report("save", 0, "Saving to the drive")
            image, fresh = home / "skyhop.tar", home / "skyhop-new.tar"
            with tarfile.open(fresh, "w") as t:
                for entry in sorted(stage.iterdir()):
                    t.add(entry, arcname=entry.name)
            os.replace(fresh, image)


def fetch_portaudio(root: Path, system: str, folder: Path, cache: Path) -> None:
    """The library sounddevice opens the microphone with. Its packages for Windows and macOS bring it along; on Linux it
    expects the computer to have it, and most don't. Goes to <folder>/portaudio, and is used only where there is no other."""
    part = json.loads((root / "setup" / "manifest.json").read_text(encoding="utf-8"))["systems"][system].get("portaudio")
    if part is None:
        return
    archive = download(part, cache)
    fresh, final = folder / "portaudio-new", folder / "portaudio"
    shutil.rmtree(fresh, ignore_errors=True)
    unpack(archive, fresh / "all")
    library = next((p for p in sorted((fresh / "all" / "lib").glob("libportaudio.so.*")) if p.is_file() and not p.is_symlink()), None)
    if library is None:
        raise SetupError(f"The {part['label']} download has an unexpected layout")
    os.replace(library, fresh / "libportaudio.so.2")
    os.replace(fresh / "all" / "info" / "licenses" / "LICENSE.txt", fresh / "LICENSE.txt")
    shutil.rmtree(fresh / "all")
    shutil.rmtree(final, ignore_errors=True)
    os.replace(fresh, final)


def fetch_voice(root: Path, system: str, target: Path, cache: Path) -> None:
    """The packages for voice, next to the runtime rather than in it: that is read-only by now."""
    need_space(root, int(1.5 * GB), "on the Skyhop drive")
    fresh = target.with_name(target.name + "-new")
    shutil.rmtree(fresh, ignore_errors=True)
    done = subprocess.run([sys.executable, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
                           "--no-deps", "--only-binary", ":all:", "--no-cache-dir", "-q", "--require-hashes",
                           "--target", str(fresh), "-r", str(root / "setup" / "locks" / f"voice-{system}.txt")],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        raise SetupError("Could not download the voice packages:\n" + done.stderr[-1500:])
    fetch_portaudio(root, system, fresh, cache)
    shutil.rmtree(target, ignore_errors=True)
    os.replace(fresh, target)


def fetch_tool(root: Path, system: str, tool: str, target: Path, cache: Path) -> None:
    if tool == "voice":
        target.parent.mkdir(parents=True, exist_ok=True)
        fetch_voice(root, system, target, cache)
        return
    if tool == "portaudio":  # for voice packages from before Skyhop brought it along
        target.mkdir(parents=True, exist_ok=True)
        fetch_portaudio(root, system, target, cache)
        return
    manifest = json.loads((root / "setup" / "manifest.json").read_text(encoding="utf-8"))
    part = manifest["systems"][system][tool]
    target.mkdir(parents=True, exist_ok=True)
    need_space(target, int(1.2 * GB), "for this download")
    archive = download(part, cache)
    fresh = target / f"{tool}-new"
    shutil.rmtree(fresh, ignore_errors=True)
    unpack(archive, fresh)
    program = next((p for p in sorted(fresh.rglob("*")) if p.is_file() and p.name.startswith(f"{tool}-")), None)
    if program is None:
        raise SetupError(f"The {part['label']} download has an unexpected layout")
    final = target / (f"{tool}.exe" if os.name == "nt" else tool)
    os.replace(program, final)
    if os.name != "nt":
        final.chmod(0o755)
    shutil.rmtree(fresh, ignore_errors=True)
    if not os.environ.get("SKYHOP_KEEP_DOWNLOADS"):
        archive.unlink()
