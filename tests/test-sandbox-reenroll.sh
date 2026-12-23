#!/bin/bash
# Tests for sandbox-reenroll.sh with a fake darkbloom CLI. Run: bash test-sandbox-reenroll.sh
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
export DASH_SETTINGS="$HERE/fixtures/settings.json"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail=0
cat > "$T/darkbloom" <<'F'
#!/bin/bash
case "$2" in
status)
  case "$(cat "$FAKE/state")" in
    broken) echo "Darkbloom Sandbox 1.3.14: error"
            echo "  This Mac's App Attest key stopped working (app_attest_key_unusable), so it gets no jobs" ;;
    *)      echo "Darkbloom Sandbox 1.3.14: ready" ;;
  esac
  echo "  Work disk: /Volumes/Sandbox SSD: online, 1776 GiB free; slots: Linux 1, macOS 2"
  [ "$(cat "$FAKE/state")" = ready ] && echo "  Host: new-host-id" || echo "  Host: old-host-id" ;;
setup)
  echo "$*" > "$FAKE/setup-args"
  [ -f "$FAKE/nocode" ] && { /bin/sleep 1; exit 1; }
  /bin/sleep 1
  echo "To enroll this Mac, open https://api-sandbox.darkbloom.dev/device and enter the code ABCD-EFGH" > "$FAKE/enroll.log"
  /bin/sleep 1; echo ready > "$FAKE/state" ;;
esac
F
chmod +x "$T/darkbloom"
run() { FAKE="$T" DARKBLOOM="$T/darkbloom" ENROLL_LOG="$T/enroll.log" SETUP_LOG="$T/setup.log" \
        STEP=0.2 WAIT_CODE=10 WAIT_READY=10 bash "$HERE/../backend/sandbox-reenroll.sh" "$@" > "$T/out" 2>&1; echo $?; }
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got '$2' want '$3'"; cat "$T/out"; fail=1; fi; }
reset() { rm -f "$T/setup-args" "$T/enroll.log" "$T/nocode"; echo "$1" > "$T/state"; }

reset ready; rc=$(run)
check "healthy: does nothing" "$rc" 0
check "healthy: no setup run" "$([ -f "$T/setup-args" ] && echo y || echo n)" n

reset broken; rc=$(run)
check "broken: ends ready" "$rc" 0
check "keeps the current slots and disk" "$(cat "$T/setup-args")" "sandbox setup --yes --no-browser --linux-slots 1 --macos-slots 2 --disk /Volumes/Sandbox SSD"
grep -q "device?code=ABCD-EFGH" "$T/out"; check "shows the approval link with the code" $? 0
grep -q "New host: new-host-id" "$T/out"; check "reports the new host" $? 0

reset broken; echo "enter the code OLDC-ODE1" > "$T/enroll.log"; touch -t 202001010000 "$T/enroll.log"; touch "$T/nocode"; rc=$(run)
check "old code is never shown" "$(grep -c OLDC "$T/out")" 0
check "no code: fails" "$rc" 1

reset ready; rc=$(run --force)
check "--force re-enrolls anyway" "$([ -f "$T/setup-args" ] && echo y || echo n)" y
reset broken; rc=$(DASH_SETTINGS=/nonexistent run)
check "refuses on a Mac that is only watched" "$rc" 4
check "and runs no setup" "$([ -f "$T/setup-args" ] && echo y || echo n)" n
exit $fail
