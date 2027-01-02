<div align="center">

# Skyhop

Tell your computer what to do. An AI helper that reads the screen, clicks and types.

🎥 **Watch the setup and demo video:** https://youtu.be/Ef5gWFw16nM

<a href="https://youtu.be/Ef5gWFw16nM">
  <img src="source/docs/images/skydive-on-usb.jpg" width="800" alt="Watch the Skyhop setup and demo video on YouTube">
</a>

**[Get started](#get-started)** &nbsp;·&nbsp; **[Choose an AI](#choose-your-ai)** &nbsp;·&nbsp; **[Privacy](#privacy)** &nbsp;·&nbsp; **[Known limits](#known-limits)** &nbsp;·&nbsp; **[Architecture](source/docs/ARCHITECTURE.md)**

Windows &nbsp;·&nbsp; macOS &nbsp;·&nbsp; Linux &nbsp;·&nbsp; MIT licence

</div>

Ask for something in plain words. Skyhop works in the apps you already use, shows each step, and stops the moment
you want it to. Everything it needs sits in one folder, so you can carry it on a USB drive from one computer to the next.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="source/docs/images/flow-dark.png">
  <img src="source/docs/images/flow-light.png" alt="Four steps: say or type a task, watch it work, approve the change, get a short answer.">
</picture>

## Why Skyhop

<table>
<tr><td width="230"><b>Carry it with you</b></td><td>The app, its settings and your keys live in one folder. No installer, no account with us.</td></tr>
<tr><td width="230"><b>Bring your own AI</b></td><td>Use a ChatGPT plan, an API key, or a model that runs on your own computer.</td></tr>
<tr><td width="230"><b>Reads before it looks</b></td><td>It works from the names of buttons and fields, and sends a picture only when that isn't enough.</td></tr>
<tr><td width="230"><b>Talk to it</b></td><td>Say “Hey Sky” and the task. Your speech is turned into text on your computer.</td></tr>
<tr><td width="230"><b>You stay in charge</b></td><td>It asks before risky actions, pauses when you move the mouse, and stops when you press Esc twice.</td></tr>
</table>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="source/docs/images/window-dark.png">
  <img src="source/docs/images/window-light.png" alt="Skyhop's Home, where you type a task, and History, where past tasks are kept.">
</picture>

## Get started

1. **[Download Skyhop](https://github.com/techjarves/skyhop/archive/refs/heads/main.zip)** and unzip it.
2. Keep the folder on your computer, or copy it to a USB drive (exFAT works).
3. Start it:

| System | How to start it |
|---|---|
| **Windows** 10 or 11, 64-bit | Double-click `windows.bat` |
| **macOS** on Apple chips (M1 or newer) | Open Terminal, type `bash` and a space, drag `mac.sh` in, press Enter |
| **Linux** x64 with GNOME, KDE Plasma or any X11 desktop | Run `bash linux.sh` |

There is nothing else to install. The first start on each kind of system downloads about 280 MB and takes a few minutes. After that it opens in seconds.
Allow about 1.5 GB of space for each system.

Then press <kbd>Ctrl</kbd> + <kbd>Alt</kbd> + <kbd>Space</kbd> (<kbd>Control</kbd> + <kbd>Option</kbd> + <kbd>Space</kbd>
on a Mac) and type a task. Three to begin with:

- *Open Calendar*
- *What does this error mean?*
- *Find my latest download*

## Choose your AI

| AI | What you need |
|---|---|
| **ChatGPT plan** | Sign in through OpenAI's own Codex program |
| **OpenAI, Claude, Gemini, DeepSeek, OpenRouter** and others | An API key from the provider, who may charge for use |
| **Ollama, LM Studio** | A model with vision on your own computer |
| **Something else** | Any address that takes OpenAI-style requests |

You can give quick tasks to one AI and longer ones to another. A Claude subscription can't be used here, only an API key.

## Privacy

- **Your screen goes to the AI you chose** while a task runs: names and text from the window in front, and pictures when needed.
  With Ollama or LM Studio it stays on your computer.
- **Your voice stays with you.** Speech becomes text on your computer, and no recording leaves it.
- **History stays on the drive.** It keeps your last 200 tasks, their steps and the answers, never pictures of your screen.
  It isn't encrypted. Clear it or turn it off under Privacy.
- **Keys are saved on the drive.** Turn on a passphrase in Settings, or anyone holding the drive can read them.
- **Password managers are hidden** from the AI. Passwords shown in a browser are not.

## Known limits

Skyhop is young. Watch it work, and don't leave it alone with anything important.

- The AI can misread a screen, and the rules that ask first can miss a risky step.
- Setup doesn't work on Macs with an Intel processor yet.
- On Linux with Wayland it works on GNOME and KDE Plasma, which ask you once to share the screen and allow remote interaction.
  Other Wayland desktops, such as Sway or Hyprland, need an X11 session. It works from pictures alone in Wayland apps, and it
  stops while a password manager is open, because it can't hide only that window.
- The Windows version passes most automated tests but has had little use on real PCs.
- macOS asks for Screen Recording and Accessibility on each Mac, and again after an update.

<details>
<summary><b>Tips for USB drives and small disks</b></summary>
<br>

- Quit Skyhop from its icon in the menu bar or taskbar before you unplug the drive.
- Downloads stay in `runtime/<system>/downloads` so an update can use them again. Delete that folder to free about 270 MB.
- On Linux, `linux.sh` offers to install system libraries it needs and doesn't find. Sound needs none: Skyhop brings its own.
- `bash linux.sh --remove` clears Skyhop's files from a Linux computer.
- `SKYHOP_TERMINAL=1` keeps setup in the terminal.

</details>

## What is in the folder

<table>
<tr><td width="230"><code>mac.sh</code>, <code>windows.bat</code>, <code>linux.sh</code></td><td>Start Skyhop</td></tr>
<tr><td width="230"><code>app</code>, <code>setup</code></td><td>The finished app, and what its first start needs</td></tr>
<tr><td width="230"><code>runtime</code>, <code>data</code></td><td>Made on the first start: downloads, and your settings, keys and history. <b>Never share <code>data</code></b></td></tr>
<tr><td width="230"><code>source</code></td><td>The code. You only need it to change Skyhop</td></tr>
</table>

## Work on it

You need [uv](https://docs.astral.sh/uv/) and [Node.js 22](https://nodejs.org) or newer.

```bash
git clone https://github.com/techjarves/skyhop.git
cd skyhop/source
uv venv --python 3.12 .venv
uv pip install --python .venv -e ".[dev]"
npm ci --prefix desktop
```

```bash
uv run --no-sync python -m pytest            # test the engine
npm test --prefix desktop                    # test the app
uv run --no-sync scripts/try_mac.py          # on a Mac: try a change in seconds
uv run --no-sync scripts/build_usb.py        # make app/ again; commit it with your change
```

The Python engine is in `source/src/skyhop`, and the Electron app in `source/desktop`.
[How it all fits together](source/docs/ARCHITECTURE.md). Found a problem? [Open an issue](https://github.com/techjarves/skyhop/issues).

## Credit

Skyhop is a fork of [OpenSky](https://github.com/Abhishek764/opensky) by Abhishek and contributors, used under the
[MIT licence](LICENSE). It is not affiliated with OpenAI, Anthropic or any other provider.
