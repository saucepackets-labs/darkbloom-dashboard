#!/bin/bash
# load-models.sh — put the Studio's models back in a known-good state, safely.
#   load-models.sh "<reason>" <model> [<model>]
# Loads exactly the models it's given: the ones the owner chose to serve (Darkbloom's enabled
# list), read by the caller. Never adds Gemma on its own (handover from BloomGauge,
# 2026-12-09; it used to always load Gemma first, which would put Gemma back next to Qwen 4).
# In a pair, Gemma loads first: if a big second model loads first, its working memory can
# leave no room for Gemma (it happened with Nemotron, ~84 GB, removed 2026-11-16). So a pair
# goes in two steps: 1. Gemma alone (unloads everything else), 2. the pair.
# Each step lets jobs in progress finish (up to 15 min). If a step times out, the
# provider keeps refusing new work until a switch completes, so it retries once
# (LOAD_TRIES, default 2; the gate uses 1 so a dashboard switch fits its wait).
# Exit codes: 0 loaded; 1 didn't load; 2 a pair's second model didn't load (Gemma alone);
# 3 stopped for a Sandbox job; 75 another load is running (nothing done).
# Run by collect.py (repair, after a watchdog restart) and agent-gate.sh, in the background; one copy at a time.

B="${DARKBLOOM:-$HOME/.darkbloom/bin/darkbloom}"
DIR="$HOME/darkbloom-dash"
GEMMA=gemma-4-26b-qat-4bit
# Only on a Mac where the dashboard may act (settings.py, addons.control), also when run by hand.
if [ "$(/usr/bin/python3 "$(dirname "$0")/settings.py" get addons.control 2>/dev/null)" != true ]; then
  echo "load-models.sh: control is off on this Mac: it's only watched. Nothing was changed." >&2; exit 4
fi
WHY="${1:-}"; shift
MODELS=("$@")
LOCK="$DIR/switch.lock"
LOG="$DIR/switcher.out"

exec >> "$LOG" 2>&1
if [ -f "$LOCK" ] && kill -0 "$(cat "$LOCK")" 2>/dev/null; then
  echo "$(date '+%F %T') skipped (another load is running): ${MODELS[*]} $WHY"; exit 75
fi
echo $$ > "$LOCK"
trap 'rm -f "$LOCK"' EXIT

# A Sandbox job (or Darkbloom's hold for one) means models are unloaded on purpose: never load then.
sandbox_busy() {
  "$B" status 2>/dev/null | grep -qE '^Not serving: held by add-on io\.darkbloom\.sandbox|^Sandboxes: .*([1-9][0-9]* jobs? running|running [1-9][0-9]* jobs?)'
}

step() {  # step <description> <models...>
  local what="$1"; shift
  local args=(); for m in "$@"; do args+=(--model "$m"); done
  if sandbox_busy; then echo "$(date '+%F %T') stopped before $what: a Sandbox job is running"; exit 3; fi
  for try in $(seq "${LOAD_TRIES:-2}"); do
    if "$B" switch "${args[@]}" --timeout 900 </dev/null; then return 0; fi
    echo "$(date '+%F %T') $what: attempt $try didn't finish"
  done
  return 1
}

warm() { "$B" status 2>/dev/null | sed -n 's/^Warm models: //p'; }
wait_warm() {  # wait up to 5 min for a model to show as loaded
  for _ in $(seq 30); do warm | tr ',' '\n' | tr -d ' ' | grep -qxF "$1" && return 0; sleep 10; done; return 1
}

if [ "${#MODELS[@]}" -eq 0 ] || [ "${#MODELS[@]}" -gt 2 ]; then
  echo "$(date '+%F %T') skipped (needs one or two models, got ${#MODELS[@]}): $WHY"; exit 0
fi
echo "$(date '+%F %T') load: ${MODELS[*]}${WHY:+ ($WHY)}"
if [ "${#MODELS[@]}" -eq 1 ]; then
  step "${MODELS[0]} alone" "${MODELS[0]}" && wait_warm "${MODELS[0]}" \
    || { echo "$(date '+%F %T') FAILED: ${MODELS[0]} didn't load"; exit 1; }
else
  OTHER=$(printf '%s\n' "${MODELS[@]}" | grep -vx "$GEMMA" | head -1)
  case " ${MODELS[*]} " in *" $GEMMA "*) ;; *) echo "$(date '+%F %T') refused: a pair must include Gemma"; exit 1 ;; esac
  step "Gemma only" "$GEMMA" && wait_warm "$GEMMA" || { echo "$(date '+%F %T') FAILED: Gemma didn't load"; exit 1; }
  step "add $OTHER" "$GEMMA" "$OTHER" && wait_warm "$OTHER" \
    || { echo "$(date '+%F %T') $OTHER didn't load; Gemma stays loaded alone"; exit 2; }
fi
echo "$(date '+%F %T') done: loaded [$(warm)]"
