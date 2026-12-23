#!/bin/bash
# sandbox-reenroll.sh : bring Darkbloom Sandbox back when its key stopped working.
# On some Macs every restart breaks Sandbox's App Attest key (app_attest_key_unusable; seen 2026-12).
# Restarting the agent doesn't help; re-running setup does. This runs setup with the slot counts
# and work disk Sandbox already has (so nothing changes but the enrollment), shows the code to
# approve, then waits until Sandbox says ready. Never removes or uninstalls anything.
#   Run on the Studio:  ~/darkbloom-dash/backend/sandbox-reenroll.sh   (--force: run even if not broken)
set -u
# Only on a Mac where the dashboard may act (settings.py, addons.control), also when run by hand.
if [ "$(/usr/bin/python3 "$(dirname "$0")/settings.py" get addons.control 2>/dev/null)" != true ]; then
  echo "sandbox-reenroll.sh: control is off on this Mac: it's only watched. Nothing was changed." >&2; exit 4
fi
DB=${DARKBLOOM:-darkbloom}
export PATH="$HOME/.darkbloom/bin:$HOME/.local/bin:/opt/homebrew/bin:$PATH"
ENROLL_LOG=${ENROLL_LOG:-$HOME/DarkbloomSandbox/agent/enroll.log}
SETUP_LOG=${SETUP_LOG:-$HOME/darkbloom-dash/sandbox-reenroll.log}
WAIT_CODE=${WAIT_CODE:-600}      # seconds to wait for the code
WAIT_READY=${WAIT_READY:-900}    # seconds to wait for approval + ready
STEP=${STEP:-5}
nap() { /bin/sleep "$STEP"; }

status=$("$DB" sandbox status 2>&1)
first=$(printf '%s\n' "$status" | head -1)
if ! printf '%s' "$status" | grep -qiE "app_attest|App Attest|enroll" && [ "${1:-}" != --force ]; then
    echo "Sandbox doesn't need re-enrolling: $first"
    echo "(Run with --force to re-enroll anyway.)"
    exit 0
fi
if pgrep -qf "sandbox setup" 2>/dev/null; then
    echo "A Sandbox setup is already running; look for the code in $ENROLL_LOG."
    exit 1
fi

# Keep the current slots and disk. "Work disk: /Volumes/Sandbox SSD: online, ...; slots: Linux 1, macOS 2"
line=$(printf '%s\n' "$status" | grep -m1 "Work disk:")
linux=$(printf '%s' "$line" | sed -n 's/.*slots:.*Linux \([0-9][0-9]*\).*/\1/p')
macos=$(printf '%s' "$line" | sed -n 's/.*slots:.*macOS \([0-9][0-9]*\).*/\1/p')
disk=$(printf '%s' "$line" | sed -n 's/^ *Work disk: \(.*\): [a-z]*, .*/\1/p')
if [ -z "$linux" ] || [ -z "$macos" ] || [ -z "$disk" ]; then
    echo "Couldn't read the current slots and disk from darkbloom sandbox status:"
    printf '  %s\n' "$line"
    echo "Run it by hand: darkbloom sandbox setup --yes --no-browser --linux-slots N --macos-slots N --disk <volume>"
    exit 1
fi

echo "Sandbox: $first"
echo "Re-enrolling with the current setup: Linux $linux, macOS $macos, disk $disk (images and storage kept)."
start=$(date +%s)
nohup "$DB" sandbox setup --yes --no-browser --linux-slots "$linux" --macos-slots "$macos" \
    --disk "$disk" > "$SETUP_LOG" 2>&1 &
pid=$!

code=""
while [ $(( $(date +%s) - start )) -lt "$WAIT_CODE" ]; do
    if [ -f "$ENROLL_LOG" ] && [ "$(stat -f %m "$ENROLL_LOG")" -ge "$start" ]; then
        code=$(sed -n 's/.*enter the code \([A-Z0-9-]*\).*/\1/p' "$ENROLL_LOG" | tail -1)
        [ -n "$code" ] && break
    fi
    kill -0 "$pid" 2>/dev/null || break
    nap
done
if [ -z "$code" ]; then
    echo "No code yet after $(( $(date +%s) - start )) s. Setup's output is in $SETUP_LOG:"
    tail -5 "$SETUP_LOG" | grep -viE "token|secret"
    exit 1
fi
echo
echo "  Approve this Mac: https://api-sandbox.darkbloom.dev/device?code=$code"
echo "  (or open https://api-sandbox.darkbloom.dev/device and enter $code)"
echo
echo "Waiting for the approval..."

while [ $(( $(date +%s) - start )) -lt "$WAIT_READY" ]; do
    kill -0 "$pid" 2>/dev/null || break
    nap
done
now=$("$DB" sandbox status 2>&1)
printf '%s\n' "$now" | grep -viE "token|secret" | head -6
if printf '%s' "$now" | head -1 | grep -q ": ready"; then
    echo "Done: Sandbox is ready. New host: $(printf '%s\n' "$now" | sed -n 's/^ *Host: //p')"
    exit 0
fi
echo "Not ready yet. If you haven't approved, use the link above; setup's output is in $SETUP_LOG."
exit 1
