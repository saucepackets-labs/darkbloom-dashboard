#!/usr/bin/env python3
"""insights.py: run by collect.sh every 5 minutes on the Studio; writes insights.json.
Python port of insights.sh (2026-11-12; same output). Ideas borrowed from BloomGauge
(bloomgauge.io/our-methods); our own code and data.

  estimates: expected pay per hour on THIS Studio for each candidate model, with a
             likely range (10th-90th percentile) and where the number came from:
               "this Studio"            >= MIN_OWN_HOURS clean hours the Studio served it in the
                                        last OWN_DAYS days: that model alone, no Sandbox job
                                        (narrowed to the current network load band
                                        when that band alone has >= MIN_BAND_HOURS)
               "network, scaled to you" the network's pay per Mac, scaled by how this
                                        Studio does on its best-known model vs the network
               "network"                the network's pay per Mac, unscaled (rough)
  pulse:     pay in the last 60 min vs this Studio's usual hour (same hour of day when
             there are 3+ of them in the last 7 days), rated Quiet ... On fire
  days:      the last 14 days, hour by hour: pay per model, jobs, unpaid jobs, models
             loaded, online; plus restarts, repairs, switches and boots (day replay)
  scores:    share of online hours with paid work (7 days) and how well past hourly
             estimates matched real pay (in range / within 2x), from estimates-log.jsonl

A served hour = the Studio was running for most of that hour's 5-minute checks and the
model was loaded in most of them. Base rewards never count as model pay.

Inputs in DIR: status.jsonl, network-history.jsonl, unpaid-jobs.json, estimates-log.jsonl,
watchdog.log, repair.log, switcher.log, agent-switches.log, agent-restart.t; the last 15 days
of jobs from the job database (jobs_db.py); Darkbloom's own usage history
(~/.darkbloom/usage-history.json, for session starts) and the boot time (sysctl).
Outputs: insights.json, and once per hour one line per loaded model appended to
estimates-log.jsonl (kept to 5000 lines) so later runs can score the estimate.
Days and hours are the Studio's local time. INSIGHTS_NOW overrides the clock (testing).
"""
import calendar
import json
import math
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dashlib import DIR, HOME, alt, g, jround, rn, jsum, jkey, local, epoch_iso, read_json, read_jsonl, write_json_atomic  # noqa: E402
from dashlib import read_usage_history  # noqa: E402
import jobs_db  # noqa: E402

OUT = os.path.join(DIR, "insights.json")
ESTLOG = os.path.join(DIR, "estimates-log.jsonl")
HIST = os.path.join(HOME, ".darkbloom/usage-history.json")
# Models we estimate pay for (plus whatever is loaded): the ones downloaded on the Studio
# (models.json, saved by collect.py; 2026-12-09). CANDIDATES is the fallback before the first save.
CANDIDATES = []


