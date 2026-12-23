#!/usr/bin/env python3
"""scoring.py: "load vs usual" and "how often our pick is right" (2026-11-17, after BloomGauge).

Both read history the collector already keeps, so they work from day one:

load_view   network-history.jsonl: every 5 minutes, per model, [Macs busy serving it, Macs
            offering it, 7-day pay per Mac]. Load here is the busy share (busy / offering),
            the same "Busy" the Network page shows. "Usual" is the median busy share at this
            clock hour over the last 7 days; the week's range is its 10th to 90th percentile.

pick_view   status.jsonl (every 5 minutes: which models are loaded, is Sandbox running),
            shadow-manager.jsonl (our pick every 5 minutes) and the job database (pay per model
            per hour). An hour is scored only when two candidate models were loaded together
            and no Sandbox job ran (at least 9 of its 12 samples): then each model's real pay
            that hour is measured side by side, and our pick was right if it earned the most.
            Hours with one model loaded can't say what the other would have paid, so they're
            left out rather than guessed.

Standard library only (Python 3.9 on the Studio).
"""
import time

LEVELS = [(0.67, "Quiet"), (1.5, "Normal"), (2.5, "Busy"), (float("inf"), "Very busy")]
# Under this busy share a model is "Mostly idle" whatever its ratio to usual: on 2026-11-18 Qwen 3.6
# 35B read "Very busy" at 2.5x usual with 2.5% of its Macs busy (usual 0.9%), and looked worth loading.
IDLE = 0.03


