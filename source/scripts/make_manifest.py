"""Write setup/manifest.json and python.tsv: official download links, sizes and SHA-256 sums.

The sums are pinned here by hand from each project's own release page. Run after changing a version.
"""

import json
import re
import subprocess
from pathlib import Path

SETUP = Path(__file__).resolve().parent.parent.parent / "setup"
VERSION = "0.1.0"
ELECTRON = "https://github.com/electron/electron/releases/download/v45.7.0/electron-v45.7.0-{}.zip"
NODE = "https://nodejs.org/dist/v26.15.1/node-v26.15.1-{}"
DUGITE = "https://github.com/desktop/dugite-native/releases/download/v2.56.1-1/dugite-native-v2.56.1-43cd244-{}.tar.gz"
MINGIT = "https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.2/MinGit-2.56.1.2-{}.zip"
CODEX = "https://github.com/openai/codex/releases/download/rust-v0.180.0/codex-{}"
# For the microphone, where the computer has none of its own. This build needs only ALSA and an old C library; the
# newer ones are .conda files, which the bundled Python can't unpack.
PORTAUDIO = "https://conda.anaconda.org/conda-forge/linux-64/portaudio-19.6.0-{}.tar.bz2"
PYTHON = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261215/"
          "cpython-3.12.16%2B20261215-{}-install_only_stripped.tar.gz")

# system: {part: (link, name in the link, sha256)}
PARTS = {
    "macos-arm64": {
        "electron": (ELECTRON, "darwin-arm64", "6ccded869a1211225ae94258a0988429fe02aedbdafd979e09fb91c9445a01b3"),
        "node": (NODE, "darwin-arm64.tar.gz", "61736b6519adcc3142aba5a7cffe0763cd750f96b58a27ea4c95f109d9fe6515"),
        "git": (DUGITE, "macOS-arm64", "50d3cc0c2370304a137f52083912607b458fd05b2e1fed323379a8d264b5582a"),
        "codex": (CODEX, "aarch64-apple-darwin.tar.gz", "831d567bcae971710c6f8ea876dc25c386d25b1f4c9149fad421e506ab5ade8a"),
        "python": (PYTHON, "aarch64-apple-darwin", "608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255"),
    },
    "macos-x64": {
        "electron": (ELECTRON, "darwin-x64", "1c1610dd4f2176690ad8b89a4db62f1beef155c05db372bd5c5c4493f5bc3091"),
        "node": (NODE, "darwin-x64.tar.gz", "e03baed9ebdf74d98987bff133984d3546458ace517fe6669c6e995ff0c61a32"),
        "git": (DUGITE, "macOS-x64", "4522e2bdcc52c8f205f5fe561d337a24fa0a16d190ac47eb85fcc09a5fdb9da4"),
        "codex": (CODEX, "x86_64-apple-darwin.tar.gz", "5254d568880ea6a8d255db68bd43d8e31e92a99e8b48514e23c5f3229a8beb9b"),
        "python": (PYTHON, "x86_64-apple-darwin", "c6383b7e07bfda82bde259e716b1a66b57e794601bc883c4a60a14d5685fa995"),
    },
    "linux-x64": {
        "electron": (ELECTRON, "linux-x64", "12d485d751fd7b301898d7186704f8826e639d9d246be12edc7f3bb0090e768d"),
        "node": (NODE, "linux-x64.tar.gz", "1866b4e5a0116e006cdffd40c32980429760613406df18fa5e8900efd0a662cd"),
        "git": (DUGITE, "ubuntu-x64", "ec5d29407d0cf0a0cbd00bbd89b79a91a8213c03581893fcc5e3709387c9ca19"),
        "codex": (CODEX, "x86_64-unknown-linux-musl.tar.gz", "5e71d014a798f154f0bf569f7b3b580b6506ddc3981fadbe8c7947c9bb8ea008"),
        "portaudio": (PORTAUDIO, "h583fa2b_7", "4de3bbe980d9a8d27e13619d0c24daa3d947c317ae15d0e82c4d9cd129412e1e"),
        "python": (PYTHON, "x86_64-unknown-linux-gnu", "482ab7e324d42b0701f9ae88a8a86e9591b84a9a89d69e91d760796474609aad"),
    },
    "windows-x64": {
        "electron": (ELECTRON, "win32-x64", "911cf1d9f6f0af55971f53a3e316b5c22706eaba6c54095f976446932c3cfd82"),
        "node": (NODE, "win-x64.zip", "d2547f11d5f9b9d227c73ae32ce7c47ea9acfdf1fe77421268909c5e0c37de1e"),
        "git": (MINGIT, "64-bit", "e9a9cad9be796c049d2bf709aadb728d85615011675b8e0c67548bda66f30d28"),
        "codex": (CODEX, "x86_64-pc-windows-msvc.exe.zip", "d2255d6a79415c27b146af88255f6ea66844340f9d225bc1dda47be851fcf271"),
        "python": (PYTHON, "x86_64-pc-windows-msvc", "51ce1061f62891598a63d3adefd55d4e6381ac82f2d2dbc7fe352511789831da"),
    },
}
LABELS = {"electron": "Electron", "node": "Node.js", "git": "Git", "codex": "ChatGPT connection (Codex)", "portaudio": "PortAudio"}


def size(url: str) -> int:
    done = subprocess.run(["curl", "-fsSIL", "-m", "20", "--retry", "5", "--retry-all-errors", url],
                          capture_output=True, text=True, check=True)
    return int(re.findall(r"(?im)^content-length: (\d+)", done.stdout)[-1])


def main() -> None:
    systems, python = {}, []
    for system, parts in PARTS.items():
        systems[system] = {}
        for name, (link, which, sha) in parts.items():
            url = link.format(which)
            if name == "python":
                python.append(f"{system}\t{url}\t{sha}\t{size(url)}\n")
                continue
            entry = {"label": LABELS[name], "url": url, "sha256": sha, "size": size(url)}
            if name == "node":
                entry["strip"] = 1  # its files sit inside one folder
            systems[system][name] = entry
        total = sum(p["size"] for n, p in systems[system].items() if n not in ("codex", "portaudio")) + int(python[-1].split("\t")[3])
        print(f"{system}: {total / 1e6:.0f} MB to download")
    (SETUP / "manifest.json").write_text(json.dumps({"version": VERSION, "systems": systems}, indent=2) + "\n")
    (SETUP / "python.tsv").write_text("".join(python))


if __name__ == "__main__":
    main()
