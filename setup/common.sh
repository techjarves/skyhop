# Shared by mac.sh and linux.sh. Needs ROOT and SYSTEM.
HOME_DIR="$ROOT/runtime/$SYSTEM"
STAMP=$(tr -d '\r\n' < "$ROOT/setup/stamp.txt")
mkdir -p "$HOME_DIR" "$ROOT/data" 2>/dev/null || { echo "This drive is read-only. Skyhop needs to save its files on it."; exit 1; }

is_ready() { [ -f "$HOME_DIR/ready.txt" ] && [ "$(tr -d '\r\n' < "$HOME_DIR/ready.txt")" = "$STAMP" ]; }

check_sum() { # file, sha256
  local got
  if command -v sha256sum >/dev/null; then got=$(sha256sum "$1"); else got=$(shasum -a 256 "$1"); fi
  [ "${got%% *}" = "$2" ]
}

draw() { # percent, label: one line that fits the terminal, drawn over itself
  [ -t 1 ] || return 0
  local columns size full bar='' i text
  columns=$(tput cols 2>/dev/null || echo 60); size=$((columns / 3)); full=0
  if [ $size -gt 30 ]; then size=30; fi
  full=$(($1 * size / 100))
  for ((i = 0; i < size; i++)); do if [ $i -lt $full ]; then bar+='█'; else bar+='░'; fi; done
  text="$2"; i=$((columns - size - 10)); if [ $i -lt 4 ]; then text=''; else text="${text:0:$i}"; fi
  printf '\r  %s %3d%%  %s' "$bar" "$1" "$text"
}

fetch() { # url, file, size, label
  local got pid
  curl -fsSL --retry 4 --retry-delay 2 -C - -o "$2" "$1" & pid=$!
  # shellcheck disable=SC2064
  trap "kill $pid 2>/dev/null; echo; exit 130" INT
  while kill -0 $pid 2>/dev/null; do
    got=0; if [ -f "$2" ]; then got=$(($(wc -c < "$2"))); fi
    draw $((got * 100 / $3)) "$4"
    sleep 0.2
  done
  trap - INT
  wait $pid || { echo; return 1; }
  draw 100 "$4"; if [ -t 1 ]; then echo; fi
}

wants_window() {
  [ -z "${SKYHOP_TERMINAL:-}" ] && [ -z "${SSH_CONNECTION:-}" ] || return 1
  [ "$(uname -s)" = Darwin ] || [ -n "${DISPLAY:-}" ]
}

first_setup() { # stage: fetch Python, then let it do the rest
  local stage=$1 folder name url sum size python code
  echo
  echo "  Welcome to Skyhop. The first start sets things up and takes a few minutes."
  echo
  IFS=$'\t' read -r url sum size < <(tr -d '\r' < "$ROOT/setup/python.tsv" | awk -F'\t' -v s="$SYSTEM" '$1==s {print $2"\t"$3"\t"$4}')
  folder="${SKYHOP_DOWNLOADS:-$HOME_DIR/downloads}"; name="$folder/python.tar.gz"
  mkdir -p "$folder"
  if ! { [ -f "$name" ] && check_sum "$name" "$sum"; }; then
    command -v curl >/dev/null || { echo "  Skyhop's setup needs curl. Install it and start again."; exit 1; }
    fetch "$url" "$name.part" "$size" "Getting ready" || { echo "  Could not download Python. Check the internet connection and start again."; exit 1; }
    if ! check_sum "$name.part" "$sum"; then rm -f "$name.part"; echo "  The Python download was damaged. Start again to retry."; exit 1; fi
    mv -f "$name.part" "$name"
  fi
  tar -xzf "$name" -C "$stage"
  python="$stage/python/bin/python3"
  set -- --root "$ROOT" --system "$SYSTEM" --stage "$stage" --stamp "$STAMP"
  if wants_window; then
    echo "  Carrying on in the Skyhop window."
    code=0; "$python" -I "$ROOT/setup/window.py" "$@" || code=$?
    case $code in
      0) return 0 ;;
      1) echo "  Setup didn't finish. Start Skyhop again to retry."; exit 1 ;;
      130) echo "  Setup was stopped. Start Skyhop again to carry on."; exit 130 ;;
    esac
  fi
  "$python" -I "$ROOT/setup/setup.py" "$@" || exit $?
}
