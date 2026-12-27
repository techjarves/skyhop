#!/bin/bash
# Starts Skyhop on a Mac. The first time on each kind of Mac it sets itself up.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
if [ "$(uname -s)" != Darwin ]; then echo "This file is for macOS. Use linux.sh or windows.bat."; exit 1; fi
ARCH=$(uname -m)
if [ "$ARCH" = x86_64 ] && [ "$(sysctl -in sysctl.proc_translated 2>/dev/null || true)" = 1 ]; then ARCH=arm64; fi
case "$ARCH" in arm64) SYSTEM=macos-arm64 ;; *) SYSTEM=macos-x64 ;; esac
. "$ROOT/setup/common.sh"
IMAGE="$HOME_DIR/skyhop.dmg"

if ! is_ready || [ ! -f "$IMAGE" ]; then
  if pgrep -qf '/Skyhop.app/Contents/MacOS/Skyhop'; then echo "Skyhop is still running. Quit it first, then start this again."; exit 1; fi
  STAGE=$(mktemp -d "${TMPDIR:-/tmp}/skyhop-setup.XXXXXX")
  trap 'rm -rf "$STAGE"' EXIT
  first_setup "$STAGE"
  rm -rf "$STAGE"; trap - EXIT
fi

MOUNT=$(/usr/bin/hdiutil attach -readonly -nobrowse -noautoopen "$IMAGE" | sed -n 's|.*\(/Volumes/.*\)$|\1|p' | tail -1)
[ -n "$MOUNT" ] || { echo "Could not open $IMAGE"; exit 1; }
/usr/bin/open "$MOUNT/Skyhop.app" --args "--skyhop-root=$ROOT"
# Eject the image once Skyhop quits, so the drive can be removed.
# Two looks, a moment apart: Skyhop also closes for a second when it restarts itself.
# shellcheck disable=SC2016
nohup /bin/bash -c 'runs() { pgrep -f "^$1/Skyhop.app/Contents/MacOS/Skyhop" >/dev/null; }
sleep 5
while [ -d "$1/Skyhop.app" ]; do
  sleep 2; runs "$1" && continue
  sleep 3; runs "$1" || /usr/bin/hdiutil detach -quiet "$1"
done' _ "$MOUNT" >/dev/null 2>&1 &
echo "Skyhop is running. You can close this window."