def candidates():
    d = read_json(os.path.join(DIR, "models.json"), None)
    ms = d.get("models") if isinstance(d, dict) else None
    ok = isinstance(ms, list) and ms and all(isinstance(m, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", m) for m in ms)
    return list(ms) if ok else list(CANDIDATES)
MIN_OWN_HOURS = 6
MIN_BAND_HOURS = 12
OWN_DAYS = 7


# ---------- small jq pieces ----------
def r6(x):
    return rn(x, 6)


def isnum(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def hr(t):
    """jq's `. / 3600 | floor`."""
    return math.floor(t / 3600)


def _order(x):
    # jq orders null < false < true < numbers < strings (enough for the values compared here)
    if x is None:
        return (0, 0)
    if isinstance(x, bool):
        return (1, int(x))
    if isinstance(x, (int, float)):
        return (2, x)
    return (3, x)


def ge(a, b):
    """jq's `a >= b` (works with null, which jq orders below every number)."""
    return _order(a) >= _order(b)


def le(a, b):
    return _order(a) <= _order(b)


def gt(a, b):
    return _order(a) > _order(b)


def pct(xs, p):
    if not xs:
        return None
    s = sorted(xs)
    return s[math.floor((len(s) - 1) * p)]


def mean(xs):
    return sum(xs) / len(xs) if xs else None


def median(xs):
    return pct(xs, 0.5)


def clean_network_history(rows):
    """network-history.jsonl rows with a numeric t and, per model, [serving, offering, pay] as
    numbers. A text count once got in and stopped insights for 15 days (QA 2026-11-12)."""
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    out = []
    for r in rows:
        if num(r.get("t")) and isinstance(r.get("m"), dict):
            m = {k: v for k, v in r["m"].items() if isinstance(v, list) and len(v) >= 3 and all(num(x) for x in v[:3])}
            out.append(dict(r, m=m))
    return out


def band(s):
    return "low" if s < 0.33 else ("medium" if s < 0.66 else "high")


def max1(x):
    """jq's `[x, 1] | max`."""
    return 1 if x is None or x < 1 else x


_ISO = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(\.[0-9]+)?Z$")
_hour_cache = {}


def ts(s):
    """jq's `sub("\\.[0-9]+Z$"; "Z") | fromdate`, fast: ~350k job times are parsed per run, and
    strptime for each one alone took seconds. Anything unusual goes through epoch_iso."""
    m = _ISO.match(s)
    if not m:
        return epoch_iso(s)
    k = s[:13]
    base = _hour_cache.get(k)
    if base is None:
        base = _hour_cache[k] = calendar.timegm((int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)), 0, 0, 0, 0, 0))
    return base + int(m.group(5)) * 60 + int(m.group(6))


def jqnum(x):
    """Integral floats as ints, the way jq prints them (0 not 0.0), so the files read the same."""
    if isinstance(x, float) and x.is_integer() and abs(x) < 1e17:
        return int(x)
    if isinstance(x, dict):
        return {k: jqnum(v) for k, v in x.items()}
    if isinstance(x, list):
        return [jqnum(v) for v in x]
    return x


def items(x):
    """jq's `.[]` over an array or an object's values."""
    if isinstance(x, list):
        return x
    if isinstance(x, dict):
        return list(x.values())
    raise ValueError("cannot iterate over %r" % (x,))


# ---------- events ----------
def unique_events(evs):
    """jq's `unique_by([.t, .kind])`: sorted, the first of each equal pair kept."""
    out, last = [], object()
    for e in sorted(evs, key=lambda e: (_order(e.get("t")), _order(e.get("kind")))):
        k = (_order(e.get("t")), _order(e.get("kind")))
        if k != last:
            out.append(e)
            last = k
    return out


def _log(path):
    """Objects from a JSON-lines log (jq -c '{t, ...}' over it)."""
    return [x for x in read_jsonl(path) if isinstance(x, dict)]


def _number_lines(path):
    """awk '/^[0-9]+$/' over a file of epoch seconds."""
    try:
        with open(path) as f:
            return [int(l.rstrip("\n")) for l in f if re.match(r"^[0-9]+$", l.rstrip("\n"))]
    except OSError:
        return []


def collect_events(d=None, hist=HIST, boottime=None):
    """Restarts, repairs, switches (ours and Bloom's), Darkbloom starts (from its own job history,
    which also catches restarts done by hand) and boots, as {t, kind} (not yet de-duplicated)."""
    d = d or DIR
    ev = [{"t": x.get("t"), "kind": "restart"} for x in _log(os.path.join(d, "watchdog.log"))]
    ev += [{"t": x.get("t"), "kind": "repair"} for x in _log(os.path.join(d, "repair.log"))]
    ev += [{"t": x.get("t"), "kind": "switch"} for x in _log(os.path.join(d, "switcher.log")) if x.get("dry") is not True]
    ev += [{"t": t, "kind": "switch"} for t in _number_lines(os.path.join(d, "agent-switches.log"))]
    ev += [{"t": t, "kind": "restart"} for t in _number_lines(os.path.join(d, "agent-restart.t"))]
    h = read_usage_history(hist)
    try:
        # jq: [.[].sessionStartedAt | floor] | unique[]; one bad value and jq gives none at all
        ev += [{"t": t, "kind": "start"} for t in sorted(set(math.floor(x["sessionStartedAt"]) for x in items(h)))]
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    if boottime is None:
        try:
            boottime = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True).stdout
        except OSError:
            boottime = ""
    m = re.search(r"\{ sec = ([0-9]+)", boottime or "")
    if m:
        ev.append({"t": int(m.group(1)), "kind": "boot"})
    return ev


