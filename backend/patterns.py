"""patterns.py — weekday x hour patterns and model prices for the dashboard (2026-11-30).

build(now, con, sandbox_jobs, history_path, pricing, net_models) returns
  pay_week:  this Studio's average pay per hour for each weekday x hour (model jobs + Sandbox),
             last 28 days, local time. Like BloomGauge's "When it pays you", with the weekday.
  busy_week: the whole network's busy share (Macs serving a request / Macs offering, all models)
             for each weekday x hour, from our 5-minute network samples, last 28 days.
  prices:    Darkbloom's public list prices per model (USD per 1M tokens: input, output, cache
             read) from /v1/pricing, with each model's network pay per Mac per day when known.
Each part is independent: a failure leaves that part None. pages.py caches the result an hour.
Weekdays are Monday=0 .. Sunday=6 (datetime.weekday()).
"""
import datetime
import json
import os

DAYS = 28


def _cells():
    return [[0.0] * 24 for _ in range(7)]


def pay_week(now, con, sandbox_jobs, days=DAYS):
    """Average USD per clock hour, per weekday x hour, over the last `days` days."""
    since = now - days * 86400
    tot = _cells()
    if con is not None:
        for t, usd_micro in con.execute("SELECT t, amount_micro_usd FROM jobs WHERE t >= ?", (since,)):
            if t is None or usd_micro is None:
                continue
            d = datetime.datetime.fromtimestamp(t)
            tot[d.weekday()][d.hour] += usd_micro / 1e6
    for x in sandbox_jobs or []:
        t, usd = x.get("end"), x.get("usd")
        if isinstance(t, (int, float)) and isinstance(usd, (int, float)) and t >= since:
            d = datetime.datetime.fromtimestamp(t)
            tot[d.weekday()][d.hour] += usd
    # How many times each weekday occurred in the window (whole days back from today).
    first = datetime.date.fromtimestamp(since)
    count = [0] * 7
    for i in range(days + 1):
        count[(first + datetime.timedelta(days=i)).weekday()] += 1
    return {"days": days, "usd": [[round(tot[w][h] / count[w], 4) if count[w] else None for h in range(24)] for w in range(7)]}


def busy_week(now, history_path, days=DAYS):
    """Network busy share (serving / offering, all models) per weekday x hour."""
    since = now - days * 86400
    serving, offering = _cells(), _cells()
    n = 0
    with open(history_path) as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            t = r.get("t")
            if not isinstance(t, (int, float)) or t < since:
                continue
            s = o = 0
            for v in (r.get("m") or {}).values():
                if isinstance(v, list) and len(v) >= 2 and all(isinstance(x, (int, float)) for x in v[:2]):
                    s += v[0]; o += v[1]
            if o <= 0:
                continue
            d = datetime.datetime.fromtimestamp(t)
            serving[d.weekday()][d.hour] += s
            offering[d.weekday()][d.hour] += o
            n += 1
    pct = [[round(serving[w][h] / offering[w][h] * 100, 1) if offering[w][h] else None for h in range(24)] for w in range(7)]
    return {"days": days, "samples": n, "pct": pct}


def prices(pricing, net_models):
    """List prices per model (USD per 1M tokens), with network pay per Mac per day if known."""
    rows = (pricing or {}).get("prices") if isinstance(pricing, dict) else None
    if not isinstance(rows, list):
        return None
    # net_models: the latest network sample's {"model id": [serving, offering, pay per Mac per day]}
    pay = {}
    for k, v in (net_models or {}).items():
        if isinstance(v, list) and len(v) >= 3 and isinstance(v[2], (int, float)):
            pay[k] = v[2]
    out = []
    for p in rows:
        if not isinstance(p, dict) or not p.get("model"):
            continue
        per_m = lambda k: round(p[k] / 1e6, 4) if isinstance(p.get(k), (int, float)) else None
        out.append({"model": p["model"], "input": per_m("input_price"), "output": per_m("output_price"),
                    "cache_read": per_m("cache_read_price"), "pay_mac_day": pay.get(p["model"])})
    out.sort(key=lambda r: -(r["output"] or 0))
    return out


def latest_models(history_path):
    """The last network sample's model map, read from the end of the file."""
    with open(history_path, "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 65536))
        tail = f.read().decode("utf-8", "replace").splitlines()
    for line in reversed(tail):
        try:
            return json.loads(line).get("m") or {}
        except ValueError:
            continue
    return {}


def build(now, con, sandbox_jobs, history_path, pricing, net_models=None):
    if net_models is None:
        try:
            net_models = latest_models(history_path)
        except OSError:
            net_models = {}
    res = {"at": now}
    for name, fn in (("pay_week", lambda: pay_week(now, con, sandbox_jobs)),
                     ("busy_week", lambda: busy_week(now, history_path)),
                     ("prices", lambda: prices(pricing, net_models))):
        try:
            res[name] = fn()
        except Exception as e:     # one broken part never hides the others
            res[name] = None
            res[name + "_error"] = repr(e)[:120]
    return res
