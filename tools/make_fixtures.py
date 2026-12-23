#!/usr/bin/env python3
"""Makes the snapshot tests' inputs: a made-up Mac and account, the same every time (fixed seed).

    python3 tools/make_fixtures.py             write the made-up inputs
    python3 tools/make_fixtures.py expected    then save what the current code makes of them

Nothing here comes from a real account. What stays as it was in fixtures/pages/in is Darkbloom's public
data: network/*.json (its model list, prices and activity) and news/ (its release notes).
Only run "expected" after checking that a changed page is meant to change: it is what the tests compare with."""
import importlib
import json
import os
import random
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import testenv  # noqa: E402,F401
P, I, A = (os.path.join(ROOT, "fixtures", d) for d in ("pages", "insights", "agent_sessions"))
TZ = "America/New_York"
GEMMA, NEMO, QWEN = "gemma-4-26b-qat-4bit", "nvidia-nemotron-3.5-super", "EigenLabs/Qwen3.8-27B-4bit-mtp"
MAC12, MAC8, LIN4, LIN8 = ("sandbox:macos-arm64-12cpu-32gb", "sandbox:macos-arm64-8cpu-16gb",
                           "sandbox:linux-arm64-4cpu-16gb", "sandbox:linux-arm64-8cpu-32gb")
NOW = 1794525945                       # the moment the public data in network/ was read
R = random.Random(20261223)
CHECKS = ("version", "running", "connected", "authorized", "model", "cache", "sandbox", "paid")


