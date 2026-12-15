#!/usr/bin/env bash
# Switch the Shadow Lantern node between live and demo mode.
#
#   lantern_mode.sh demo            score the frame the ground station shows
#   lantern_mode.sh live            score the camera
#   lantern_mode.sh xbee on|off     pretend the IP link is down / restore it
#   lantern_mode.sh status
#
# It edits a settings file that the node programs re-read every loop, so the
# change applies within a second and survives a reboot. No restart needed.
set -euo pipefail
FILE="${LANTERN_ENV_FILE:-/etc/lantern/lantern.env}"
mkdir -p "$(dirname "$FILE")"; touch "$FILE"

set_key() {   # set_key NAME VALUE
  if grep -q "^$1=" "$FILE"; then sed -i "s|^$1=.*|$1=$2|" "$FILE"
  else echo "$1=$2" >> "$FILE"; fi
}

case "${1:-status}" in
  demo|live) set_key LANTERN_MODE "$1" ;;
  xbee)
    case "${2:-}" in
      on)  set_key LANTERN_FORCE_XBEE 1 ;;
      off) set_key LANTERN_FORCE_XBEE 0 ;;
      *)   echo "usage: $0 xbee on|off" >&2; exit 2 ;;
    esac ;;
  status) ;;
  *) echo "usage: $0 demo|live|xbee on|off|status" >&2; exit 2 ;;
esac
echo "$FILE:"; cat "$FILE"
