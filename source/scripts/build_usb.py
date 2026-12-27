"""Put the finished Skyhop together from the code in source/.

    python source/scripts/build_usb.py              make app/ again, after any change in source/ or setup/
    python source/scripts/build_usb.py FOLDER       also copy the whole of Skyhop there, such as to dist/Skyhop
    python source/scripts/build_usb.py --check      only say whether app/ is up to date

The top folder is Skyhop itself: the start files, app/ and setup/. app/ is kept in git, so that a download from
GitHub starts without building anything. Each computer downloads its own runtime once.
A copy that is already in use keeps its data/ and runtime/ folders: only Skyhop's own files are replaced.
"""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent
TOP = SOURCE.parent
LAUNCHERS = ("windows.bat", "linux.sh", "mac.sh")
SKIP = shutil.ignore_patterns("__pycache__", ".DS_Store", "._*", "*.in")


def text(source: Path, target: Path, windows: bool = False) -> None:
    """Copy a script with the line ends its system needs, whatever git did to them."""
    lines = source.read_text(encoding="utf-8").replace("\r\n", "\n")
    target.write_bytes(lines.replace("\n", "\r\n").encode() if windows else lines.encode())


# What ends up in the runtime. The rest of setup/ only decides how setup looks, so changing it must not
# make every computer download the runtime, or ask for its permissions, again.
BUILDS_RUNTIME = ("app", "setup/build.py", "setup/manifest.json", "setup/python.tsv", "setup/locks", "setup/wheels")


def junk(path: Path) -> bool:
    return "__pycache__" in path.parts or path.name == ".DS_Store" or path.name.startswith("._")


def stamp(out: Path) -> str:
    digest = hashlib.sha256()
    for name in BUILDS_RUNTIME:
        entry = out / name
        for path in [entry] if entry.is_file() else sorted(p for p in entry.rglob("*") if p.is_file() and not junk(p)):
            digest.update(path.relative_to(out).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:16]


def clear(out: Path) -> None:
    """Remove Skyhop's own files from an earlier build. Settings, keys and runtimes stay."""
    for name in ("app", "setup"):
        if (out / name).exists():
            shutil.rmtree(out / name)
    for name in LAUNCHERS:
        (out / name).unlink(missing_ok=True)


def make_app(app: Path) -> None:
    """The finished app, from source/desktop/build and the Python engine."""
    shutil.copytree(SOURCE / "src" / "skyhop", app / "engine" / "skyhop", ignore=SKIP)
    shutil.copytree(SOURCE / "desktop" / "build", app / "desktop" / "build", ignore=SKIP)
    shutil.copytree(SOURCE / "desktop" / "assets", app / "desktop" / "assets", ignore=SKIP)
    package = json.loads((SOURCE / "desktop" / "package.json").read_text(encoding="utf-8"))
    text = json.dumps({k: package[k] for k in ("name", "productName", "version", "main")}, indent=2) + "\n"
    (app / "desktop" / "package.json").write_bytes(text.encode())
    shutil.copy(TOP / "LICENSE", app / "LICENSE.txt")


def files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file() and not junk(p)}


def outdated() -> list[str]:
    """What in app/ is not what source/ makes now."""
    with tempfile.TemporaryDirectory() as made:
        make_app(Path(made) / "app")
        new, old = files(Path(made) / "app"), files(TOP / "app")
    wrong = [f"app/{name}" for name in sorted(new.keys() | old.keys()) if new.get(name) != old.get(name)]
    written = TOP / "setup" / "stamp.txt"
    if not wrong and (not written.exists() or written.read_text().strip() != stamp(TOP)):
        wrong.append("setup/stamp.txt")
    return wrong


def refresh() -> None:
    """Make app/ again, and give this version its stamp: a computer sets itself up again when that changes."""
    shutil.rmtree(TOP / "app", ignore_errors=True)
    make_app(TOP / "app")
    (TOP / "setup" / "stamp.txt").write_bytes((stamp(TOP) + "\n").encode())


def copy_to(out: Path) -> None:
    """Skyhop without its source: what belongs on a USB drive."""
    clear(out)
    shutil.copytree(TOP / "app", out / "app", ignore=SKIP)
    shutil.copytree(TOP / "setup", out / "setup", ignore=SKIP)
    for name in ("mac.sh", "linux.sh"):
        text(TOP / name, out / name)
        (out / name).chmod(0o755)
    text(TOP / "windows.bat", out / "windows.bat", windows=True)
    text(TOP / "setup" / "windows.ps1", out / "setup" / "windows.ps1", windows=True)
    found = sorted(p.name for p in out.iterdir() if p.is_file() and not junk(p))
    assert found == sorted(LAUNCHERS), found


def main(arguments: list[str]) -> None:
    subprocess.run("npm run build", cwd=SOURCE / "desktop", check=True, shell=True)  # npm is a .cmd on Windows
    if arguments == ["--check"]:
        if wrong := outdated():
            sys.exit("Out of date. Run `python source/scripts/build_usb.py` and commit what changes:\n  " + "\n  ".join(wrong[:20]))
        print("app/ is up to date.")
        return
    out = Path(arguments[0]).resolve() if arguments else TOP
    if out != TOP and TOP in out.parents and out.relative_to(TOP).parts[0] != "dist":
        sys.exit(f"{out} is inside the project. Choose dist/ or a folder outside it.")
    refresh()
    if out != TOP:
        copy_to(out)
    size = sum(len(data) for part in ("app", "setup") for data in files(out / part).values())
    print(f"{out}: {size / 1e6:.1f} MB, version {(out / 'setup' / 'stamp.txt').read_text().strip()}")


if __name__ == "__main__":
    main(sys.argv[1:])
