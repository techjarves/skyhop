"""Try Skyhop's newest code on this Mac in a few seconds, without setup and without allowing access again.

    python source/scripts/try_mac.py            put the newest code in and open it again
    python source/scripts/try_mac.py --fresh    make the test app again, after setup's downloads or packages changed

macOS ties what the user allowed to the exact files in an app. The test app, dist/try/Skyhop Test.app, holds only
a loader that never changes, and runs Skyhop's code from the folder beside it. It uses the settings in dist/Skyhop.

For development only: any program that can write to dist/try can run code with the access given to the test app.
The app that setup builds has its code inside its signature instead.
"""

import json
import os
import plistlib
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent
TOP = SOURCE.parent
ROOT = Path(os.environ.get("SKYHOP_TRY_ROOT", TOP / "dist" / "Skyhop"))  # whose settings it uses
HOME = TOP / "dist" / "try"
APP = HOME / "Skyhop Test.app"
PROGRAM = APP / "Contents/MacOS/Skyhop"
BUNDLE_ID = "local.skyhop.test"
LOADER = """// Runs Skyhop from the folder beside this app. See scripts/try_mac.py.
const { app } = require('electron');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const home = path.resolve(process.resourcesPath, '../../..');
if (!process.argv.some((arg) => arg.startsWith('--skyhop-root=')))
  process.argv.push('--skyhop-root=' + readFileSync(path.join(home, 'root.txt'), 'utf8').trim());
app.setAppPath(path.join(home, 'desktop'));
require(path.join(home, 'desktop', 'build', 'main.cjs'));
"""


def run(*command: object, **options) -> str:
    return subprocess.run([str(part) for part in command], check=True, text=True, stdout=subprocess.PIPE, **options).stdout


def running() -> list[int]:
    found = subprocess.run(["pgrep", "-f", f"^{PROGRAM}( |$)"], text=True, stdout=subprocess.PIPE).stdout
    return [int(pid) for pid in found.split()]


def quit_app() -> None:
    for pid in running():
        os.kill(pid, signal.SIGTERM)
    for _ in range(100):
        if not running():
            return
        time.sleep(0.1)
    sys.exit("The test app is still open. Quit it, then try again.")


def make_app() -> None:
    """The part that stays the same: Electron, Python and the tools, from the runtime that setup built."""
    sys.path.insert(0, str(TOP / "setup"))
    from build import sign_mac

    image = TOP / "dist" / "Skyhop" / "runtime" / f"macos-{'arm64' if os.uname().machine == 'arm64' else 'x64'}" / "skyhop.dmg"
    if not image.exists():
        sys.exit("Run dist/Skyhop/mac.sh once first.")
    shutil.rmtree(HOME, ignore_errors=True)
    HOME.mkdir(parents=True)
    was_open = str(image) in run("hdiutil", "info")
    mount = run("hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", image, stderr=subprocess.DEVNULL)
    volume = Path(mount[mount.index("/Volumes/"):].splitlines()[0])
    try:
        run("ditto", volume / "Skyhop.app", APP)
        for name in ("python", "node", "git"):
            run("ditto", volume / name, HOME / name)
    finally:
        if not was_open:
            run("hdiutil", "detach", "-quiet", volume)
    info = APP / "Contents/Info.plist"
    plist = plistlib.loads(info.read_bytes())
    plist.update(CFBundleName="Skyhop Test", CFBundleDisplayName="Skyhop Test", CFBundleIdentifier=BUNDLE_ID)
    info.write_bytes(plistlib.dumps(plist))
    inside = APP / "Contents/Resources/app"
    shutil.rmtree(inside)
    inside.mkdir()
    (inside / "main.cjs").write_text(LOADER)
    (inside / "package.json").write_text(json.dumps({"name": "skyhop", "productName": "Skyhop", "version": "0.1.0", "main": "main.cjs"}))
    sign_mac(APP)


def put_code_in() -> None:
    desktop, engine = HOME / "desktop", next((HOME / "python/lib").glob("python3.*")) / "site-packages/skyhop"
    for folder in (desktop, engine):
        shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(SOURCE / "desktop/build", desktop / "build")
    shutil.copytree(SOURCE / "desktop/assets", desktop / "assets")
    shutil.copytree(SOURCE / "src/skyhop", engine, ignore=shutil.ignore_patterns("__pycache__"))
    main = desktop / "build/main.cjs"
    code = main.read_text(encoding="utf-8")
    assert "local.skyhop.app" in code
    main.write_text(code.replace("local.skyhop.app", BUNDLE_ID), encoding="utf-8")  # so it never resets the installed app's access
    (HOME / "root.txt").write_text(f"{ROOT}\n")


def add_packages() -> None:
    """The Python packages added since the test app was made. They are beside the app, so its permissions stay."""
    sys.path.insert(0, str(TOP / "setup"))
    from build import install_packages

    system = f"macos-{'arm64' if os.uname().machine == 'arm64' else 'x64'}"
    wanted, have = (TOP / "setup/locks" / f"{system}.txt").read_text(), HOME / "packages.txt"
    if not have.exists() or have.read_text() != wanted:
        install_packages(HOME, TOP / "setup", system)
        have.write_text(wanted)


def main() -> None:
    if sys.platform != "darwin":
        sys.exit("This is for a Mac.")
    if subprocess.run(["pgrep", "-qf", "^/Volumes/Skyhop[^/]*/Skyhop.app/Contents/MacOS/Skyhop"]).returncode == 0 and "SKYHOP_TRY_ROOT" not in os.environ:
        sys.exit("The installed Skyhop is open. Quit it first: both use the same settings.")
    start = time.monotonic()
    run("npm", "run", "build", cwd=SOURCE / "desktop")
    quit_app()
    fresh = "--fresh" in sys.argv or not PROGRAM.exists()
    if fresh:
        make_app()
    add_packages()
    put_code_in()
    run("open", APP)
    print(f"Skyhop Test is open with the newest code, after {time.monotonic() - start:.1f} s."
          + (" Allow access for it once." if fresh else ""))


if __name__ == "__main__":
    main()
