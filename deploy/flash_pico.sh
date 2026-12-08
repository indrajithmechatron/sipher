#!/bin/bash
# Flash the repo's pico_main.py onto the Pico 2 W (via mpremote on the Pi).
#
# Version-checked: the flashed FW_VERSION is recorded in
# ~/.local/share/sipher/pico_main.flashed and the flash is skipped when the
# Pico already runs that version, so this is safe to run at every boot
# (see systemd/sipher-pico-flash.service) or by hand after a git pull.
#
# The ROS driver owns /dev/sipher-pico; it is paused with SIGSTOP during the
# copy (same user) and always resumed via trap. The previous firmware on the
# Pico is backed up to /tmp/pico_main_backup_<timestamp>.py first.
set -u

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
FW_FILE="$REPO_DIR/software/firmware/pico_main.py"
MARKER_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/sipher"
MARKER="$MARKER_DIR/pico_main.flashed"
MP="$HOME/.local/bin/mpremote"
DEV=/dev/sipher-pico

[ -f "$FW_FILE" ] || { echo "ERROR: firmware not found: $FW_FILE"; exit 1; }
[ -x "$MP" ] || { echo "ERROR: mpremote not found at $MP"; exit 1; }

VERSION=$(grep -o 'FW_VERSION = "[^"]*"' "$FW_FILE" | head -1 | cut -d'"' -f2)
[ -n "$VERSION" ] || { echo "ERROR: could not read FW_VERSION from $FW_FILE"; exit 1; }

if [ -f "$MARKER" ] && [ "$(cat "$MARKER")" = "$VERSION" ]; then
  echo "pico_main $VERSION already flashed - skipping"
  exit 0
fi

# Wait briefly for the driver (boot ordering): pause it if present.
PID=""
for _ in $(seq 1 30); do
  PID=$(pgrep -f 'lib/sipher_ros/driver' | head -1 || true)
  [ -n "$PID" ] && break
  sleep 1
done

resume() {
  if [ -n "${PID:-}" ]; then
    kill -CONT "$PID" 2>/dev/null && echo "driver resumed pid=$PID"
  fi
}
if [ -n "$PID" ]; then
  trap resume EXIT HUP INT TERM
  kill -STOP "$PID" && echo "driver paused pid=$PID"
  sleep 1
else
  echo "driver not running - flashing directly"
fi

BACKUP="/tmp/pico_main_backup_$(date +%Y%m%d-%H%M%S).py"
"$MP" connect "$DEV" cp :pico_main.py "$BACKUP" || echo "WARN: firmware backup copy failed"

echo "flashing $VERSION ..."
"$MP" connect "$DEV" cp "$FW_FILE" :pico_main.py || { echo "ERROR: flash failed"; exit 1; }
"$MP" connect "$DEV" ls :
"$MP" connect "$DEV" reset || true
sleep 4

if [ -n "$PID" ]; then
  kill -CONT "$PID" && echo "driver CONT sent pid=$PID"
  trap - EXIT HUP INT TERM
fi

mkdir -p "$MARKER_DIR"
printf '%s' "$VERSION" > "$MARKER"
echo "flashed $VERSION (previous firmware backed up to $BACKUP)"
