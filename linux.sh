#!/bin/bash
# Starts Skyhop on Linux (x64). The first time it sets itself up.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
if [ "$(uname -s)" != Linux ]; then echo "This file is for Linux. Use mac.sh or windows.bat."; exit 1; fi
if [ "$(uname -m)" != x86_64 ]; then echo "Skyhop needs a 64-bit Intel or AMD computer on Linux."; exit 1; fi
if [ "${1:-}" = --remove ]; then # take Skyhop's own files off this computer; the USB drive keeps everything
  OLD="${XDG_CACHE_HOME:-$HOME/.cache}/skyhop"
  if [ -d "$OLD" ]; then rm -r -- "$OLD"; fi
  echo "Skyhop is off this computer."; exit 0
fi
SYSTEM=linux-x64
. "$ROOT/setup/common.sh"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/skyhop"
APP="$CACHE/$STAMP"
IMAGE="$HOME_DIR/skyhop.tar"

if [ ! -f "$APP/complete" ]; then
  mkdir -p "$CACHE"
  STAGE=$(mktemp -d "$CACHE/new.XXXXXX")
  trap 'rm -rf "$STAGE"' EXIT
  if is_ready && [ -f "$IMAGE" ]; then
    echo "Preparing Skyhop on this computer..."
    tar -xf "$IMAGE" -C "$STAGE"
  else
    first_setup "$STAGE"
  fi
  touch "$STAGE/complete"
  rm -rf "$APP"; mv "$STAGE" "$APP"; trap - EXIT
fi

BIN="$APP/electron/skyhop"
MISSING=$(ldd "$BIN" 2>/dev/null | sed -n 's/^[[:space:]]*\(.*\) => not found/\1/p' | sort -u | tr '\n' ' ')
if [ -n "$MISSING" ]; then
  echo "This Linux is missing some standard desktop libraries: $MISSING"
  echo "On Debian or Ubuntu: sudo apt install libgtk-3-0 libnss3 libgbm1 libasound2 libxss1"
  exit 1
fi
if [ -z "${DISPLAY:-}" ]; then echo "Skyhop needs an X11 desktop. Log in with an X11 (Xorg) session and try again."; exit 1; fi
if [ "${XDG_SESSION_TYPE:-}" = wayland ]; then
  echo "Note: this is a Wayland session. Skyhop can't see or control Wayland apps; choose an X11 (Xorg) session at login."
fi
ARGS=(--ozone-platform=x11 "--skyhop-root=$ROOT")
if ! unshare -Ur true 2>/dev/null; then
  echo "Note: this system blocks Electron's inner sandbox, so Skyhop's own windows run without it."
  ARGS+=(--no-sandbox)
fi
cd "$APP"
if [ -n "${SKYHOP_FOREGROUND:-}" ]; then exec "$BIN" "${ARGS[@]}"; fi
nohup "$BIN" "${ARGS[@]}" >/dev/null 2>&1 &
echo "Skyhop is running. You can close this window."