# ---------- the numbers ----------
def build(now, jobs, st, nh, up, el, events, cands=None, minown=MIN_OWN_HOURS, minband=MIN_BAND_HOURS):
    """insights.json from: jobs (jobs_db.export rows), st (status.jsonl rows), nh (network-history
    rows), up (unpaid-jobs.json), el (the last 2000 estimates-log rows) and the raw events.
    st and nh are filtered to the last 15 days here, as insights.sh did while reading them."""
    cands = candidates() if cands is None else cands
    H = hr(now)
    since = now - 15 * 86400
    st = [x for x in st if gt(x.get("t"), since)]
    nh = [x for x in nh if gt(x.get("t"), since)]
    J = []
    for j in jobs:
        if j["model"] == "base_reward":
            continue
        t = ts(j["created_at"])
        if t >= since:
            J.append({"t": t, "model": j["model"], "usd": j["amount_micro_usd"] / 1e6})

    # Pay per hour per model, and per hour in total. (Dicts keep jq's key order: hours ascending.)
    byh = {}
    for j in J:
        byh.setdefault(hr(j["t"]), []).append(j)
    pay = {}
    for h in sorted(byh):
        grp = byh[h]
        bym = {}
        for j in grp:
            bym.setdefault(j["model"], []).append(j["usd"])
        pay[jkey(h)] = {"total": sum(j["usd"] for j in grp), "jobs": len(grp),
                        "by": {m: sum(bym[m]) for m in sorted(bym)}}

    # Online hours and models loaded per hour, from the 5-minute status checks.
    byh = {}
    for x in st:
        byh.setdefault(hr(x["t"]), []).append(x)
    hours = {}
    for h in sorted(byh):
        grp = byh[h]
        n = len(grp)
        on = sum(1 for x in grp if x.get("running") is True)
        cnt = {}
        for x in grp:
            for m in alt(x.get("warm"), []):
                cnt[m] = cnt.get(m, 0) + 1
        hours[jkey(h)] = {"online": on * 2 >= n and n >= 3,
                          "warm": [m for m in sorted(cnt) if cnt[m] * 2 >= n],
                          "clean": len(cnt) == 1 and not any(gt(x.get("sandbox"), 0) for x in grp)}

    # Network per model per hour: busy share and pay per Mac per hour.
    byh = {}
    for x in nh:
        byh.setdefault(hr(x["t"]), []).append(x)
    net = {}
    for h in sorted(byh):
        vals = {}
        for x in byh[h]:
            for k, v in x["m"].items():
                vals.setdefault(k, []).append(v)
        net[jkey(h)] = {k: {"busy": mean([v[0] / max1(v[1]) for v in vals[k]]), "per_h": mean([v[2] / 24 for v in vals[k]])}
                        for k in sorted(vals)}
    netnow = alt(nh[-1] if nh else None, {"m": {}})
    online7 = [k for k, v in hours.items() if v["online"] and H - 168 <= int(k) < H]
    warm_now = alt(g(hours, jkey(H), "warm"), [])

    # 1. Estimates. Only clean, recent hours count, and the load is the last hour's average: old
    # hours and one-sample dips made the pick change 20 times in a week (audit, 2026-12-23).
    def own(m):
        return [{"h": k, "usd": alt(g(pay, k, "by", m), 0), "busy": g(net, k, m, "busy"), "net_h": g(net, k, m, "per_h")}
                for k, v in hours.items() if v["online"] and v["clean"] and m in v["warm"] and H - OWN_DAYS * 24 <= int(k) < H]

    def last_run(m):
        return max([x["t"] for x in st if m in alt(x.get("warm"), [])], default=None)

    recent = [x["m"] for x in nh if x["t"] > now - 3600]

    models = sorted(set(list(cands) + list(warm_now)))
    owns = {m: own(m) for m in models}
    # Scale: this Studio vs the network, on the model with the most served hours (first of a tie).
    refs = sorted([(m, o) for m, o in owns.items() if len(o) >= minown], key=lambda e: -len(e[1]))
    scale = None
    if refs:
        r = [x for x in refs[0][1] if x["net_h"] is not None and x["net_h"] > 0]
        if len(r) >= minown:
            scale = min(max(sum(x["usd"] for x in r) / sum(x["net_h"] for x in r), 0.25), 4)
    est = []
    for m in models:
        o = owns[m]
        x = alt(g(netnow, "m", m), [0, 0, 0])
        nn = {"busy": alt(mean([y[m][0] / max1(y[m][1]) for y in recent if m in y]), x[0] / max1(x[1])), "per_h": x[2] / 24}
        b = band(nn["busy"])
        ob = [y for y in o if y["busy"] is not None and band(y["busy"]) == b]
        if len(o) >= minown:
            use = ob if len(ob) >= minband else o
            u = [y["usd"] for y in use]
            e = {"model": m, "usd_per_hour": r6(mean(u)), "low": r6(pct(u, 0.1)), "high": r6(pct(u, 0.9)),
                 "source": "this Studio", "confidence": "good", "hours": len(use),
                 "band": b if len(ob) >= minband else "all"}
        elif scale is not None and nn["per_h"] > 0:
            e = {"model": m, "usd_per_hour": r6(nn["per_h"] * scale), "low": r6(nn["per_h"] * scale * 0.5),
                 "high": r6(nn["per_h"] * scale * 1.5), "source": "network, scaled to you", "confidence": "fair",
                 "hours": len(o), "band": b, "scale": jround(scale * 100) / 100}
        elif nn["per_h"] > 0:
            e = {"model": m, "usd_per_hour": r6(nn["per_h"]), "low": r6(nn["per_h"] * 0.25), "high": r6(nn["per_h"] * 2),
                 "source": "network", "confidence": "rough", "hours": len(o), "band": b}
        else:
            e = {"model": m, "usd_per_hour": None, "source": "no data", "confidence": "none", "hours": len(o)}
        e["network_busy_pct"] = jround(nn["busy"] * 100)
        e["loaded"] = m in warm_now
        e["tested"] = len(o) >= minown          # enough recent hours here to compare it with another model
        e["last_run"] = last_run(m)
        est.append(e)
    est.sort(key=lambda e: -alt(e["usd_per_hour"], -1))      # stable, like jq's sort_by

    # 2. Pulse
    last60 = alt(jsum(j["usd"] for j in J if j["t"] > now - 3600), 0)
    oh = [{"h": int(k), "usd": alt(g(pay, k, "total"), 0)} for k in online7]
    hod = local("%H", now)
    same = [x["usd"] for x in oh if local("%H", x["h"] * 3600) == hod]
    if len(same) >= 3:
        u = {"usual": median(same), "basis": "this hour of day"}
    else:
        u = {"usual": median([x["usd"] for x in oh]), "basis": "any hour"}
    usual = alt(u["usual"], 0)
    ratio = last60 / usual if usual > 0 else None
    if ratio is None:
        rating = "Learning"
    elif ratio < 0.5:
        rating = "Quiet"
    elif ratio < 0.85:
        rating = "Slow"
    elif ratio < 1.2:
        rating = "Normal"
    elif ratio < 2:
        rating = "Busy"
    else:
        rating = "On fire"

    # 3. Day replay: last 14 local days, hour by hour.
    unp = {}
    for x in items(up):
        k = jkey(hr(x["completed_at"]))
        c = unp.setdefault(k, {"n": 0, "expected": 0})
        c["n"] += 1
        c["expected"] += 1 if x.get("expected") is not None else 0
    rows = []
    for h in range(H - 14 * 24 + 1, H + 1):
        k = jkey(h)
        rows.append({"day": local("%Y-%m-%d", h * 3600), "hour": int(local("%H", h * 3600)), "t": h * 3600,
                     "usd": r6(alt(g(pay, k, "total"), 0)), "jobs": alt(g(pay, k, "jobs"), 0),
                     "by": {m: r6(v) for m, v in alt(g(pay, k, "by"), {}).items()},
                     "unpaid": alt(g(unp, k, "n"), 0), "unpaid_expected": alt(g(unp, k, "expected"), 0),
                     "online": g(hours, k, "online"), "warm": alt(g(hours, k, "warm"), [])})
    byday = {}
    for r in rows:
        byday.setdefault(r["day"], []).append(r)
    days = [{"day": dd, "usd": r6(sum(r["usd"] for r in byday[dd])), "jobs": sum(r["jobs"] for r in byday[dd]),
             "unpaid": sum(r["unpaid"] for r in byday[dd]),
             "hours": [{k: v for k, v in r.items() if k != "day"} for r in byday[dd]]}
            for dd in sorted(byday)]

    # 4. Scores
    onN = len(online7)
    workN = sum(1 for k in online7 if alt(g(pay, k, "jobs"), 0) > 0)
    sc = []
    for e in el:
        h = e.get("h")
        if not (gt(H, h) and ge(h, H - 168) and alt(g(hours, jkey(h), "online"), False)):
            continue
        a = alt(g(pay, jkey(h), "by", e.get("model")), 0)
        u_ = e.get("usd_per_hour")
        sc.append({"in_range": ge(a, e.get("low")) and le(a, e.get("high")),
                   "within2x": gt(u_, 0) and a >= u_ / 2 and a <= u_ * 2})

    cut = (H - 14 * 24 + 1) * 3600
    return jqnum({
        "at": now,
        "estimates": est,
        "scale": scale,
        "pulse": {"last_60_min": r6(last60), "usual": r6(usual), "basis": u["basis"],
                  "ratio": jround(ratio * 100) / 100 if ratio is not None else None, "rating": rating},
        "days": days,
        "events": [e for e in unique_events(events) if ge(e.get("t"), cut)],
        "scores": {"online_hours_7d": onN, "hours_with_work_7d": workN,
                   "work_pct_7d": jround(100 * workN / onN) if onN > 0 else None,
                   "estimates_checked": len(sc),
                   "in_range_pct": jround(100 * sum(1 for x in sc if x["in_range"]) / len(sc)) if sc else None,
                   "within_2x_pct": jround(100 * sum(1 for x in sc if x["within2x"]) / len(sc)) if sc else None}})


