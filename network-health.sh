#!/bin/bash
# network-health.sh — "It's not you": notice when Darkbloom itself is down, so a quiet Studio
# isn't mistaken for a Studio problem. Runs once a minute from its own LaunchAgent
# (<prefix>.darkbloom-nethealth); each run takes one reading. (2026-11-12, idea from
# BloomGauge's network_health.py)
#
# Why: on Nov 12 around 15:34 every public Darkbloom address answered 503 for a few minutes.
# Nothing on the Studio recorded it.
#
# Each reading: Darkbloom's public capacity feed (/v1/models/capacity, small): its HTTP code and
# the number of warm Macs across all models. A reading is bad when the feed fails (5xx, timeout,
# junk) or warm Macs fall below half their median over the previous 2 hours (Darkbloom
# restarting its coordinator looks like that). Two bad readings in a row start an outage; two
# good ones (back to 90% of the level before) end it. Readings during an outage never become
# the baseline.
#
# Writes:  $DIR/network-health.jsonl  one reading per line {t, code, warm}, 3 days kept
#          $DIR/network-health.json   now: {status: ok|down, since, why, code, warm, baseline, checked}
#          $DIR/changes.jsonl         network_down / network_up events (the Changes table)
# Read-only toward Darkbloom: two small public GETs a minute, no token.

DIR="$HOME/darkbloom-dash"
LOG="$DIR/network-health.jsonl"
NOW_FILE="$DIR/network-health.json"
CHG="$DIR/changes.jsonl"
URL=${NH_URL:-https://api.darkbloom.dev/v1/models/capacity}
READINGS=${NH_READINGS:-1}      # the LaunchAgent runs us every minute
GAP=${NH_GAP:-60}

LOCK="$DIR/.network-health.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  [ -n "$(find "$LOCK" -maxdepth 0 -mmin +10 2>/dev/null)" ] && rmdir "$LOCK" 2>/dev/null && mkdir "$LOCK" 2>/dev/null || exit 0
fi
trap 'rmdir "$LOCK" 2>/dev/null' EXIT
touch "$LOG"

reading() {
  local tmp code warm t
  tmp=$(mktemp); t=$(date +%s)
  code=$(curl -s -m 20 -o "$tmp" -w '%{http_code}' "$URL" 2>/dev/null)
  [ -z "$code" ] && code=000
  warm=$(jq '[.models[]?.warm_providers // 0] | add // empty' "$tmp" 2>/dev/null)
  # An empty model list ({"models":[],"draining":true}) is the feed being withheld, not every Mac
  # going cold: from 16:53 on Nov 13 it answered that for a long time while the console,
  # BloomGauge and model jobs were all fine. It's logged as "empty" and decides nothing.
  # (2026-11-13)
  if [ "$code" = 200 ] && [ "$(jq '(.models | length) == 0 or .draining == true' "$tmp" 2>/dev/null)" = true ]; then
    code=empty; warm=
  fi
  rm -f "$tmp"
  [ "$code" = 200 ] && [ -z "$warm" ] && code=bad   # 200 but not the feed we expect
  # No answer at all: is it Darkbloom, or the Studio's own internet? Apple's connectivity test
  # page answers 200 whenever the Mac is online.
  if [ "$code" = 000 ] && [ "$(curl -s -m 10 -o /dev/null -w '%{http_code}' "${NH_NET_URL:-https://www.apple.com/library/test/success.html}")" != 200 ]; then
    code=net
  fi
  jq -cn --argjson t "$t" --arg code "$code" --arg warm "$warm" \
    '{t: $t, code: $code, warm: ($warm | if . == "" then null else tonumber end)}' >> "$LOG"
}

judge() {
  # The last few readings and the 2-hour baseline decide the state; the previous state
  # (network-health.json) says whether an outage is already open.
  local prev; prev=$(cat "$NOW_FILE" 2>/dev/null); [ -n "$prev" ] || prev='{"status":"ok"}'
  tail -n 200 "$LOG" | jq -c 'select(.code != "empty")' | jq -sc --argjson p "$prev" '
    def median: sort | if length == 0 then null else .[(length / 2 | floor)] end;
    . as $r | ($r[-1]) as $last
    # baseline: good readings in the 2 hours before the outage (or before now), outages excluded
    | ($p.since // $last.t) as $cut
    | ([$r[] | select(.t >= $cut - 7200 and .t < (if $p.status == "down" then $cut else $last.t end)
                     and .code == "200" and .warm != null) | .warm] | median) as $base
    | (if $p.status == "down" then ($p.baseline // $base) else $base end) as $b0
    | def bad: (.code != "200") or ($b0 != null and .warm != null and .warm < 0.5 * $b0);
      def good: (.code == "200") and ($b0 == null or (.warm != null and .warm >= 0.9 * $b0));
      def why: if .code == "200" then "Warm Macs dropped to \(.warm) (usually about \($b0))"
               elif .code == "net" then "This Mac can'"'"'t reach the internet"
               elif .code == "000" then "Darkbloom API not answering"
               elif .code == "bad" then "Darkbloom API answering with junk"
               else "Darkbloom API answering \(.code)" end;
    ($r[-2:]) as $two
    | if $p.status != "down" and ($two | length) == 2 and ($two | all(bad)) then
        {status: "down", since: $two[0].t, why: ($two[1] | why), baseline: $b0, event: "down"}
      elif $p.status == "down" and ($two | length) == 2 and ($two | all(good)) then
        {status: "ok", since: null, why: null, baseline: $base, event: "up", was_since: $p.since, was_why: $p.why}
      elif $p.status == "down" then $p + {why: (if ($last | bad) then ($last | why) else $p.why end)} | del(.event)
      else {status: "ok", since: null, why: null, baseline: $base} end
    | . + {code: $last.code, warm: $last.warm, checked: $last.t}'
}

for i in $(seq 1 "$READINGS"); do
  reading
  # a withheld feed (logged "empty") is no reading: keep the state as it is
  if [ "$(tail -n 1 "$LOG" | jq -r .code)" = empty ]; then st=; else st=$(judge); fi
  if [ -n "$st" ]; then
    case "$(echo "$st" | jq -r '.event // empty')" in
      down) echo "$st" | jq -c '{t: .since, kind: "network_down", from: null, to: .code, detail: (.why + (if .code == "net" then "; this one is on your side (network or internet provider)" else "; it'"'"'s on Darkbloom'"'"'s side, not this Mac" end))}' >> "$CHG" ;;
      up)   echo "$st" | jq -c '{t: .checked, kind: "network_up", from: null, to: null,
                                 detail: ("Darkbloom back after about \(((.checked - .was_since) / 60 | ceil)) min (\(.was_why))")}' >> "$CHG" ;;
    esac
    echo "$st" | jq 'del(.event, .was_since, .was_why)' > "$NOW_FILE.new" && mv "$NOW_FILE.new" "$NOW_FILE"
  fi
  [ "$i" -lt "$READINGS" ] && sleep "$GAP"
done

# keep 3 days of readings
if [ "$(wc -l < "$LOG")" -gt 4500 ]; then tail -n 4320 "$LOG" > "$LOG.new" && mv "$LOG.new" "$LOG"; fi
exit 0
