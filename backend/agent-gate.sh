#!/bin/bash
# agent-gate.sh — the only thing a helper agent's SSH key can run on the Mac Studio
# (forced command in ~/.ssh/authorized_keys). The agent sends one of the commands
# below as its SSH command; anything else is refused and logged.
#
# Read-only:   status | doctor | logs [minutes] | models | version | update-check
#              dashboard (the collector's summary, no job list) | audit | watchdog
#              patterns [days] (demand patterns: busy hours, surges, 30- vs 60-min wait test)
#              unpaid (jobs Darkbloom hasn't paid, kept 30 days, with any paid late)
#              quiet <minutes> [reason] | quiet off | quiet  (owner using the Studio: unpaid = expected)
#              day [YYYY-MM-DD]  (one day's replay, last 14 days)
#              goals | goals set <studio_price|second_mac_price|watts|kwh_rate> <number>
#              checks (the dashboard's live verdict: every check rerun now on fresh status)
#              changes [n] (the change log: updates, restarts, Sandbox and Darkbloom outages,
#                and each update's end-to-end check)   writes (SSD writes per day)
# Actions:     restart [code] | switch <model> [<model>] [code]
#   restart: at most once per 6 hours (the watchdog's restarts count), or any time with
#   an owner code.
#   switch: the agent must have the owner's yes in chat first (its rules; the gate can't
#   see the chat). The gate limits it: models from MODELS only; one model, or Gemma plus
#   one (Gemma loads first); at most SWITCH_MAX switches in any 24 hours and at least
#   SWITCH_GAP_MIN minutes apart. Going back to Gemma alone, or reloading the models already
#   chosen, is always allowed and doesn't count. An owner code (made on the Studio with `~/darkbloom-dash/backend/agent-gate.sh approve`,
#   works once) lifts both limits.
#   If the new model doesn't load, the gate goes back to the models chosen before (and reports failure).
#
# Never exposes ~/.darkbloom/auth_token or ~/.config/darkbloom/provider.toml.