def log_entries(out, h):
    """This hour's estimate for each loaded model, for estimates-log.jsonl."""
    return [{"h": h, "model": e["model"], "usd_per_hour": e["usd_per_hour"], "low": e.get("low"), "high": e.get("high"),
             "source": e["source"]}
            for e in out["estimates"] if e["loaded"] and e["usd_per_hour"] is not None]


def main():
    now = int(os.environ.get("INSIGHTS_NOW") or time.time())
    open(ESTLOG, "a").close()
    try:
        con = jobs_db.connect(this_mac=True)
        jobs = jobs_db.export(con, since=now - 15 * 86400)
        con.close()
    except Exception as e:                       # the advisor reports it; insights carries on
        sys.stderr.write("insights.py: job database: %s\n" % e)
        jobs = []
    # No unpaid-jobs record yet (a fresh install, or the file was lost) just means no unpaid
    # jobs to show. (insights.sh stopped the whole run there and kept a stale insights.json;
    # changed 2026-11-12.)
    up = read_json(os.path.join(DIR, "unpaid-jobs.json"))
    if not isinstance(up, list):
        up = []
    # entries without a numeric time are skipped (one used to stop insights for good; QA 2026-11-12)
    up = [x for x in up if isinstance(x, dict) and isnum(x.get("completed_at"))]
    with open(ESTLOG) as f:
        lines = f.read().splitlines()
    el = []
    for l in lines[-2000:]:
        if l.strip():
            try:
                v = json.loads(l)
            except ValueError:
                continue
            if isinstance(v, dict):          # a stray non-object line used to stop insights for good
                el.append(v)
    out = build(now, jobs, [x for x in read_jsonl(os.path.join(DIR, "status.jsonl")) if isnum(x.get("t"))], clean_network_history(read_jsonl(os.path.join(DIR, "network-history.jsonl"))),
                up, el, collect_events())
    write_json_atomic(OUT, out, pretty=True)

    # Log this hour's estimate for each loaded model once, so later runs can score it
    # against what the hour actually paid.
    H = hr(now)
    seen = False
    for l in lines:
        try:
            v = json.loads(l)
        except ValueError:
            continue
        if isinstance(v, dict) and v.get("h") == H:
            seen = True
            break
    if not seen:
        lines += [json.dumps(e, separators=(",", ":"), ensure_ascii=False) for e in log_entries(out, H)]
        with open(ESTLOG + ".tmp", "w") as f:
            f.write("".join(l + "\n" for l in lines[-5000:]))
        os.replace(ESTLOG + ".tmp", ESTLOG)
    return 0


if __name__ == "__main__":
    sys.exit(main())
