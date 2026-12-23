#!/bin/bash
# update.sh: run on the dashboard's Mac to bring the dashboard up to date from GitHub.
#   ~/darkbloom-dash/update.sh              install the newest version on main
#   ~/darkbloom-dash/update.sh --check      only say whether there is one
#   ~/darkbloom-dash/update.sh --rollback   go back to the version before the last update
# ~/darkbloom-dash is a clone of the dashboard's GitHub repo, with the
# live data beside the code (git ignores it). A new version is tested in a separate copy first, with
# its own empty home folder so tests can't touch live data. If the dashboard isn't healthy after the
# switch, the old version is put back. Only the dashboard's server restarts: never Darkbloom or
# Sandbox. LaunchAgent jobs aren't reinstalled; it says so when one changed.
set -uo pipefail
DIR="${UPDATE_DIR:-$HOME/darkbloom-dash}"
PY="${UPDATE_PY:-/usr/bin/python3}"
setting() { "$PY" "$DIR/backend/settings.py" get "$1"; }     # this Mac's settings.json, or the default
APP="${UPDATE_APP:-$(setting web_dir)/app}"
SERVICE="${UPDATE_SERVICE:-$(setting service_prefix).darkbloom-server}"
URL="${UPDATE_URL:-http://127.0.0.1:8790/}"
LAUNCHCTL="${UPDATE_LAUNCHCTL:-launchctl}"
TRIES="${UPDATE_TRIES:-20}"
GUI="gui/$(id -u)"
TMP=""; LOCK=""; PENDING="$DIR/.git/dash-pending"

say() { echo "$*"; }
die() { echo "update.sh: $*" >&2; exit 1; }
cleanup() {
  [ -n "$TMP" ] && { git -C "$DIR" worktree remove --force "$TMP/new" 2>/dev/null; rm -rf "$TMP"; }
  [ -n "$LOCK" ] && rm -rf "$LOCK"
}
short() { git -C "$DIR" log -1 --format='%h %s' "$1"; }

# Built pages must come from the page source in the same version.
pages_current() { [ "$(cat "$1/frontend/dist/.source" 2>/dev/null)" = "$(bash "$1/frontend/build.sh" hash)" ]; }

run_tests() {   # <copy>: every test, away from the live files
  mkdir -p "$TMP/home"
  (cd "$1" && env -u DASH_DIR HOME="$TMP/home" "$PY" -m unittest discover -s tests -p 'test_*.py') >"$TMP/tests.log" 2>&1 && return 0
  tail -30 "$TMP/tests.log" >&2; return 1
}

activate() {   # put the checked-out version's pages live and restart the dashboard's server
  mkdir -p "$APP" && rsync -a --checksum --delete --exclude .source "$DIR/frontend/dist/" "$APP/" || return 1
  "$LAUNCHCTL" kickstart -k "$GUI/$SERVICE" || return 1
}

healthy() {
  local i code
  for ((i = 0; i < TRIES; i++)); do
    # 403 is the server refusing a visitor without a Tailscale login: it's up.
    code=$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$URL")
    case "$code" in 200|403) break ;; esac
    sleep 1
  done
  case "${code:-}" in 200|403) ;; *) say "The dashboard's server isn't answering (HTTP ${code:-none})."; return 1 ;; esac
  "$PY" "$DIR/backend/server.py" status >/dev/null || { say "The live status check failed."; return 1; }
  /bin/bash "$DIR/backend/collect.sh" || { say "The collector failed."; return 1; }
}

