#!/bin/bash
# demand-patterns.sh [days] — find demand patterns in the Studio's network history.
# Reads ~/darkbloom-dash/network-history.jsonl (every model's Macs serving / offering /
# 7-day pay per Mac, every 5 min, written by collect.sh) and the job database (jobs_db.py: what the Studio
# was actually paid). No AI. Prints JSON.
#
#   busy_by_hour: per model, average share of its Macs busy at each local hour
#   surges:       stretches where a model was >=10% busy and >=2x Gemma's share
#                 (the demand watch's surge rule), with start, length and peak
#   wait_test:    for a 30- vs 60-minute wait, how many surges would have triggered a
#                 suggestion and how many then lasted long enough to be worth it
#                 (at least 15 min to switch plus 60 min of serving after triggering)
#   studio_pay_by_hour: what the Studio itself earned per local hour, by model
#
# A helper agent reaches it through agent-gate.sh: `patterns [days]`.

DIR="$HOME/darkbloom-dash"
DAYS="${1:-7}"
[[ "$DAYS" =~ ^[0-9]{1,2}$ ]] || DAYS=7
GEMMA=gemma-4-26b-qat-4bit
WATCH='["EigenLabs/Qwen3.8-27B-4bit-mtp","gemma-4-26b-qat-4bit"]'

jq -s --argjson since "$(( $(date +%s) - DAYS * 86400 ))" --argjson watch "$WATCH" --arg g "$GEMMA" \
   --slurpfile jobs <(python3 "$(dirname "$0")/jobs_db.py" export --days "$DAYS") '
  map(select(.t >= $since)) as $h
  | def share($s; $m): (($s.m[$m][0] // 0) / ([($s.m[$m][1] // 0), 1] | max));
    def hr($t): ($t | strflocaltime("%H") | tonumber);
    def r2: (. * 100 | round / 100);
  {
    samples: ($h | length),
    from: (($h | first // {t: null}).t | if . then strflocaltime("%Y-%m-%d %H:%M") else null end),
    to:   (($h | last // {t: null}).t | if . then strflocaltime("%Y-%m-%d %H:%M") else null end),

    busy_by_hour: ($watch | map(. as $m | {key: $m, value:
      ([$h[] | {h: hr(.t), s: share(.; $m)}] | group_by(.h)
        | map({hour: .[0].h, busy_pct: ((map(.s) | add / length) * 100 | r2)}))}) | from_entries),

    pay_per_mac_day_now: ($watch | map(. as $m | {key: $m, value: ($h | last // {m: {}} | .m[$m][2])}) | from_entries),

    surges: ([$watch[] | select(. != $g)] | map(. as $m |
      # mark each sample, then group consecutive surge samples (gap <= 12 min) into episodes
      ([$h[] | {t, on: (share(.; $m) >= 0.10 and share(.; $m) >= 2 * share(.; $g)), s: share(.; $m)}]
        | reduce .[] as $x ({eps: [], cur: null, last: null};
            if $x.on then
              (if .cur != null and ($x.t - .last) <= 720 then .cur.end = $x.t | .cur.peak = ([.cur.peak, $x.s] | max)
               else (if .cur != null then .eps += [.cur] else . end) | .cur = {start: $x.t, end: $x.t, peak: $x.s} end)
              | .last = $x.t
            else (if .cur != null then .eps += [.cur] | .cur = null else . end) end)
        | (.eps + (if .cur != null then [.cur] else [] end))
        | map({model: $m, start: (.start | strflocaltime("%a %H:%M")), minutes: (((.end - .start) / 60) + 5 | floor),
               peak_busy_pct: (.peak * 100 | r2)})))
      | add // []),

    wait_test: (
      [ [$watch[] | select(. != $g)][] ] as $ms
      | {waits: [30, 60] | map(. as $w | {wait_min: $w}) }
    ),

    studio_pay_by_hour: ($jobs[0]
      | map(select(.model != "base_reward") | . + {ts: (.created_at | sub("\\.[0-9]+Z$"; "Z") | fromdate)})
      | map(select(.ts >= $since))
      | group_by(.model) | map({key: .[0].model, value:
          (group_by(.ts | hr(.)) | map({hour: (.[0].ts | hr(.)), usd_per_hour_avg: (((map(.amount_micro_usd) | add) / 1e6) / ([map(.ts / 3600 | floor) | unique | length, 1] | max) | . * 1000 | round / 1000)}))})
      | from_entries)
  }
  # Score the waits against the surges found above.
  | .surges as $sv
  | .wait_test = ([30, 60] | map(. as $w |
      ($sv | map(select(.minutes >= $w))) as $trig
      | {wait_min: $w, would_suggest: ($trig | length),
         worth_it: ($trig | map(select(.minutes >= $w + 75)) | length),
         too_short: ($trig | map(select(.minutes < $w + 75)) | length)}))
' "$DIR/network-history.jsonl"
