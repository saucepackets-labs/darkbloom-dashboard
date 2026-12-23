#!/bin/bash
# install.sh: sets up the dashboard on this Mac, for this user. No password, and nothing outside your home folder.
#   ~/darkbloom-dash/install.sh [--name "Studio"] [--kwh 0.15]
# --name is what the dashboard calls this Mac; --kwh is what you pay for a kWh of electricity.
# It starts three background jobs, which only read from Darkbloom:
#   darkbloom-dash       the collector, every 5 minutes
#   darkbloom-nethealth  one reading of Darkbloom's public status a minute
#   darkbloom-server     the dashboard, on http://localhost:8790
# Running it again is safe: it replaces the three jobs and the built pages, and keeps your settings and data.
set -euo pipefail
DIR="${INSTALL_DIR:-$HOME/darkbloom-dash}"
AGENTS="${INSTALL_AGENTS:-$HOME/Library/LaunchAgents}"
LAUNCHCTL="${INSTALL_LAUNCHCTL:-launchctl}"
PY=/usr/bin/python3
die() { echo "install.sh: $*" >&2; exit 1; }

NAME=""; KWH=""
while [ $# -gt 0 ]; do
  case "$1" in
    --name) [ $# -ge 2 ] || die "--name needs a name"; NAME="$2"; shift 2 ;;
    --kwh) [[ "${2:-}" =~ ^[0-9]*\.?[0-9]+$ ]] || die "--kwh needs a number, such as 0.15"; KWH="$2"; shift 2 ;;
    *) die "usage: install.sh [--name \"Studio\"] [--kwh 0.15]" ;;
  esac
done

[ "$(cd "$(dirname "$0")" && pwd -P)" = "$(cd "$DIR" 2>/dev/null && pwd -P)" ] || die "the dashboard has to be in $DIR. Move or clone it there, then run this again. Nothing was installed."
cd "$DIR"
xcode-select -p >/dev/null 2>&1 || die "Apple's Command Line Tools are missing (they bring python3 and git). Run: xcode-select --install, click Install on the Mac's screen, then run this again. Nothing was installed."
export DASH_DIR="$DIR"
[ -n "${INSTALL_SKIP_CHECK:-}" ] || "$PY" doctor.py before || die "fix the lines marked NO above, then run this again. Nothing was installed."
"$PY" backend/settings.py check >/dev/null || die "settings.json needs fixing: run python3 $DIR/backend/settings.py check. Nothing was installed."
if [ ! -e settings.json ]; then
  (umask 077; "$PY" -c 'import json, sys; json.dump({"name": sys.argv[1]} if sys.argv[1] else {}, sys.stdout, indent=2); print()' "$NAME" > settings.json)
elif [ -n "$NAME" ]; then echo "settings.json is already there, so --name was not used. Edit the name in that file."; fi
[ -z "$KWH" ] || "$PY" backend/settings.py goal kwh_rate "$KWH"
WEB="$("$PY" backend/settings.py get web_dir)"
PREFIX="$("$PY" backend/settings.py get service_prefix)"
[[ "$PREFIX" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ ]] || die "service_prefix may only hold letters, digits, dots and dashes"

mkdir -p "$WEB/data" "$WEB/app" "$AGENTS"
chmod 700 "$WEB"                                # pay data: only server.py serves it
rsync -a --checksum --delete --exclude .source frontend/dist/ "$WEB/app/"

for job in darkbloom-dash darkbloom-nethealth darkbloom-server; do
  plist="$AGENTS/$PREFIX.$job.plist"
  sed -e "s|@PREFIX@|$PREFIX|g" -e "s|@DIR@|$DIR|g" -e "s|@HOME@|$HOME|g" "backend/launchd/$job.plist.in" > "$plist.new"
  plutil -lint -s "$plist.new"
  mv "$plist.new" "$plist"
  "$LAUNCHCTL" bootout "gui/$(id -u)/$PREFIX.$job" 2>/dev/null || true
  for try in 1 2 3 4 5; do                      # a job that is still stopping can't be started yet
    "$LAUNCHCTL" bootstrap "gui/$(id -u)" "$plist" 2>"$DIR/install.err" && break
    [ "$try" -lt 5 ] || die "macOS wouldn't start $PREFIX.$job: $(tail -1 "$DIR/install.err"). Most often this user isn't logged in on the Mac's screen. Log in, then run this again."
    sleep 1
  done
done
echo "Installed. The first figures take a minute or two; then run: python3 $DIR/doctor.py"
