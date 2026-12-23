#!/bin/bash
# uninstall.sh: stops the dashboard's three background jobs and removes them from macOS.
# Your settings, history and this folder stay. To remove those too, delete the folder yourself afterwards.
# Darkbloom and its Sandbox are not touched.
set -euo pipefail
DIR="${INSTALL_DIR:-$HOME/darkbloom-dash}"
AGENTS="${INSTALL_AGENTS:-$HOME/Library/LaunchAgents}"
LAUNCHCTL="${INSTALL_LAUNCHCTL:-launchctl}"
PREFIX="$(DASH_DIR="$DIR" /usr/bin/python3 "$DIR/backend/settings.py" get service_prefix)"
[[ "$PREFIX" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ ]] || { echo "uninstall.sh: service_prefix in settings.json isn't usable; nothing removed" >&2; exit 1; }
for job in darkbloom-server darkbloom-nethealth darkbloom-dash; do
  "$LAUNCHCTL" bootout "gui/$(id -u)/$PREFIX.$job" 2>/dev/null || true
  rm -f "${AGENTS:?}/${PREFIX:?}.${job:?}.plist"
done
echo "Removed the background jobs. Your settings and history are still in $DIR."
