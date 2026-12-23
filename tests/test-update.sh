#!/bin/bash
# Tests for update.sh, with a throwaway "GitHub" repo, clone, server and launchctl. Run: bash test-update.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"; T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fails=0
ok() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; sed 's/^/     /' "$T/out"; fails=$((fails + 1)); fi; }
export GIT_CONFIG_GLOBAL="$T/gitconfig" GIT_CONFIG_SYSTEM=/dev/null
git config --global user.name t; git config --global user.email t@example.com
export UPDATE_DIR="$T/live" UPDATE_APP="$T/app" UPDATE_URL="file://$T/up" UPDATE_LAUNCHCTL="$T/launchctl" UPDATE_TRIES=1 UPDATE_SERVICE=dev.example.darkbloom-server UPDATE_PY="${UPDATE_PY:-/usr/bin/python3}"
mkdir "$T/bin"; printf '#!/bin/bash\n[ -e "%s/down" ] && echo 000 || echo 403\n' "$T" > "$T/bin/curl"; chmod +x "$T/bin/curl"; export PATH="$T/bin:$PATH"
printf '#!/bin/bash\necho "$*" >> "%s/restarts"\n' "$T" > "$T/launchctl"; chmod +x "$T/launchctl"; : > "$T/restarts"
W="$T/work"; git init -q -b main "$W"; git init -q --bare -b main "$T/hub.git"
mkdir -p "$W/frontend/src" "$W/frontend/dist/assets" "$W/backend" "$W/tests"; cp "$HERE/../update.sh" "$W/"; cp "$HERE/../frontend/build.sh" "$W/frontend/"
cd "$W"; for f in index.html package.json package-lock.json vite.config.js src/a.jsx; do echo 1 > "frontend/$f"; done
echo page1 > frontend/dist/index.html; printf '/data.json\n/switch.lock\n' > .gitignore
echo 'import sys; sys.exit(0)' > backend/server.py; echo 'exit 0' > backend/collect.sh
printf 'import os, unittest\nclass T(unittest.TestCase):\n    def test(self): self.assertNotIn("live", os.path.expanduser("~"))\n' > tests/test_a.py
push() { bash frontend/build.sh hash > frontend/dist/.source; git add -A; git commit -qm "$1"; git push -q "$T/hub.git" main; }
push one; git clone -q "$T/hub.git" "$T/live"; echo live > "$T/live/data.json"
run() { bash "$T/live/update.sh" "$@" > "$T/out" 2>&1; rc=$?; }
at() { git -C "$T/live" log -1 --format=%s; }

run; ok "up to date does nothing" '[ $rc = 0 ] && grep -q "Up to date" "$T/out" && [ ! -s "$T/restarts" ]'
echo page2 > frontend/dist/index.html; push two
run --check; ok "--check only reports" '[ $rc = 0 ] && grep -q two "$T/out" && [ "$(at)" = one ]'
run; ok "installs a new version" '[ $rc = 0 ] && [ "$(at)" = two ] && [ "$(cat "$T/app/index.html")" = page2 ]'
ok "restarts only the dashboard's server" '[ "$(cat "$T/restarts")" = "kickstart -k gui/$(id -u)/dev.example.darkbloom-server" ]'
ok "keeps live data" '[ "$(cat "$T/live/data.json")" = live ]'
run --rollback; ok "--rollback goes back" '[ $rc = 0 ] && [ "$(at)" = one ] && [ "$(cat "$T/app/index.html")" = page1 ]'
run; ok "can update again after a rollback" '[ $rc = 0 ] && [ "$(at)" = two ]'
echo x >> "$T/live/backend/server.py"; run; ok "refuses files edited on the Studio" '[ $rc = 1 ] && grep -q "edited here" "$T/out"'; git -C "$T/live" checkout -q backend/server.py
cp tests/test_a.py "$T/a"; sed -i '' 's/assertNotIn/assertIn/' tests/test_a.py; push badtest
run; ok "failing tests change nothing" '[ $rc = 1 ] && [ "$(at)" = two ] && grep -q "tests failed" "$T/out"'
cp "$T/a" tests/test_a.py; echo 2 > frontend/src/a.jsx; git add -A; git commit -qm stale; git push -q "$T/hub.git" main
run; ok "refuses pages not rebuilt" '[ $rc = 1 ] && [ "$(at)" = two ] && grep -q "built pages" "$T/out"'
echo 'exit 3' > backend/collect.sh; echo page3 > frontend/dist/index.html; push badcollector
run; ok "an unhealthy version is put back" '[ $rc = 1 ] && [ "$(at)" = two ] && [ "$(cat "$T/app/index.html")" = page2 ]'
echo 'exit 0' > backend/collect.sh; mkdir -p backend/launchd; echo p > backend/launchd/x.plist.in; push good
touch "$T/down"; run; ok "a server that is down is reported" '[ $rc = 1 ] && [ "$(at)" = two ]'; rm "$T/down"
run; ok "mentions a changed plist" '[ $rc = 0 ] && [ "$(at)" = good ] && grep -q "background job changed" "$T/out"'
mkdir "$T/live/.git/dash-update.lock"; run; ok "one update at a time" '[ $rc = 1 ] && grep -q "another update" "$T/out"'; rmdir "$T/live/.git/dash-update.lock"
echo page4 > frontend/dist/index.html; push cutoff
printf '#!/bin/bash\n[ -e "%s/kill" ] && { rm "%s/kill"; kill -9 $PPID; exit 0; }\necho "$*" >> "%s/restarts"\n' "$T" "$T" "$T" > "$T/launchctl"
touch "$T/kill"; run; ok "a killed update leaves a note" '[ $rc != 0 ] && [ -s "$T/live/.git/dash-pending" ]'
run --check; ok "--check mentions the cut-off update" 'grep -q "was cut off" "$T/out"'
: > "$T/restarts"; run; ok "the next run finishes it" '[ $rc = 0 ] && [ "$(at)" = cutoff ] && grep -q "Finishing it" "$T/out" && [ -s "$T/restarts" ] && [ ! -e "$T/live/.git/dash-pending" ]'
run --rollback; ok "and it can be rolled back" '[ $rc = 0 ] && [ "$(at)" = good ]'
run; touch "$T/kill"; echo 'exit 3' > backend/collect.sh; push cutoffbad; run; run
ok "a cut-off unhealthy version is put back" '[ $rc = 1 ] && [ "$(at)" = cutoff ] && [ ! -e "$T/live/.git/dash-pending" ]'
echo $$ > "$T/live/switch.lock"; run; ok "waits for a model that is loading" '[ $rc = 1 ] && grep -q "model is loading" "$T/out"'; rm "$T/live/switch.lock"
ok "leaves no lock or test copy" '[ ! -e "$T/live/.git/dash-update.lock" ] && [ "$(git -C "$T/live" worktree list | wc -l)" -eq 1 ]'
[ "$fails" = 0 ] && echo "all ok" || { echo "$fails failed"; exit 1; }