def iso(t, us=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".%06dZ" % (R.randrange(10 ** 6) if us is None else us)


def hexes(n):
    return "%0*x" % (n, R.getrandbits(4 * n))


def uuid():
    h = hexes(32)
    return "-".join((h[:8], h[8:12], "4" + h[13:16], "a" + h[17:20], h[20:]))


def write(path, obj, lines=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        if lines:
            f.write("".join((o if isinstance(o, str) else json.dumps(o, separators=(",", ":"))) + "\n" for o in obj))
        else:
            json.dump(obj, f, separators=(",", ":"))
            f.write("\n")


def read(path):
    with open(path) as f:
        return json.load(f)


def model_jobs(start, end, per_hour):
    """[t, model, micro-dollars, tokens in, tokens out], oldest first; busier in the afternoon."""
    out, t = [], start
    while t < end:
        hour = time.localtime(t).tm_hour
        t += R.expovariate(per_hour * (1.6 if 12 <= hour < 20 else 0.7) / 3600)
        tin, tout = int(R.lognormvariate(5.2, 0.9)) + 4, int(R.lognormvariate(4.6, 0.8)) + 1
        out.append([int(t), NEMO if R.random() < 0.02 else GEMMA, max(1, round(tin * 0.03 + tout * 0.33)), tin, tout])
    return [j for j in out if j[0] < end]


def ci_jobs(start, end, every):
    """Made-up Sandbox CI jobs: (job, pay row time, model, micro-dollars)."""
    out, t = [], start
    while True:
        t += R.expovariate(1 / every)
        if t >= end - 2000:
            return out
        kind = R.choices((MAC12, LIN8, LIN4, MAC8), (62, 22, 14, 2))[0]
        secs = R.uniform(240, 900) if kind in (MAC12, MAC8) else R.uniform(20, 400)
        rate = {MAC12: 700, MAC8: 420, LIN8: 95, LIN4: 45}[kind]
        job = {"worker": uuid(), "profile": "macos_arm64" if "macos" in kind else "linux_arm64",
               "vm": round(t, 3), "start": round(t + R.uniform(1, 25), 3)}
        job["end"] = round(job["start"] + secs, 3)
        out.append((job, int(job["end"] + R.uniform(2, 30)), kind, round(secs * rate)))


def snapshots(start, end, sessions, gap):
    out, t = [], start
    while t < end:
        live = [s for s in sessions if s["from"] <= t < s["to"]]
        out.append({"t": int(t), "open": [{"alloc": s["alloc"], "session": s["session"]} for s in live], "macos_free": 0 if live else 1,
                    "macos_total": 1, "linux_free": 1, "jobs_running": 0, "accepting": True})
        t += gap + R.uniform(-6, 6)
    return out


def sessions(start, n, apart):
    out = []
    for i in range(n):
        a = start + i * apart + R.uniform(0, apart / 3)
        b = a + R.uniform(1500, 7200)
        size = R.choice((("c4-m8", 90), ("c8-m16", 170)))
        out.append({"alloc": "as-" + hexes(32), "session": "sbx-" + hexes(32), "from": a, "to": b,
                    "model": "sandbox:mac-" + size[0], "micro": round((b - a) * size[1])})
    return out


def agent_inputs():
    d, now = os.path.join(A, "in"), 1794526749
    ss = sessions(now - 6 * 86400, 7, 72000)
    ci = ci_jobs(now - 7 * 86400, now, 3300)
    pays = [{"id": 0, "job_id": "sandbox:sbx_" + j["worker"], "model": m, "amount_micro_usd": usd, "created_at": iso(t)} for j, t, m, usd in ci]
    pays += [{"id": 0, "job_id": "sandbox:sbx_%s.%s" % (s["session"], s["alloc"]), "model": s["model"], "amount_micro_usd": s["micro"],
              "created_at": iso(s["to"] - 60)} for s in ss]
    pays.sort(key=lambda p: p["created_at"])
    for i, p in enumerate(pays):
        p["id"] = 1000 + 7 * i
    write(os.path.join(d, "pays.json"), pays)
    write(os.path.join(d, "sandbox-jobs.json"), [c[0] for c in ci])
    snaps = [s for x in ss[1:] for s in snapshots(x["from"] - 900, x["to"] + 900, ss, 330)]
    write(os.path.join(d, "agent-snapshots.jsonl"), snaps, lines=True)
    write(os.path.join(d, "agent-sessions.json"), [])
    write(os.path.join(d, "sandbox.json"), {"state": "ready", "jobs_running": 0, "accepting": True,
                                            "slots": {"linux": {"free": 1, "total": 1}, "macos": {"free": 1, "total": 1}}})
    h = now // 3600 * 3600
    write(os.path.join(d, "network", "sandbox.json"), {"last_24h": {"jobs": 2800}, "series": {"hourly": {"buckets": [
        {"start": h - 3600 * (47 - i), "macos_jobs": R.randrange(0, 90)} for i in range(48)]}}})
    write(os.path.join(A, "logs", "agent.log"), ["darkbloom-sandbox info agent_session_worker_started allocation_id=as-00aa11 session_id=sbx-00ff22 vcpus=4"], lines=True)
    loads = sorted(R.uniform(now - 5 * 86400, now) for _ in range(120)) + [s["to"] + 40 for s in ss]
    os.environ["TZ"] = TZ
    time.tzset()
    write(os.path.join(A, "logs", "provider.log"), [time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(t)) + " info darkbloom.WeightHasher: Weight hash for m"
                                                    for t in sorted(loads)], lines=True)
    write(os.path.join(A, "logs", "usage-history.json"), [{"completedAt": round(now - 3 * i - R.random(), 3)} for i in range(1500, 0, -1)])
    write(os.path.join(A, "meta.json"), {"now": now, "tz": TZ})


def insights_inputs():
    d, now = os.path.join(I, "in"), 1794526870
    start = now - 10 * 86400
    jobs = [[t, m, 90 * a, 0, 0] for t, m, a, _, _ in model_jobs(start, now - 20, 9)] + [[t, m, a, 0, 0] for _, t, m, a in ci_jobs(start, now, 5200)]
    write(os.path.join(d, "jobs.json"), [[5000 + 11 * i, j[1], j[2], iso(j[0])] for i, j in enumerate(sorted(jobs))])
    status, net, t = [], [], start
    while t < now - 60:
        day = (t - start) / 86400
        warm = [NEMO] if 3.2 < day < 3.6 else [] if R.random() < 0.05 or 5.0 < day < 5.4 else [GEMMA, NEMO] if day < 1 else [GEMMA]
        status.append({"t": int(t), "running": not 6.1 < day < 6.12, "warm": warm})
        net.append({"t": int(t), "m": {GEMMA: [R.randrange(5, 120), R.randrange(540, 610), round(R.uniform(0.3, 0.6), 3)],
                                       QWEN: [R.randrange(1, 40), R.randrange(90, 150), round(R.uniform(0.15, 0.4), 3)],
                                       NEMO: [R.randrange(0, 14), R.randrange(45, 60), round(R.uniform(0.08, 0.5), 3)]}})
        t += 660 + R.uniform(-8, 8)
    write(os.path.join(d, "status.jsonl"), status, lines=True)
    write(os.path.join(d, "network-history.jsonl"), net, lines=True)
    h = now // 3600
    write(os.path.join(d, "estimates-log.jsonl"), [
        {"h": h - i, "model": m, "usd_per_hour": round(R.uniform(lo, hi), 6), "low": round(lo * 0.6, 6), "high": round(hi * 1.3, 6), "source": src}
        for i in range(60, 0, -1) for m, lo, hi, src in ((GEMMA, 0.05, 0.12, "this Studio"), (NEMO, 0.02, 0.06, "network"), (QWEN, 0.02, 0.05, "network"))], lines=True)
    write(os.path.join(d, "unpaid-jobs.json"), [{"model": GEMMA, "completed_at": int(now - 86400 * R.uniform(0.2, 9)),
                                                 "expected": "restart, reload or switch" if R.random() < 0.2 else None} for _ in range(160)])
    write(os.path.join(d, "events.json"), [{"t": now - 8 * 86400, "kind": "restart"}, {"t": now - 16000, "kind": "start"}, {"t": now - 78000, "kind": "boot"}])
    write(os.path.join(I, "meta.json"), {"now": now, "tz": TZ})


def pages_inputs():
    d, upd = os.path.join(P, "in"), NOW - 157
    old = read(os.path.join(d, "data.json"))
    first = NOW - 10 * 86400
    ci = ci_jobs(first, NOW, 3400)
    ss = sessions(NOW - 7 * 86400, 6, 90000)
    # early days in bigger lumps, the last two in full: enough for every page at a tenth of the size
    jobs = [[t, m, 40 * a, i, o] for t, m, a, i, o in model_jobs(first, NOW - 2 * 86400, 7)] + model_jobs(NOW - 2 * 86400, upd - 5, 90)
    jobs += [[t, m, a, 0, 0] for _, t, m, a in ci] + [[int(s["to"]), s["model"], s["micro"], 0, 0] for s in ss]
    jobs += [[first + 21600 * i, "base_reward", R.randrange(1500, 4200), 0, 0] for i in range(1, 38)]
    jobs.sort()
    by = {}
    for t, m, a, _, _ in jobs:
        by.setdefault(m, [0, 0])
        by[m][0] += a
        by[m][1] += 1
    usd = sum(v[0] for v in by.values()) / 1e6
    ids = sorted(by)
    names = ["%s-%s-%d" % (R.choice(("amber", "brisk", "calm", "dusty", "eager", "fuzzy", "gentle", "hollow")),
                           R.choice(("heron", "badger", "maple", "comet", "walrus", "pebble", "lynx", "tulip")), R.randrange(1000, 9999)) for _ in range(100)]

    def board(window, top, me):
        rows = sorted((round(top * R.uniform(0.12, 1), 6) for _ in range(50)), reverse=True)
        out = [{"rank": i + 1, "name": names[i if window == "24h" else i + 50], "usd": u, "work": round(u * 0.97, 6), "reward": round(u - round(u * 0.97, 6), 6)}
               for i, u in enumerate(rows)]
        out[me]["name"] = "example-otter-1000"
        return {"window": window, "updated_at": iso(NOW - 400, 0)[:19] + "Z", "top": out, "cutoff": {"rank": 50, "usd": rows[-1]}}

    status, power, t = [], [], NOW - 600 * 345
    while len(status) < 600:
        away = NOW - 78300 < t < NOW - 77800
        status.append({"t": int(t), "running": not away, "eligible": not away, "sandbox": 1 if any(s["from"] <= t < s["to"] for s in ss) else 0,
                       "warm": [] if away else [GEMMA], "requests": 400 + 20 * len(status), "thermal_warning": None})
        power.append({"t": int(t) + 20, "load": R.randrange(14, 38)})
        t += 345
    status[-1]["t"] = upd
    start = upd - 15240
    ok = {k: {"ok": True, "why": None} for k in CHECKS}
    log = [{"t": NOW - 86400 * i, "pick": GEMMA, "why": "Gemma 4 26B already pays most (~$0.090/h)", "running_model": m, "bg": b, "bg_phase": p, "agree": g}
           for i, m, b, p, g in ((6, GEMMA, NEMO, "confirming", False), (4, GEMMA, GEMMA, "watching", True), (2, None, NEMO, "confirming", False), (1, GEMMA, None, None, None))]
    paid = round(sum(j[2] for j in jobs if j[0] > upd - 3600) / 1e6, 3)
    n10, n60 = (sum(1 for j in jobs if j[0] > upd - s) for s in (600, 3600))
    data = {
        "updated": upd, "earnings_ok": True, "balance": {"balance_usd": round(usd, 6), "withdrawable_usd": round(usd, 6)},
        "totals": {"usd": round(usd, 6), "jobs": len(jobs), "first_job": jobs[0][0], "by_model": [{"model": m, "usd": round(by[m][0] / 1e6, 6), "jobs": by[m][1]} for m in ids]},
        "models": ids, "jobs": jobs, "status": status, "watchdog": {"restarts": [], "stalled": [], "repairs": []},
        "audit": {"at": upd, "window_min": 120, "checked": 180, "missing": 0, "expected": 0, "expected_by_reason": [], "unexplained": 0,
                  "unexplained_pct": 0, "missing_usd": 0, "missing_by_model": []},
        "ups": {"t": upd + 21, "status": "OL", "charge": 100, "runtime": 5200, "load": 22, "note": "ok: OL, 100%"},
        "network": old["network"], "enabled": [GEMMA], "autopilot": {"state": "off", "previous": "waiting", "since": first, "detail": "off"},
        "leaderboard": {"24h": board("24h", 25, 17), "7d": board("7d", 150, 21)},
        "homelab": {"backups": [{"name": "NAS backup", "at": "2026-11-12 03:30:10", "file": "nas-20261112-0330.tar.zst", "size": "50M"},
                                {"name": "Pi backup", "at": "2026-11-12 03:15:10", "file": "pi-20261112-0315.tar.gz", "size": "4.0K"}],
                    "helper": {"name": "Helper", "last": {"at": "2026-11-12 17:22:10", "what": "dashboard"}, "today": 120, "refused_today": 0}},
        "darkbloom_version": "0.10.12",
        "goals": {"studio_price": 4000, "second_mac_price": 4000, "watts": 150, "kwh_rate": 0.15,
                  "benchmark": {"usd_per_hour": 0.08, "label": "Best model on an M5 Max 128 GB", "source": "made up"}},
        "sandbox": {"state": "ready", "jobs_running": 0, "accepting": True, "version": "1.3.10", "slots": {"linux": {"free": 1, "total": 1}, "macos": {"free": 1, "total": 1}},
                    "host_id": uuid(), "detail": "Ready for jobs (free slots: Linux 1 of 1, macOS 1 of 1)", "held": False, "agent_session": False,
                    "ended_at": upd - 4000, "model_loaded_at": upd - 3900, "active": False},
        "manager": "bloomgauge", "bloomgauge_mode": "best", "quiet": [],
        "insights": read(os.path.join(I, "expected", "insights.json")),
        "advisor": {
            "now": {"updated": upd + 26, "version": "0.10.12", "uptime": "4h14m", "running": True, "eligible": True, "loaded": [GEMMA], "jobs_10m": n10, "jobs_60m": n60,
                    "last_job_at": jobs[-1][0], "paid_60m": paid, "pulse": "Quiet", "expected_per_hour": 0.09, "manager": "BloomGauge", "bloomgauge": {"running": True, "mode": "best"}},
            "why": {"level": "ok", "headline": "Earning normally", "checks": [
                {"id": "running", "level": "ok", "label": "Darkbloom is running", "detail": "up 4h14m"}, {"id": "approved", "level": "ok", "label": "Approved for jobs"},
                {"id": "loaded", "level": "ok", "label": "Model loaded", "detail": "Gemma 4 26B"},
                {"id": "jobs", "level": "ok", "label": "Getting jobs", "detail": "%d in the last 10 min, %d in the last hour" % (n10, n60)},
                {"id": "unpaid", "level": "ok", "label": "Jobs are being paid", "detail": "0% unpaid in the last 2 h"}]},
            "shadow": {"pick": GEMMA, "why": "Gemma 4 26B already pays most (~$0.090/h)", "expected": 0.09, "running": [GEMMA],
                       "bloomgauge": {"model": GEMMA, "phase": "watching", "reason": "Running the recommended model Gemma 4 26B (made up).", "at": upd + 22},
                       "agree": True, "agree_pct_24h": 95, "checks_24h": 240, "changes_24h": 0, "log": log},
            "peers": old["advisor"]["peers"]},
        "switcher": {"current": "", "best": QWEN, "scores": {NEMO: 0.1, QWEN: 0.35}, "loaded_min": 0, "switches_24h": 0, "last": None, "action": "hold",
                     "why": "standing down: BloomGauge picks the models", "log": []}}
    write(os.path.join(d, "data.json"), data)
    write(os.path.join(d, "sandbox-jobs.json"), [c[0] for c in ci])
    write(os.path.join(d, "agent-sessions.json"), read(os.path.join(A, "expected", "agent-sessions.json")))
    days = [time.strftime("%Y-%m-%d", time.localtime(NOW - 86400 * i)) for i in range(5, -1, -1)]
    write(os.path.join(d, "balance-history.json"), {k: round(usd * (0.5 + 0.1 * i), 6) for i, k in enumerate(days)})
    write(os.path.join(d, "power-history.jsonl"), power, lines=True)
    write(os.path.join(d, "network-health.json"), {"status": "ok", "since": None, "why": None, "baseline": 1600, "code": "200", "warm": 1590, "checked": NOW - 16})
    vs = [("0.10.10", first), ("0.10.11", first + 4 * 86400), ("0.10.12", start)]
    write(os.path.join(d, "versions.json"), [{"v": v, "from": t} for v, t in vs])
    ev = lambda t, kind, a=None, b=None, detail=None: {"t": t, "kind": kind, "from": a, "to": b, "detail": detail}  # noqa: E731
    host = data["sandbox"]["host_id"]
    write(os.path.join(d, "changes.jsonl"), sorted([
        ev(first, "darkbloom", None, "0.10.10"), ev(first + 9000, "restart"), ev(first + 86400, "host", None, host, "Sandbox enrolled"),
        ev(vs[1][1], "darkbloom", "0.10.10", "0.10.11"), ev(NOW - 78000, "macos", "27.2", "27.2.1", "installed with the restart"),
        ev(NOW - 77500, "sandbox_down", "ready", "error", "Not connected to the plane; it keeps trying"),
        ev(NOW - 77000, "sandbox_up", "error", "ready", "down 8 min"), ev(NOW - 19000, "addon", "1.3.9", "1.3.10"),
        ev(start, "darkbloom", "0.10.11", "0.10.12"), ev(NOW - 6700, "network_down", None, "503", "Every public Darkbloom address answered 503"),
        ev(NOW - 6600, "network_up", None, None, "Darkbloom answering again")], key=lambda e: e["t"]), lines=True)
    write(os.path.join(d, "release-checks.json"), [
        {"t": t, "kind": k, "from": a, "to": b, "started": t + 60, "status": "passed", "links": ok, "late": False, "checked": t + 700, "passed_at": t + 700}
        for t, k, a, b in ((NOW - 78000, "macos", "27.2", "27.2.1"), (NOW - 19000, "addon", "1.3.9", "1.3.10"), (start, "darkbloom", "0.10.11", "0.10.12"))])
    ts = lambda s: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW - s))  # noqa: E731
    write(os.path.join(d, "control.log"), [
        ts(200000) + " owner@example.com (dashboard): quiet 1 min", ts(200000) + " owner@example.com (dashboard): quiet 1 min -> ok: }",
        ts(190000) + " owner@example.com (dashboard): refresh", ts(189993) + " owner@example.com (dashboard): refresh -> ok: dashboard data refreshed",
        ts(150000) + " denied GET /api/live from no Tailscale login (127.0.0.1)", ts(90000) + " denied GET / from visitor@example.com (127.0.0.1)",
        ts(80000) + " owner@example.com (dashboard): quiet off -> ok: quiet mode ended", ts(1700) + " control server started on 127.0.0.1:8790"], lines=True)
    write(os.path.join(d, "collect.err"), [], lines=True)
    write(os.path.join(d, "web", "unpaid.json"), sorted((
        [int(NOW - 86400 * R.uniform(0.2, 9)), GEMMA, R.randrange(20, 900), R.randrange(5, 300), "restart, reload or switch" if R.random() < 0.2 else None, None, uuid()]
        for _ in range(160)), key=lambda r: -r[0]))
    write(os.path.join(P, "meta.json"), {"now": NOW, "tz": TZ})


