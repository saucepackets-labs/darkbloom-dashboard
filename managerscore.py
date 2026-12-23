"""managerscore.py — score model choices by what THIS Studio actually earned (2026-11-30).

Why: network figures say a second model is free money (its per-Mac pay adds up). Measured on one Mac
it wasn't: the second model's long prompts took the GPU from the first. So choices are scored here
on this Mac's own pay, normalised by the same hour's network pay per Mac for the main model (which
takes demand out of the comparison).

build(now, con, shadow_rows, history_path, sandbox_jobs) -> dict, saved as manager-score.json:
  setups:  each model set the Studio was paid for in an hour (models earning >= $0.002 that hour),
           last 14 days, Sandbox hours left out: hours, average $/h, and "ratio" = Studio pay /
           network pay per Mac of the set's main model in the same hours.
  compare: last 7 days, hours where BloomGauge ran something other than our pick: what the Studio
           earned vs an estimate for our pick (our pick's own ratio alone x that hour's network
           rate for it). Positive gain = our pick would have earned more.
  combo:   an alert when the Studio has been paid for two or more models in each of the last 2
           complete non-Sandbox hours AND earned under 70% of what the main model alone earns
           here (by ratio, needs >= 10 hours of that baseline). None otherwise.
"""
import collections
import json

MIN_USD = 0.002          # a model "ran" in an hour if it earned at least this much
BASE_MIN_HOURS = 10      # hours of single-model history before a baseline counts
ALERT_FRACTION = 0.70    # alert when a combo earns under this share of the main model alone
ALERT_HOURS = 2


def H(t):
    return int(t // 3600)


def _combo(x):
    if not x:
        return ()
    if isinstance(x, str) and x.startswith("@combo:"):
        try:
            return tuple(sorted(json.loads(x[7:])))
        except ValueError:
            return ()
    return (x,)


def _sandbox_hours(sandbox_jobs):
    out = set()
    for x in sandbox_jobs or []:
        if not isinstance(x, dict):
            continue
        s, e = x.get("start") or x.get("vm") or x.get("end"), x.get("end")
        if isinstance(s, (int, float)) and isinstance(e, (int, float)) and e >= s:
            out.update(range(H(s), H(e) + 1))
    return out


def _network(history_path, since):
    """{hour: {model: network pay per Mac per hour}} from the 5-minute samples."""
    acc = collections.defaultdict(lambda: collections.defaultdict(list))
    with open(history_path) as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            t = r.get("t")
            if not isinstance(t, (int, float)) or t < since:
                continue
            for m, v in (r.get("m") or {}).items():
                if isinstance(v, list) and len(v) >= 3 and isinstance(v[2], (int, float)):
                    acc[H(t)][m].append(v[2] / 24)
    return {h: {m: sum(v) / len(v) for m, v in d.items()} for h, d in acc.items()}


def build(now, con, shadow_rows, history_path, sandbox_jobs, days=14):
    since = now - days * 86400
    cur = H(now)
    sb = _sandbox_hours(sandbox_jobs)
    net = _network(history_path, since - 3600)
    pay = collections.defaultdict(lambda: collections.defaultdict(float))
    for t, m, u in con.execute("SELECT t, model, amount_micro_usd FROM jobs WHERE t >= ? AND model != 'base_reward'", (since,)):
        if t and u:
            pay[H(t)][m] += u / 1e6
    # Each complete, non-Sandbox hour: the set of models that earned, the main one, the ratio.
    hours = {}
    for h, d in pay.items():
        if h >= cur or h in sb or not net.get(h):
            continue
        ran = tuple(sorted(m for m, v in d.items() if v >= MIN_USD))
        if not ran:
            continue
        main = max(ran, key=lambda m: d[m])
        rate = net[h].get(main)
        if not rate or rate <= 0:
            continue
        hours[h] = {"ran": ran, "main": main, "usd": sum(d.values()), "rate": rate}
    # Setups: average pay and ratio per model set.
    groups = collections.defaultdict(list)
    for h, x in hours.items():
        groups[x["ran"]].append(x)
    setups = []
    for ran, xs in groups.items():
        usd, rate = sum(x["usd"] for x in xs), sum(x["rate"] for x in xs)
        setups.append({"models": list(ran), "hours": len(xs), "pay_h": round(usd / len(xs), 4),
                       "ratio": round(usd / rate, 2) if rate else None})
    setups.sort(key=lambda s: -s["hours"])
    base = {s["models"][0]: s for s in setups if len(s["models"]) == 1 and s["hours"] >= BASE_MIN_HOURS}

    # Compare with BloomGauge over the last 7 days (hours where it ran something else).
    since7 = now - 7 * 86400
    by_h = collections.defaultdict(list)
    for r in shadow_rows or []:
        if isinstance(r, dict) and r.get("t", 0) >= since7:
            by_h[H(r["t"])].append(r)
    diff_h = actual = est = 0.0
    n_diff = n_same = 0
    for h, rs in by_h.items():
        x = hours.get(h)
        if not x:
            continue
        ours = collections.Counter(r.get("pick") for r in rs).most_common(1)[0][0]
        if not ours:
            continue
        if set(x["ran"]) == {ours}:
            n_same += 1
            continue
        b = base.get(ours)
        r_ours = (net.get(h) or {}).get(ours)
        if not b or not b["ratio"] or not r_ours:
            continue
        n_diff += 1
        actual += x["usd"]
        est += b["ratio"] * r_ours
    compare = {"days": 7, "hours_same": n_same, "hours_differ": n_diff, "actual": round(actual, 3),
               "est_ours": round(est, 3), "gain_ours": round(est - actual, 3)}

    # Combo alert: the last ALERT_HOURS complete hours.
    # Is a combo running? From what BloomGauge chose (the shadow log, last 15 min), not from which
    # models happened to earn: a quiet second model still takes memory and GPU. Then judge the
    # Studio's pay over every model hour since that combo started (up to 12 h), so the alert
    # comes on once the evidence is clear and clears once, when the combo ends (an hour-by-hour
    # rule flickered on and off 14 times in a replay of Nov 28-29).
    combo = None
    srt = sorted((r for r in shadow_rows or [] if isinstance(r, dict) and isinstance(r.get("t"), (int, float))), key=lambda r: r["t"])
    if srt and srt[-1]["t"] >= now - 900:
        now_set = _combo(srt[-1].get("bg"))
        if len(now_set) >= 2:
            start = srt[-1]["t"]
            for r in reversed(srt):
                if _combo(r.get("bg")) != now_set:
                    break
                start = r["t"]
            main = max(now_set, key=lambda m: (base[m]["ratio"] or 0) if m in base else -1)
            b = base.get(main)
            hs = [h for h in range(max(H(start), cur - 12), cur) if h in hours and (net.get(h) or {}).get(main)]
            if b and b["ratio"] and len(hs) >= ALERT_HOURS:
                usd = sum(hours[h]["usd"] for h in hs)
                rate = sum(net[h][main] for h in hs)
                ratio = usd / rate
                if ratio < ALERT_FRACTION * b["ratio"]:
                    combo = {"since": int(start), "main": main, "others": sorted(m for m in now_set if m != main),
                             "hours": len(hs), "ratio": round(ratio, 2), "baseline": b["ratio"],
                             "pay_h": round(usd / len(hs), 4), "expected_alone_h": round(b["ratio"] * rate / len(hs), 4)}
    return {"at": now, "days": days, "setups": setups[:8], "compare": compare, "combo": combo}