B="${DARKBLOOM:-$HOME/.darkbloom/bin/darkbloom}"
DIR="$HOME/darkbloom-dash"
CODE="$(cd "$(dirname "$0")" && pwd)"
LOAD="${LOAD_MODELS:-$CODE/load-models.sh}"      # tests put a stand-in here
LOG="$DIR/agent-gate.log"
CODES="$DIR/agent-approvals"   # one pending code per line, made by the owner
# The models downloaded on the Studio (collect.py saves models.json every run; 2026-12-09);
# none until the first save, or if the file is garbled.
MODELS=$(jq -r 'if (.models | type) == "array" and (.models | length) > 0
                   and all(.models[]; type == "string" and test("^[A-Za-z0-9][A-Za-z0-9._/-]*$"))
                then .models | join(" ") else empty end' "$DIR/models.json" 2>/dev/null)
SWITCH_MAX=4          # switches allowed in any 24 hours (going back to Gemma alone is free)
SWITCH_GAP_MIN=60     # minimum minutes between switches
SWITCHES="$DIR/agent-switches.log"   # one unix time per counted switch

# Clicks on the dashboard's Control card come through here too (server.py sets
# GATE_CALLER=dashboard); they're tagged so they don't count as the helper agent's visits.
log() { echo "$(date '+%F %T') ${GATE_CALLER:+[$GATE_CALLER] }$*" >> "$LOG"; }
refuse() { log "refused: ${SSH_ORIGINAL_COMMAND:0:120} ($1)"; echo "refused: $1" >&2; exit 1; }

# The owner runs this locally (not over the agent's key) to make an approval code.
if [ "$1" = approve ] && [ -z "${SSH_ORIGINAL_COMMAND:-}" ]; then
  code="APPROVED-$(LC_ALL=C tr -dc 0-9 </dev/urandom | head -c 4)"
  echo "$code" >> "$CODES"; chmod 600 "$CODES"
  echo "$code  (send this to the agent; it works once, for one restart or switch)"
  exit 0
fi

read -r -a a <<< "${SSH_ORIGINAL_COMMAND:-}"
cmd="${a[0]:-}"

# The models the owner chose to serve (Darkbloom's enabled list), one per line; nothing when it
# can't be read. Reloads put back exactly these (handover from BloomGauge, 2026-12-09).
held_now() {
  "$B" status 2>/dev/null | sed -n 's/^Enabled model filter: //p' | tr ',' '\n' | tr -d ' ' \
    | grep -E '^[A-Za-z0-9][A-Za-z0-9._/-]*$' | grep -vx -e none -e auto-select
}

# A Sandbox job (or Darkbloom's hold for one): models are unloaded on purpose, so no restart or switch.
sandbox_busy() {
  "$B" status 2>/dev/null | grep -qE '^Not serving: held by add-on io\.darkbloom\.sandbox|^Sandboxes: .*([1-9][0-9]* jobs? running|running [1-9][0-9]* jobs?)'
}

use_code() {  # use_code <code>: true if it's a pending approval code; consumes it
  local c="$1"
  [[ "$c" =~ ^APPROVED-[0-9]{4}$ ]] && [ -f "$CODES" ] && grep -qx "$c" "$CODES" || return 1
  grep -vx "$c" "$CODES" > "$CODES.tmp"; mv "$CODES.tmp" "$CODES"; chmod 600 "$CODES"
}

# A Mac that's only watched (settings.py, addons.control) never restarts or switches from here.
if [[ "$cmd" == restart || "$cmd" == switch ]] && [ "$(/usr/bin/python3 "$CODE/settings.py" get addons.control 2>/dev/null)" != true ]; then
  refuse "control is off on this Mac: it's only watched"
fi
# While BloomGauge manages Darkbloom, only it restarts or switches models.
if [[ "$cmd" == restart || "$cmd" == switch ]] && [ "$(tr -d '[:space:]' 2>/dev/null < "$DIR/manager")" = bloomgauge ]; then
  refuse "BloomGauge manages Darkbloom now; ask the owner to restart or switch from BloomGauge"
fi
case "$cmd" in
  status)       log "status"; "$B" status 2>&1 ;;
  doctor)       log "doctor"; "$B" doctor 2>&1 ;;
  logs)         m="${a[1]:-30}"; [[ "$m" =~ ^[0-9]{1,3}$ ]] || refuse "minutes must be a number"
                log "logs $m"; "$B" logs --last "${m}m" 2>&1 | grep -viE "token|bearer|secret" | tail -n 300 ;;
  models)       log "models"; "$B" models list 2>&1 ;;
  version)      "$B" --version 2>&1 ;;
  update-check) log "update-check"; "$B" update --check-only 2>&1 ;;
  bloomgauge)   # read-only: what BloomGauge (the app managing Darkbloom) is doing and why
                log "bloomgauge"
                BG="$HOME/Library/Application Support/Bloom Dashboard Beta"; APP="/Applications/BloomGauge Beta.app"
                [ -d "$BG" ] || refuse "BloomGauge isn't installed on this Mac"
                q() { sqlite3 -readonly -json "$BG/history.sqlite3" "$1" 2>/dev/null || echo '[]'; }
                jq -n --arg running "$(pgrep -q -f BloomDashboardBeta && echo yes || echo no)" \
                   --arg version "$(defaults read "$APP/Contents/Info.plist" CFBundleShortVersionString 2>/dev/null)" \
                   --arg handover "$(tr -d '[:space:]' 2>/dev/null < "$DIR/manager")" \
                   --argjson mode "$(q "select at, choice from manager_mode_minutes order by at desc limit 1")" \
                   --argjson decisions "$(q "select updated as t, mode, model, target, phase, code, reason from optimizer_decisions order by updated desc limit 5")" \
                   --arg events "$(grep -v -E 'sense\.model|request\.watch' "$BG/logs/events.log" 2>/dev/null | tail -n 25)" '
                  {app_running: ($running == "yes"), version: $version,
                   manages_darkbloom: ($handover == "bloomgauge"),
                   mode: (($mode[0].choice // null) | if . == "best" then "Manager (Recommended)" elif . == "manual" then "Manual" else . end),
                   recent_decisions: ($decisions | map(.t |= (floor | strflocaltime("%Y-%m-%d %H:%M")))),
                   recent_events: ($events | split("\n") | map(select(length > 0)))}' ;;
  dashboard)    log "dashboard"
                # Summarize the job list (not sent itself) into earnings windows by model.
                jq --argjson now "$(date +%s)" '
                  def win($s): [.jobs[] | select(.[0] >= $now - $s)] as $j
                    | {usd: (([$j[][2]] | add // 0) / 1e6), jobs: ($j | length),
                       by_model: ($j | group_by(.[1]) | map({key: .[0][1], value: {usd: ((map(.[2]) | add) / 1e6), jobs: length}}) | from_entries)};
                  . + {earned: {last_hour: win(3600), last_6h: win(21600), last_24h: win(86400), last_7d: win(604800)}}
                  | del(.jobs) | .status = (.status[-6:])
                  | if .insights then .insights.days = (.insights.days[-1:]) | .insights.events = (.insights.events[-10:]) else . end' "$DIR/data.json" ;;
  day)          # day [YYYY-MM-DD] — one day's replay: pay per hour by model, unpaid, models loaded, events
                dd="${a[1]:-$(date +%Y-%m-%d)}"; [[ "$dd" =~ ^20[0-9]{2}-[01][0-9]-[0-3][0-9]$ ]] || refuse "date must be YYYY-MM-DD"
                jq --arg d "$dd" '(.days[] | select(.day == $d)) as $x
                  | $x + {events: [.events[] | select((.t | strflocaltime("%Y-%m-%d")) == $d) | {at: (.t | strflocaltime("%H:%M")), kind}]}
                  // {error: "no data for that day (last 14 days only)"}' "$DIR/insights.json" ;;
  audit)        jq . "$DIR/audit.json" ;;
  checks)       # the same verdict as the dashboard's pill (server.py reruns the advisor on fresh status)
                log "checks"
                python3 "$CODE/server.py" status 2>/dev/null \
                  | jq '{at: (.at | strflocaltime("%H:%M:%S")), pill, problems, now,
                         checks: [.why.checks[] | {id, level, label, detail, fix}]}' ;;
  changes)      # changes [n]: the newest n change-log events (default 20), oldest first
                n="${a[1]:-20}"; [[ "$n" =~ ^[0-9]{1,3}$ ]] || refuse "n must be a number"; log "changes $n"
                tail -n "$n" "$DIR/changes.jsonl" | jq -c '{when: (.t | strflocaltime("%Y-%m-%d %H:%M")), kind, from, to, detail}'
                echo "update checks:"
                jq -c '.[-6:][] | {when: (.t | strflocaltime("%Y-%m-%d %H:%M")), kind, to, status,
                       broken: [(.links // {}) | to_entries[] | select(.value.ok == false) | .value.why]}' "$DIR/release-checks.json" 2>/dev/null ;;
  writes)       # SSD writes per day: internal SSD, Cache SSD, Darkbloom, Sandbox add-on (diskwrites.py)
                log "writes"; jq '.disk_writes | del(.latest)' "$DIR/data.json" ;;
  quiet)        # quiet <minutes> [reason] | quiet off | quiet  — the owner using this Mac's models:
                # unpaid jobs in the window count as expected, not a warning. Max 24 h.
                Q="$DIR/quiet.json"; [ -s "$Q" ] || echo '[]' > "$Q"; nowq=$(date +%s)
                if [ "${a[1]:-}" = off ]; then
                  jq --argjson n "$nowq" 'map(if .to > $n then .to = $n else . end)' "$Q" > "$Q.tmp" && mv "$Q.tmp" "$Q"; log "quiet off"
                elif [ -n "${a[1]:-}" ]; then
                  [[ "${a[1]}" =~ ^[0-9]{1,4}$ ]] && [ "${a[1]}" -ge 1 ] && [ "${a[1]}" -le 1440 ] || refuse "minutes must be 1-1440"
                  reason=$(printf '%s ' "${a[@]:2}" | tr -cd '[:alnum:] ._,-' | cut -c1-80)
                  jq --argjson f "$nowq" --argjson t $((nowq + ${a[1]} * 60)) --arg r "${reason:-own use}" \
                    '(. + [{from: $f, to: $t, reason: $r}]) | map(select(.to > $f - 7 * 86400))' "$Q" > "$Q.tmp" && mv "$Q.tmp" "$Q"
                  log "quiet ${a[1]} min (${reason:-own use})"
                fi
                jq --argjson n "$nowq" '{active: [.[] | select(.to > $n) | {reason, until: (.to | strflocaltime("%Y-%m-%d %H:%M"))}]}' "$Q" ;;
  unpaid)       # summary plus the jobs still unpaid (for reporting to Darkbloom)
                jq '{total: length, still_unpaid: (map(select(.paid_late_at == null)) | length),
                     unexplained: (map(select(.paid_late_at == null and .expected == null)) | length),
                     paid_late: (map(select(.paid_late_at != null)) | length),
                     jobs: [.[] | select(.paid_late_at == null) | {id, model, completed: (.completed_at | strflocaltime("%Y-%m-%d %H:%M:%S %Z")), input_tokens, output_tokens, expected}]}' "$DIR/unpaid-jobs.json" ;;
  goals)        # goals | goals set <studio_price|second_mac_price|watts|kwh_rate> <number>
                if [ "${a[1]:-}" = set ]; then
                  k="${a[2]:-}"; v="${a[3]:-}"
                  [[ " studio_price second_mac_price watts kwh_rate " == *" $k "* ]] || refuse "unknown goal $k"
                  [[ "$v" =~ ^[0-9]{1,6}(\.[0-9]{1,4})?$ ]] || refuse "value must be a plain number"
                  # prices and watts must be more than 0 (a Studio price of 0 used to stop every
                  # dashboard page; QA 2026-11-12); only the electricity rate may be 0
                  [ "$k" = kwh_rate ] || awk -v v="$v" 'BEGIN { exit !(v > 0) }' || refuse "$k must be more than 0"
                  jq --arg k "$k" --argjson v "$v" '.[$k] = $v' "$DIR/goals.json" > "$DIR/goals.json.tmp" && mv "$DIR/goals.json.tmp" "$DIR/goals.json"
                  log "goals set $k $v"
                fi
                jq . "$DIR/goals.json" ;;
  patterns)     d="${a[1]:-7}"; [[ "$d" =~ ^[0-9]{1,2}$ ]] || refuse "days must be a number"
                log "patterns $d"; "$CODE/demand-patterns.sh" "$d" ;;
  watchdog)     tail -n 20 "$DIR/watchdog.log" "$DIR/repair.log" "$DIR/switcher.out" 2>/dev/null ;;
  restart)
    sandbox_busy && refuse "a Sandbox job is running; Darkbloom paused models on purpose"
    # Read the chosen models first: without them a restart could load whatever Darkbloom likes.
    held=(); while IFS= read -r m; do held+=("$m"); done < <(held_now)
    [ "${#held[@]}" -gt 0 ] || refuse "can't tell which models are chosen (Darkbloom's enabled list is unreadable)"
    # One restart per stall: refused if Darkbloom was restarted (by this gate or the
    # watchdog) in the last 6 hours, unless the owner gave a fresh approval code.
    last=$( { tail -n 1 "$DIR/watchdog.log" | jq -r '.t // 0' 2>/dev/null; cat "$DIR/agent-restart.t" 2>/dev/null; } | sort -n | tail -1)
    if ! use_code "${a[1]:-}"; then
      [ $(( $(date +%s) - ${last:-0} )) -ge 21600 ] || refuse "Darkbloom was restarted in the last 6 hours; ask the owner for an approval code"
    fi
    date +%s > "$DIR/agent-restart.t"
    log "restart (${a[1]:-within the 6-hour limit})"
    "$B" restart --timeout 600 </dev/null 2>&1; rc=$?
    # Reload the chosen models in case the restart loaded them oddly.
    nohup "$LOAD" "after agent restart" "${held[@]}" >/dev/null 2>&1 &
    # Say so when it failed: this used to end with the reload's 0 (audit, 2026-12-23).
    if [ "$rc" -ne 0 ]; then log "restart FAILED (exit $rc)"; echo "Darkbloom's restart failed (exit $rc)"; exit 1; fi ;;
  switch)
    args=("${a[@]:1}"); code=""
    last="${args[${#args[@]}-1]:-}"
    if [[ "$last" =~ ^APPROVED-[0-9]{4}$ ]]; then code="$last"; args=("${args[@]:0:${#args[@]}-1}"); fi
    models=("${args[@]}")
    [ "${#models[@]}" -ge 1 ] && [ "${#models[@]}" -le 2 ] || refuse "switch takes one or two models"
    for m in "${models[@]}"; do [[ " $MODELS " == *" $m "* ]] || refuse "unknown model $m"; done
    gemma=gemma-4-26b-qat-4bit
    [ "${#models[@]}" -eq 2 ] && [[ " ${models[*]} " != *" $gemma "* ]] && refuse "a pair must include Gemma (it loads first)"
    [ -n "$("$B" status 2>/dev/null)" ] || refuse "Darkbloom's status can't be read, so a Sandbox job could be running"
    sandbox_busy && refuse "a Sandbox job is running; Darkbloom paused models on purpose"
    gemma_only=false; [ "${#models[@]}" -eq 1 ] && [ "${models[0]}" = "$gemma" ] && gemma_only=true
    prev=(); while IFS= read -r m; do prev+=("$m"); done < <(held_now)
    [ "${#prev[@]}" -gt 0 ] && [ "$(printf '%s\n' "${models[@]}" | sort)" = "$(printf '%s\n' "${prev[@]}" | sort)" ] && gemma_only=true
    nowt=$(date +%s)
    recent=$(awk -v c=$((nowt - 86400)) '$1 >= c' "$SWITCHES" 2>/dev/null | wc -l | tr -d ' ')
    lastsw=$(tail -n 1 "$SWITCHES" 2>/dev/null); lastsw=${lastsw:-0}
    if [ -n "$code" ]; then
      use_code "$code" || refuse "that approval code isn't valid (or was already used)"
      why="owner code $code"
    elif [ "$gemma_only" = true ]; then
      why="back to Gemma alone, or the models already chosen (always allowed)"
    elif [ "${recent:-0}" -ge "$SWITCH_MAX" ]; then
      refuse "already $recent switches in the last 24 hours (limit $SWITCH_MAX); going back to Gemma alone is allowed, more needs an owner code"
    elif [ $(( (nowt - lastsw) / 60 )) -lt "$SWITCH_GAP_MIN" ]; then
      refuse "last switch was $(( (nowt - lastsw) / 60 )) min ago; wait until $SWITCH_GAP_MIN min, or go back to Gemma alone"
    else
      why="owner's yes in chat ($((recent + 1)) of $SWITCH_MAX in 24 h)"
    fi
    if [ "$gemma_only" != true ]; then echo "$nowt" >> "$SWITCHES"; tail -n 50 "$SWITCHES" > "$SWITCHES.tmp" && mv "$SWITCHES.tmp" "$SWITCHES"; fi
    log "switch ${models[*]} ($why)"
    # Gemma first in a pair (load-models.sh does it); one model is a single switch.
    if [ "${#models[@]}" -eq 2 ]; then
      other=$(printf '%s\n' "${models[@]}" | grep -vx "$gemma" | head -1); order=("$gemma" "$other")
    else order=("${models[0]}"); fi
    # One try per step, so the switch and a fallback fit the dashboard's wait (server.py).
    LOAD_TRIES=1 "$LOAD" "agent switch ($why)" "${order[@]}"; rc=$?
    case $rc in
      0)  tail -n 3 "$DIR/switcher.out" 2>/dev/null || true ;;
      75) echo "another model load is still running; try again when it finishes"; exit 1 ;;
      3)  echo "a Sandbox job started; nothing was switched"; exit 1 ;;
      *)  log "switch ${models[*]} didn't load; going back to ${prev[*]:-nothing (unknown)}"
          echo "${models[*]} didn't load; going back to ${prev[*]:-the models chosen before (unknown, left as is)}"
          if [ "${#prev[@]}" -gt 0 ]; then LOAD_TRIES=1 "$LOAD" "agent switch fallback" "${prev[@]}"; tail -n 2 "$DIR/switcher.out" 2>/dev/null; fi
          exit 1 ;;
    esac ;;
  *)            refuse "unknown command" ;;
esac
