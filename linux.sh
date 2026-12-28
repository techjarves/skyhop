#!/bin/bash
# Starts Skyhop on Linux (x64). The first time it sets itself up.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
if [ "$(uname -s)" != Linux ]; then echo "This file is for Linux. Use mac.sh or windows.bat."; exit 1; fi
if [ "$(uname -m)" != x86_64 ]; then echo "Skyhop needs a 64-bit Intel or AMD computer on Linux."; exit 1; fi
if [ "${1:-}" = --remove ]; then # take Skyhop's own files off this computer; the USB drive keeps everything
  OLD="${XDG_CACHE_HOME:-$HOME/.cache}/skyhop"
  if [ -d "$OLD" ]; then rm -r -- "$OLD"; fi
  rm -f -- "${XDG_DATA_HOME:-$HOME/.local/share}/applications/io.github.techjarves.skyhop.desktop" \
    "${XDG_DATA_HOME:-$HOME/.local/share}/icons/io.github.techjarves.skyhop.png"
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

install_command() { # Debian's, Fedora's, Arch's and openSUSE's names for the same packages
  local old
  if command -v apt-get >/dev/null; then
    for old in $1; do # newer releases add t64 to some names
      if apt-cache show "${old}t64" >/dev/null 2>&1; then set -- "${1/$old/${old}t64}" "$2" "$3" "$4"; fi
    done
    echo "sudo apt-get install -y $1"
  elif command -v rpm-ostree >/dev/null; then return 0 # a system that can't be added to while it runs
  elif command -v dnf >/dev/null; then echo "sudo dnf install -y $2"
  elif command -v pacman >/dev/null; then echo "sudo pacman -S --needed --noconfirm $3"
  elif command -v zypper >/dev/null; then echo "sudo zypper --non-interactive install $4"
  fi
}
offer() { # what is missing, then the four lists: installs them if the user says yes; fails when they are not installed
  local command answer=''
  command=$(install_command "$2" "$3" "$4" "$5")
  echo "This Linux is missing $1."
  if [ -z "$command" ]; then echo "Install it with your system's software manager."; return 1; fi
  if ! [ -t 0 ]; then echo "To install it: $command"; return 1; fi
  echo "Skyhop can install it now with: $command"
  read -r -p "Install it? Your computer asks for your password. [y/N] " answer || true
  case $answer in [yY]*) ;; *) return 1 ;; esac
  # shellcheck disable=SC2086
  $command
}
has_file() { local f; for f in "$@"; do if [ -e "$f" ]; then return 0; fi; done; return 1; }

BIN="$APP/electron/skyhop"
missing() { ldd "$BIN" 2>/dev/null | sed -n 's/^[[:space:]]*\(.*\) => not found/\1/p' | sort -u | tr '\n' ' '; }
MISSING=$(missing)
if [ -n "$MISSING" ]; then
  offer "some standard desktop libraries: $MISSING" "libgtk-3-0 libnss3 libgbm1 libasound2 libxss1" \
    "gtk3 nss mesa-libgbm alsa-lib libXScrnSaver" "gtk3 nss mesa alsa-lib libxss" \
    "libgtk-3-0 mozilla-nss libgbm1 libasound2 libXss1" || exit 1
  MISSING=$(missing)
  if [ -n "$MISSING" ]; then echo "Still missing: $MISSING"; exit 1; fi
fi
if [ -z "${DISPLAY:-}" ]; then echo "Skyhop needs a desktop with X11 or XWayland. Log in to one and try again."; exit 1; fi
if [ "${XDG_SESSION_TYPE:-}" = wayland ]; then
  echo "Note: this is a Wayland session. Setup has an Allow button for seeing and controlling the screen. When your desktop asks,"
  echo "turn on \"Allow Remote Interaction\" and choose Share. This works on GNOME and KDE Plasma."
  if ! has_file /usr/lib*/gstreamer-1.0/libgstpipewire.so /usr/lib/*/gstreamer-1.0/libgstpipewire.so \
    || ! has_file /usr/lib*/libgstapp-1.0.so.0 /usr/lib/*/libgstapp-1.0.so.0; then
    offer "what Skyhop sees the screen with (GStreamer's PipeWire plugin)" "gstreamer1.0-pipewire gstreamer1.0-plugins-base" \
      "pipewire-gstreamer gstreamer1-plugins-base" "gst-plugin-pipewire gst-plugins-base" \
      "gstreamer-plugin-pipewire gstreamer-plugins-base" || echo "Skyhop starts without it, but can't do tasks on the screen."
  fi
fi
ARGS=(--ozone-platform=x11 "--skyhop-root=$ROOT")
if ! unshare -Ur true 2>/dev/null; then
  echo "Note: this system blocks Electron's inner sandbox, so Skyhop's own windows run without it."
  ARGS+=(--no-sandbox)
fi
cd "$APP"
if [ -n "${SKYHOP_FOREGROUND:-}" ]; then exec "$BIN" "${ARGS[@]}"; fi
LOG="$CACHE/start.log"
# The desktop files permissions and shortcuts under the name of the unit a program runs in. Without one of its own that
# would be the app Skyhop was started from, such as the terminal. It takes the name only when an app entry has it too.
NAME=io.github.techjarves.skyhop
OWN=()
if systemd-run --user --scope --quiet --collect true 2>/dev/null; then
  OWN=(systemd-run --user --scope --quiet --collect "--unit=app-$NAME-$$")
  SHARE="${XDG_DATA_HOME:-$HOME/.local/share}"
  # shellcheck disable=SC2016
  QUOTED=$(printf '%s' "$ROOT/linux.sh" | sed 's/[\\"`$]/\\\\&/g; s/%/%%/g')
  # StartupWMClass ties Skyhop's windows to this entry, for its icon in the dock. The icon is a copy, for when the drive is away.
  { mkdir -p "$SHARE/applications" "$SHARE/icons" && cp -- "$ROOT/app/desktop/assets/icon.png" "$SHARE/icons/$NAME.png" &&
    printf '[Desktop Entry]\nType=Application\nName=Skyhop\nNoDisplay=true\nIcon=%s\nStartupWMClass=skyhop\nExec=bash "%s"\n' \
      "$SHARE/icons/$NAME.png" "$QUOTED" > "$SHARE/applications/$NAME.desktop"; } 2>/dev/null || true
fi
nohup ${OWN[@]+"${OWN[@]}"} "$BIN" "${ARGS[@]}" >"$LOG" 2>&1 </dev/null &
PID=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do
  sleep 0.5
  if ! kill -0 "$PID" 2>/dev/null; then
    CODE=0; wait "$PID" || CODE=$?
    if [ "$CODE" = 0 ] && ! grep -q "Failed to create.*Singleton" "$LOG"; then
      echo "This start of Skyhop closed again without an error. That is normal if Skyhop was already open."
      echo "If no Skyhop window or badge is on the screen, look in: $LOG"
      exit 0
    fi
    echo "Skyhop could not start (code $CODE). The last lines of $LOG:"
    tail -n 20 "$LOG"
    exit 1
  fi
done
echo "Skyhop is running. You can close this window."