def expected(which):
    """What the current code makes of the inputs, by running the tests' own steps."""
    import test_agent_sessions
    import test_insights
    import test_pages
    from unittest import mock
    tmp = tempfile.mkdtemp()
    try:
        if which == "insights":
            S = test_insights.Snapshot
            S.setUpClass()
            shutil.copytree(os.path.join(I, "in"), tmp, dirs_exist_ok=True)
            ins, db = test_insights.insights, test_insights.jobs_db
            con = db.connect(os.path.join(tmp, "darkbloom.db"))
            db.import_rows(con, S.jobs)
            con.close()
            with mock.patch.dict(os.environ, {"JOBS_DB": os.path.join(tmp, "darkbloom.db"), "INSIGHTS_NOW": str(S.meta["now"])}), \
                    mock.patch.object(ins, "DIR", tmp), mock.patch.object(ins, "OUT", os.path.join(tmp, "insights.json")), \
                    mock.patch.object(ins, "ESTLOG", os.path.join(tmp, "estimates-log.jsonl")), mock.patch.object(ins, "collect_events", lambda: S.events), \
                    mock.patch.object(ins, "CANDIDATES", test_insights.SNAPSHOT_CANDS):
                assert ins.main() == 0
            names = ("insights.json", "estimates-log.jsonl")
            src, dst = tmp, os.path.join(I, "expected")
        elif which == "agent":
            d = os.path.join(tmp, "dash")
            shutil.copytree(os.path.join(A, "in"), d)
            meta, logs = read(os.path.join(A, "meta.json")), os.path.join(A, "logs")
            with mock.patch.dict(os.environ, {"TZ": TZ, "DASH_DIR": d, "JOBS_DB": os.path.join(tmp, "jobs.db"), "AGENT_SESSIONS_NOW": str(meta["now"]),
                                              "SANDBOX_AGENT_LOG": os.path.join(logs, "agent.log"), "PROVIDER_LOG": os.path.join(logs, "provider.log"),
                                              "USAGE_HISTORY": os.path.join(logs, "usage-history.json")}):
                time.tzset()
                import dashlib
                import jobs_db
                importlib.reload(dashlib)
                mod = importlib.reload(test_agent_sessions.A)
                con = jobs_db.connect()
                jobs_db.import_rows(con, read(os.path.join(d, "pays.json")))
                con.close()
                assert mod.main() == 0
            names, src, dst = ("agent-sessions.json", "agent-snapshots.jsonl"), d, os.path.join(A, "expected")
        else:
            S = test_pages.Snapshot
            S.setUpClass()
            names, src, dst = [p + ".json" for p in S.pages.PAGES], os.path.join(S.tmp.name, "data"), os.path.join(P, "expected")
        for n in names:
            shutil.copy(os.path.join(src, n), os.path.join(dst, n))
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    os.environ["TZ"] = TZ
    time.tzset()
    if sys.argv[1:] in (["insights"], ["agent"], ["pages"]):
        expected(sys.argv[1])                       # one process each: the modules read their folder when loaded
    elif sys.argv[1:] == ["expected"]:
        for w in ("insights", "agent", "pages"):
            assert os.system("'%s' '%s' %s" % (sys.executable, os.path.abspath(__file__), w)) == 0
    else:
        insights_inputs(), agent_inputs()
        for w in ("insights", "agent"):             # the page inputs hold these two results
            assert os.system("'%s' '%s' %s" % (sys.executable, os.path.abspath(__file__), w)) == 0
        pages_inputs()
