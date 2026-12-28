# Architecture

Skyhop is a Python engine behind an Electron desktop app. This page explains
how the parts fit together so you can find your way around before changing
anything.

## Goals

1. **The user is always in charge.** Every action can be stopped instantly; the
   user's own mouse wins over the agent's.
2. **Any model.** One OpenAI-compatible client covers hosted and local models; Claude is reached through its own API.
3. **Fast enough to watch.** Few round trips, small requests.
4. **Easy to change.** Each module has one job and a test at its public edge.

## Modules

```
source/src/skyhop/
  cli.py        entry point: engine, run, init, doctor
  engine.py     `skyhop engine`: JSON lines on stdin/stdout for the desktop app
  config.py     Config dataclass, provider presets, ~/.skyhop/config.json
  secrets.py    API keys in the OS keychain (keyring)
  llm.py        picks the client for the provider
  api_client.py the OpenAI-compatible one, with a connection that stays open
  claude.py     Claude's own API: keeps what it has read between steps, thinks as long as `effort` says
  agent.py      the see → think → act loop
  tools.py      tool schemas the model sees, and ToolBox that runs them
  safety.py     which actions need the user's review
  screen.py     capture, downscale, grid, image→screen coordinate mapping
  actions.py    Executor: mouse, keyboard, opening things
  keys_mac.py, keys_x11.py   exact keys and typed text on a Mac and on Linux (X11), by the keyboard layout in use
  monitor.py    global hotkey, Esc-Esc, "user moved the mouse"
  context.py    active window, selected text, focus handling
  voice.py      microphone recording and speech-to-text
  speech.py     captions said out loud, with the optional speak extra
  parakeet.py   on-device speech-to-text
  elements.py   the controls on screen: what is listed, and the Windows reader (UI Automation)
  apps_linux.py              finds and starts Linux apps by name, from their desktop entries
  wayland.py                 the picture, pointer, keys and shortcut on a Wayland desktop, through its portal
  elements_mac.py, elements_linux.py   the same list on a Mac (Accessibility) and on Linux (AT-SPI)
source/desktop/src/
  main.ts       windows (bar, overlay, settings, beacon), tray, engine process
  engine.ts     starts `skyhop engine` and speaks its protocol
  ui/           the windows' scripts; cursor.ts and flight.ts are the cursor on the overlay
```

Dependencies point one way: `engine` → `agent` → `tools` → `actions`/`screen`.
`agent` knows nothing about the desktop app, so it runs the same in the
terminal (`skyhop run`) and in tests.

## The loop

```
user text (+ active window, selection, screenshot)
        │
        ▼
 ┌─────────────── Agent.run ───────────────┐
 │ prune old screenshots                   │
 │ model.chat(messages, tools)  ◀──────┐   │
 │   no tool calls → answer, done      │   │
 │   tool calls  → for each:           │   │
 │       safety.needs_review → confirm │   │
 │       ToolBox.call                  │   │
 │   any action? wait to settle,       │   │
 │       attach the new screen  ───────┘   │
 └─────────────────────────────────────────┘
```

Every tool call gets a `tool` reply, even when the user stops mid-batch;
otherwise the next request would be rejected by the API.

The model ends a task in the same reply as its last steps with `finish`. The agent believes it only when every step
worked, the last one changed something on the screen, and no short message such as "Could not save" came up; otherwise
the model gets the new screen (`Agent._why_not_finished`). The same step on a screen that looks the same runs twice, not
more. A reply that breaks off is asked for once more, but never after one of its steps has run.

## Coordinates

What the model gets of the screen is first of all a list: the controls and the plain text of the front window, what
is in its fields, and what is on or selected (`elements.Page`). A picture goes along only for a reason
(`Agent._why_a_picture`): the list leaves a big part of the window undescribed or was cut short, nothing in it changed,
a step failed or was aimed at a point, the task is about how something looks, or the model asked with `screenshot`.
With `always_pictures`, or where the controls can't be read, a picture goes along at every step.

`wait` ends as soon as the page says something new and holds still. `press` and `type_text` also take the `name` of a
control that an earlier call of the same turn brings up, so one reply can work across pages; it is refused when several
controls have that name, when it is still the old page's, and for an unread dialog's "OK".

The model sees a screenshot scaled to `screenshot_max_width` (1280 by default)
and gives coordinates in that image. `Screenshot.to_screen` maps them back:

```
real_x = monitor_left + image_x × scale
```

Some models, such as Qwen3-VL, give positions from 0 to 1000 across the image
whatever they are asked for. For those (`Config.relative_coordinates`) the
prompt and the tools say so, the pixel grid is left out, and `ToolBox` turns the
position into image pixels first. The list of controls uses the same scale.

The engine makes itself per-monitor DPI aware on Windows, so capture (mss)
and input (pyautogui, pynput) use physical pixels. Overlay drawing goes to the
desktop app in screen pixels, and the overlay window maps them to its own.

The overlay covers the whole screen, so whatever moves on it for long (Skyhop's
cursor, the frame around the screen) is an element animated with `transform` or
`opacity`, which costs no repaint. The canvas under it is redrawn only while a
drawing or a caption is up. No action waits for an animation.

## Threads

| Thread (engine) | Runs |
| --- | --- |
| Main | reads commands from stdin and dispatches them |
| Agent worker | `Agent.run`; blocking model calls and actions |
| Voice | microphone and transcription |
| pynput keyboard | hotkey and Esc-Esc detection |
| pynput mouse | user-took-the-mouse detection |

Every thread reports to the desktop app by writing one JSON event per line to
stdout. Confirmation blocks the agent worker on a `threading.Event` until the
user allows or denies the step in the bar.

## Stopping

All three stop paths (Stop button, Esc-Esc, hotkey) and the mouse interrupt
call `Agent.stop()`, which sets an event checked before each model call and
each action. Moving the mouse into a screen corner raises pyautogui's
fail-safe, which also stops the run.

To tell the agent's mouse moves from the user's, the `Executor` records where
it last put the cursor and marks itself busy while moving. Any move outside
that window and more than 40 px away is the user's.

## Safety layer

`safety.needs_review` returns true when:

- the model set `sensitive: true` (it is told to for sending, buying,
  deleting, submitting…), or
- the shortcut is a known destructive one (Shift+Delete, Alt+F4, Cmd+Q…), or
- `open` targets an executable or script, or
- `press` or a click is on a control whose name says it sends, pays, deletes or the like, or
- typed text contains destructive shell commands, or
- `confirm_all_actions` is on.

`Executor.open` only hands `http`, `https` and `mailto` links to the browser;
other URL schemes reach arbitrary OS protocol handlers and are refused.

## Keys

API keys entered in Settings are stored with `keyring` (Windows Credential
Manager, macOS Keychain, Secret Service on Linux). Environment variables take
precedence. Keys are never written to `config.json`.

## Testing

Tests sit at the public edges:

- `Agent.run` with a scripted fake model client and a fake executor
- `ToolBox.call` with fake executor and overlay
- `safety.needs_review`, `Screenshot` mapping, `Config` load/save/resolve

The overlay cursor's path is tested with `npm test` in `source/desktop/`.

Nothing in the test suite needs a display, a network or an API key.