take_lock() {   # one update at a time; a lock whose update was killed is taken over
  local l="$DIR/.git/dash-update.lock" pid
  if ! mkdir "$l" 2>/dev/null; then
    pid=$(cat "$l/pid" 2>/dev/null)
    [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null || die "another update is running (or was cut off: rm -r $l)"
  fi
  echo $$ > "$l/pid"; LOCK="$l"; trap cleanup EXIT
  # test copies left by a killed update
  git -C "$DIR" worktree list --porcelain | sed -n 's/^worktree //p' | grep '/tmp\.[^/]*/new$' | while IFS= read -r w; do
    git -C "$DIR" worktree remove --force "$w" 2>/dev/null && rm -rf "$(dirname "$w")"
  done
}

# dash-pending holds the version to go back to while a switch is under way. If it's still there at
# the start, the last update was cut off (audit, 2026-12-23: it then said "Up to date").
finish_cut_off() {
  local old; old=$(cat "$PENDING" 2>/dev/null) && [ -n "$old" ] || return 0
  say "The last update was cut off. Finishing it: $(short HEAD)"
  git -C "$DIR" reset -q --hard HEAD || die "couldn't restore the files of $(short HEAD)"
  go_live "$old"
}

switch_to() {   # <commit>: go live on it, or put the current version back
  local old; old=$(git -C "$DIR" rev-parse HEAD)
  trap '' HUP PIPE        # a dropped SSH connection mustn't stop it half-way
  echo "$old" > "$PENDING" || die "couldn't note the version to go back to; nothing changed"
  git -C "$DIR" reset -q --hard "$1" || die "couldn't switch versions; still on $(short HEAD)"
  go_live "$old"
}

go_live() {   # <version to go back to>: pages, server and checks for the checked-out version
  local old="$1"
  if activate && healthy; then
    [ "$old" = "$(git -C "$DIR" rev-parse HEAD)" ] || echo "$old" > "$DIR/.git/dash-previous"
    rm -f "$PENDING"
    say "Live: $(short HEAD)"
    git -C "$DIR" diff --quiet "$old" HEAD -- '*.plist' '*.plist.in' || say "A background job changed: run $DIR/install.sh to put it in place." 
    return 0
  fi
  say "Putting the old version back."
  git -C "$DIR" reset -q --hard "$old" && activate && healthy || die "the old version isn't healthy either: look at $DIR/server.err and collect.err"
  rm -f "$PENDING"
  die "update failed; back on $(short HEAD)"
}

main() {
  local new prev
  case "${1:-}" in ""|--check|--rollback) ;; *) die "usage: update.sh [--check|--rollback]" ;; esac
  git -C "$DIR" rev-parse --git-dir >/dev/null 2>&1 || die "$DIR isn't a git clone"
  take_lock
  if [ "${1:-}" != --check ]; then
    # restarting the server would lose the result of a model load it started
    [ -f "$DIR/switch.lock" ] && kill -0 "$(cat "$DIR/switch.lock")" 2>/dev/null && die "a model is loading; try again when it's done. Nothing changed."
    finish_cut_off
  elif [ -s "$PENDING" ]; then say "The last update was cut off; run update.sh to finish it."; fi
  if [ "${1:-}" != --check ] && [ -n "$(git -C "$DIR" status --porcelain --untracked-files=no)" ]; then
    git -C "$DIR" status --short --untracked-files=no >&2
    die "these files were edited here, outside the repo. Commit them to the repo or undo them first; nothing changed."
  fi
  if [ "${1:-}" = --rollback ]; then
    prev=$(cat "$DIR/.git/dash-previous" 2>/dev/null) || die "no earlier version recorded"
    say "Going back to: $(short "$prev")"; switch_to "$prev"; return
  fi
  git -C "$DIR" fetch -q origin main || die "couldn't fetch the new version (no network, or this Mac has no access to the repository); nothing changed"
  new=$(git -C "$DIR" rev-parse origin/main)
  [ "$new" = "$(git -C "$DIR" rev-parse HEAD)" ] && { say "Up to date: $(short HEAD)"; return; }
  git -C "$DIR" merge-base --is-ancestor HEAD "$new" || die "the code here has commits that are not on main (see \"Your own changes\" in README.md); nothing changed"
  say "New on GitHub:"; git -C "$DIR" log --format='  %h %s' "HEAD..$new"
  [ "${1:-}" = --check ] && return
  TMP=$(mktemp -d) || die "no temp folder"
  git -C "$DIR" worktree add -q --detach "$TMP/new" "$new" || die "couldn't make a copy to test"
  pages_current "$TMP/new" || die "the built pages don't match their source: run frontend/build.sh, commit and push; nothing changed"
  say "Testing it..."
  run_tests "$TMP/new" || die "tests failed; nothing changed"
  switch_to "$new"
}
main "$@"; exit    # read in full before running: the update may replace this file