def _pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    f = int(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


def level(ratio, now=None):
    if now is not None and now < IDLE:
        return "Mostly idle"
    if ratio is None:
        return None
    for cut, name in LEVELS:
        if ratio < cut:
            return name
    return LEVELS[-1][1]


def load_view(rows, now, mine=(), min_macs=5):
    """rows: network-history rows {t, m: {model: [busy, offering, pay]}}, oldest first.
    mine: the models this Studio serves (listed first). Returns {at, models: [...]}, each with
    the busy share now, usual at this hour, the week's range, now/usual, a level, and the last
    24 hours as hourly averages with the usual for each of those hours."""
    week = [r for r in rows if now - 7 * 86400 <= r["t"] <= now + 300]
    if not week:
        return {"at": now, "models": []}
    last = week[-1]
    hour_of = lambda t: time.localtime(t).tm_hour
    n = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    live = lambda v: len(v) > 4 and n(v[3]) and n(v[4])
    out = []
    for m, v in last["m"].items():
        if v[1] < min_macs and m not in mine:
            continue
        # Busy share as Darkbloom counts it (Macs running a request of the Macs with it warm, from
        # its live capacity feed) once rows carry those counts (2026-12-09); before, of the Macs
        # offering it, which read far lower. The two aren't mixed: older rows drop out.
        new = live(v)
        share = ((lambda x: (x[3] / x[4]) if live(x) and x[4] else None) if new
                 else (lambda x: (x[0] / x[1]) if x[1] else None))
        by_hour, days_at = {}, {}
        allv, day_v, pays = [], [], []
        for r in week:
            x = r["m"].get(m)
            s = share(x) if x else None
            if s is None:
                continue
            allv.append(s)
            if r["t"] >= now - 86400:
                day_v.append(s)
            if len(x) > 2 and isinstance(x[2], (int, float)):
                pays.append(x[2])
            if r["t"] < now - 3600:                  # "usual" leaves out the last hour itself
                by_hour.setdefault(hour_of(r["t"]), []).append(s)
                days_at.setdefault(hour_of(r["t"]), set()).add(time.localtime(r["t"])[:3])
        cur = share(v)
        # An hour's usual needs 6+ samples from 2+ days: one day is not a usual. Qwen 4's only 8 PM
        # was its rollout evening (0 busy), so 29% busy read "Very busy" at 29x (2026-12-09).
        has_usual = lambda hr: len(by_hour.get(hr, [])) >= 6 and len(days_at.get(hr, ())) >= 2
        usual = _pct(by_hour[hour_of(now)], 0.5) if has_usual(hour_of(now)) else None
        # a near-idle "usual" (0.2% busy) made ratios like 23x; under 1% counts as 1%
        ratio = (cur / max(usual, 0.01)) if (cur is not None and usual is not None) else None
        h0 = int(now - now % 3600)
        day = []
        for h in range(h0 - 23 * 3600, h0 + 1, 3600):
            xs = [s for s in (share(r["m"][m]) for r in week if h <= r["t"] < h + 3600 and m in r["m"]) if s is not None]
            u = by_hour.get(hour_of(h), [])
            day.append({"t": h, "load": round(sum(xs) / len(xs), 4) if xs else None,
                        "usual": round(_pct(u, 0.5), 4) if has_usual(hour_of(h)) else None})
        out.append({"model": m, "mine": m in mine, "macs": v[1], "busy": v[3] if new else v[0], "loaded": v[4] if new else None,
                    "now": round(cur, 4) if cur is not None else None,
                    "usual": round(usual, 4) if usual is not None else None,
                    "low": round(_pct(allv, 0.1), 4) if len(allv) >= 12 else None,
                    "high": round(_pct(allv, 0.9), 4) if len(allv) >= 12 else None,
                    "ratio": round(ratio, 2) if ratio is not None else None, "level": level(ratio, cur),
                    # how often it actually runs: average busy share over the last day and week
                    "avg_24h": round(sum(day_v) / len(day_v), 4) if len(day_v) >= 12 else None,
                    "avg_7d": round(sum(allv) / len(allv), 4) if len(allv) >= 12 else None,
                    # network pay per offering Mac per day (Darkbloom's 7-day figure), now and week average
                    "pay": round(v[2], 3) if len(v) > 2 and isinstance(v[2], (int, float)) else None,
                    "pay_7d": round(sum(pays) / len(pays), 3) if pays else None,
                    # hours with any samples this week: under 24 means the model is new to the network
                    "hours_seen": len({int(r["t"] - r["t"] % 3600) for r in week if r["m"].get(m) and r["m"][m][1]}),
                    "day": day})
    out.sort(key=lambda x: (not x["mine"], -x["macs"]))
    return {"at": last["t"], "models": out}


def pick_view(status_rows, shadow_rows, hourly_pay, now, days=7, candidates=None):
    """status_rows: [{t, warm: [...], sandbox: n}]; shadow_rows: [{t, pick, bg}];
    hourly_pay: {(hour_start, model): usd} from the job database. Scores each clock hour in the
    last `days` days where two or more candidate models were loaded together with no Sandbox
    job, for at least 9 of its 12 five-minute samples."""
    since = now - days * 86400
    h_now = int(now - now % 3600)
    samples, picks = {}, {}
    for r in status_rows:
        t = r.get("t")
        if not isinstance(t, (int, float)) or t < since:
            continue
        samples.setdefault(int(t - t % 3600), []).append(r)
    for r in shadow_rows:
        t = r.get("t")
        if isinstance(t, (int, float)) and t >= since and r.get("pick"):
            picks.setdefault(int(t - t % 3600), []).append(r["pick"])
    hours = []
    for h in sorted(samples):
        if h >= h_now:                                   # the running hour isn't finished
            continue
        rs = samples[h]
        both = [r for r in rs if not r.get("sandbox") and len([m for m in (r.get("warm") or []) if candidates is None or m in candidates]) >= 2]
        if len(both) < 9:
            continue
        models = sorted(set(m for r in both for m in r["warm"] if candidates is None or m in candidates))
        pay = {m: round(hourly_pay.get((h, m), 0.0), 5) for m in models}
        ps = picks.get(h, [])
        if not ps:
            continue
        pick = max(set(ps), key=ps.count)
        if pick not in pay:
            continue
        best = max(pay, key=lambda m: pay[m])
        hours.append({"t": h, "pick": pick, "best": best, "pay": pay, "right": pay[pick] >= pay[best],
                      "cost": round(pay[best] - pay[pick], 5)})
    n = len(hours)
    right = sum(1 for x in hours if x["right"])
    return {"at": now, "days": days, "hours": hours[::-1][:48], "scored": n, "right": right,
            "right_pct": round(100 * right / n) if n else None,
            "cost_per_hour": round(sum(x["cost"] for x in hours) / n, 5) if n else None,
            "best_per_hour": round(sum(x["pay"][x["best"]] for x in hours) / n, 5) if n else None}
