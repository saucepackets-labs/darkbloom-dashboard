#!/usr/bin/env python3
"""advisor.py: run by collect.sh every 5 minutes on the Studio; writes advisor.json.
Python port of advisor.sh (2026-11-12; same output). Everything here only reads; nothing
restarts, switches or loads models.

  now:    one-glance state: what's loaded, jobs in the last 10 min, pay in the last hour,
          who manages, Darkbloom version and uptime
  why:    "Why not earning?": checks in order, each ok / info / warn / bad with a
          plain-English detail and what to do. The first bad, else warn, else info is the headline.
  shadow: our own model pick ("shadow manager"), from expected pay on this Studio
          (insights.json), with a rule against switching for small gains. Logged next to
          BloomGauge's pick so we can see how often we agree before taking control.
  peers:  other M5 Max Macs on the network right now, and what they run

Inputs collect.sh leaves in DIR: status.txt (darkbloom status), stats.json (public
/v1/stats), insights.json, audit.json, ups.json, sandbox.json, network-health.json,
release-checks.json, plus recent jobs from the job database (jobs_db.py), Darkbloom's own
usage history and BloomGauge's database (read-only).
ADVISOR_NOW overrides the clock (testing). Shadow rules: SHADOW_RATIO, SHADOW_MIN_GAIN,
SHADOW_DWELL_MIN, SHADOW_MAX_PER_DAY.
"""
import glob
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import settings  # noqa: E402
from dashlib import (DIR, HOME, alt, truthy, g, r3, jround, max_by, group_by, mins, local,  # noqa: E402
                     read_json, read_jsonl, write_json_atomic, short_advisor as short, epoch_iso, combo)
from dashlib import read_usage_history  # noqa: E402
import jobs_db  # noqa: E402
import sandbox_pay  # noqa: E402

OUT = os.path.join(DIR, "advisor.json")
SHLOG = os.path.join(DIR, "shadow-manager.jsonl")
HIST = os.path.join(HOME, ".darkbloom/usage-history.json")
WS_FILE = os.path.join(DIR, "windowserver-ports.json")
# macOS killed WindowServer at about 306,000 Mach ports on the one Mac where it was seen, which logged
# the user out and stopped Darkbloom. The true limit isn't published, so this is an estimate.
WS_KILL_AT = 300000
WS_WARN_AT = 150000
WS_BAD_AT = 250000
BGDB = os.path.join(HOME, "Library/Application Support/Bloom Dashboard Beta/history.sqlite3")

SHADOW_RATIO = float(os.environ.get("SHADOW_RATIO", 1.3))         # best must pay 1.3x the current model...
SHADOW_MIN_GAIN = float(os.environ.get("SHADOW_MIN_GAIN", 0.02))  # ...and at least $0.02/h more
SHADOW_DWELL_MIN = float(os.environ.get("SHADOW_DWELL_MIN", 60))  # stay on a pick at least an hour
SHADOW_MAX_PER_DAY = float(os.environ.get("SHADOW_MAX_PER_DAY", 4))
SANDBOX_OK = re.compile(r"^(ready|running|busy|starting|idle|draining|updating)?$")


def jstr(x):
    """A value the way jq's string interpolation writes it."""
    if x is None:
        return "null"
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def audit_window(audit):
    """How far back the pay audit actually looked ("2 h", "1 h 14 min")."""
    m = alt(g(audit, "window_min"), 120)
    return "%d h" % (m // 60) if m % 60 == 0 and m >= 60 else mins(m * 60)


ACTS = re.compile(r"darkbloom (restart|update|switch|sandbox setup)|\b[Rr]estart\b|[Rr]e-?enroll|[Ss]witching back")


def worded(c, manager):
    """A check's words for this Mac: its own name for "the Studio", and on a Mac that's only watched,
    advice to change something is addressed to whoever does manage it, so no one acts on it from here."""
    c = {k: settings.say(v) if k in ("label", "detail", "fix") and isinstance(v, str) else v for k, v in c.items()}
    if manager == "off" and c.get("level") != "ok" and ACTS.search(c.get("fix") or ""):
        c["fix"] = "For whoever manages this Mac (the dashboard only watches): " + c["fix"]
    return c


def reenroll():
    """How to bring Sandbox back when its key stopped working."""
    if settings.addon("control") is True:
        return "run ~/darkbloom-dash/backend/sandbox-reenroll.sh on the Studio and approve the code it shows. It keeps the slots and images."
    return "run darkbloom sandbox setup again with the same slots and disk, and approve the code it shows."


def usd(x):
    return "$" + jstr(r3(x))


def status_line(st, key):
    for l in st.splitlines():
        if l.startswith(key + ": "):
            return l[len(key) + 2:]
    return ""


def darkbloom_fix(st, key):
    """Darkbloom prints its own advice as an indented "→ fix: ..." line under some status lines."""
    ls = st.splitlines()
    for i, l in enumerate(ls):
        if l.startswith(key + ": ") and i + 1 < len(ls):
            m = re.match(r"\s+(?:→|->)\s*fix:\s*(.+)$", ls[i + 1])
            return m.group(1).strip() if m else ""
    return ""


def refusal(st, traffic):
    """The "Not approved for jobs" check, named by the reason Darkbloom gives. 2026-11-17:
    "App Attest verification did not complete (verifier_busy)", then (storage_busy): the
    coordinator's own checker was busy, so there is no macOS prompt to look for."""
    own = darkbloom_fix(st, "Traffic")
    m = re.search(r"App Attest verification did not complete \(([^)]+)\)", traffic)
    if m:
        return {"id": "approved", "level": "bad", "label": "Waiting on Darkbloom's App Attest check",
                "detail": "It's not you: Darkbloom's checker didn't finish verifying the Studio (" + m.group(1) + ")",
                "fix": "It retries on its own. If it lasts more than about 30 minutes, run darkbloom update, then darkbloom restart."}
    # 2026-11-20 6:45 PM: "not yet eligible (connected 21s ago; registration 5 since the provider
    # started; not authorized so far: app_attest_qualification_required)". Darkbloom's API blinked,
    # the Studio reconnected and had to pass App Attest again; approved within a minute.
    m = re.search(r"not yet eligible \(connected (\d+)([smh]) ago", traffic)
    if m:
        secs = int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]
        why = re.search(r"not authorized so far: ([a-z_]+)", traffic)
        why = " (" + why.group(1) + ")" if why else ""
        if secs < 10 * 60:
            return {"id": "approved", "level": "info", "label": "Reconnecting to Darkbloom",
                    "detail": "The connection to Darkbloom restarted %s ago and the Studio is being checked again%s" % (
                        "%ds" % secs if secs < 60 else "%d min" % (secs // 60), why),
                    "fix": "Nothing to do; it's usually approved again within a minute or two."}
        return {"id": "approved", "level": "bad", "label": "Not approved since reconnecting",
                "detail": "Connected to Darkbloom %d min ago but still not approved%s" % (secs // 60, why),
                "fix": (own[:1].upper() + own[1:]) if own else
                       "Check darkbloom status on the Studio. If it stays like this, darkbloom restart usually clears it."}
    fix = own[:1].upper() + own[1:] if own else \
        "Usually App Attest renewing. Check the Studio screen for a macOS approval prompt."
    return {"id": "approved", "level": "bad", "label": "Not approved for jobs", "detail": traffic, "fix": fix}


FLEET_NAMES = ("Macs connected", "Macs authorized for work")


def fleet(rows, now):
    """Is Darkbloom's network losing Macs? (2026-11-17: an outage from 9:41 PM took Macs ready to
    serve from ~1,650 to ~860; our per-model counts didn't move, so nothing here showed it.)
    rows: network-history rows; "n" is [Macs connected, Macs authorized], every 5 minutes.
    Rules after BloomGauge's network_health.py, scaled to 5-minute readings: the baseline is the
    median of the 2 hours before, leaving out readings during a problem; a problem starts at half
    the baseline on one reading or 0.8 on two in a row, and ends back at 0.9 on two in a row
    (BloomGauge still showed tonight's at 87%, 10 minutes in). Needs an hour of
    readings and at least 100 Macs. Returns the newest problem still open or ended < 30 min ago."""
    rs = [r for r in rows if isinstance(r, dict) and isinstance(r.get("t"), (int, float))
          and isinstance(r.get("n"), list) and len(r["n"]) == 2 and r["t"] >= now - 6 * 3600 and r["t"] <= now + 60]
    found = None
    for i in (1, 0):                                   # authorized first: it's what gets work
        hist, prob, low_run = [], None, 0
        for r in rs:
            v = r["n"][i]
            if not isinstance(v, (int, float)):
                continue
            base_vals = [x for t, x, bad in hist if t >= r["t"] - 7200 and not bad]
            base = sorted(base_vals)[len(base_vals) // 2] if len(base_vals) >= 12 else None
            if prob is not None:
                prob["lowest"], prob["now"], prob["at"] = min(prob["lowest"], v), v, r["t"]
                prob["up"] = prob.get("up", 0) + 1 if v >= 0.9 * prob["before"] else 0
                if prob["up"] >= 2:
                    prob["ended"] = r["t"]
                    del prob["up"]
                    found = prob if found is None or prob["ended"] > found.get("ended", 0) else found
                    prob = None
                hist.append((r["t"], v, True))
                continue
            if base is not None and base >= 100:
                low_run = low_run + 1 if v <= 0.8 * base else 0
                if v <= 0.5 * base or low_run >= 2:
                    prob = {"what": FLEET_NAMES[i], "since": hist[-1][0] if low_run >= 2 and hist else r["t"],
                            "before": base, "lowest": v, "now": v, "at": r["t"]}
                    if low_run >= 2 and hist:
                        prob["lowest"] = min(v, hist[-1][1])
                        hist[-1] = (hist[-1][0], hist[-1][1], True)
                    low_run = 0
                    hist.append((r["t"], v, True))
                    continue
            hist.append((r["t"], v, False))
        if prob is not None:
            return prob                                 # still open: report this one
    if found is not None and found["ended"] >= now - 1800:
        return found
    return None


def fleet_check(fl, local):
    """The panel's line for fleet(): a warning while open, a note for 30 min after."""
    pct = round(100 * fl["now"] / fl["before"]) if fl["before"] else None
    nums = "%s: %s now, %s before, %s at the lowest" % (fl["what"], format(fl["now"], ","), format(fl["before"], ","),
                                                       format(fl["lowest"], ","))
    since = local("%-I:%M %p", fl["since"])
    if fl.get("ended"):
        return {"id": "fleet", "level": "info", "label": "Darkbloom's network recovered",
                "detail": "A network-wide drop from %s to %s. %s" % (since, local("%-I:%M %p", fl["ended"]), nums)}
    return {"id": "fleet", "level": "warn", "label": "Darkbloom network problem",
            "detail": "It's not you: Macs are dropping off across the whole network since %s (%s%% back). %s"
                      % (since, pct, nums),
            "fix": "Nothing to do on the Studio. Jobs come back as Darkbloom recovers; a busy App Attest check is part of that."}


def bloomgauge():
    """Is BloomGauge running, its Manager mode, and its latest model decision (read-only)."""
    running = subprocess.run(["pgrep", "-q", "-f", "BloomDashboardBeta"]).returncode == 0
    mode, dec = "", None
    if running and os.path.exists(BGDB):
        try:
            con = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(BGDB), uri=True, timeout=5)
            r = con.execute("select choice from manager_mode_minutes order by at desc limit 1").fetchone()
            mode = (r[0] or "") if r else ""
            con.row_factory = sqlite3.Row
            r = con.execute("select updated, model, target, phase, code, reason from optimizer_decisions "
                            "order by updated desc limit 1").fetchone()
            dec = dict(r) if r else None
            con.close()
        except sqlite3.Error:
            pass
    return running, mode, dec


def update_operation():
    op = alt(g(read_json(os.path.join(HOME, ".darkbloom/recovery/update.lock")), "operation"), "")
    # The auto-updater also takes this lock just to check for a new version. Only call it an
    # update when something is actually being installed (a staging folder exists).
    if not glob.glob(os.path.join(HOME, ".darkbloom/.update-staging-*")):
        op = ""
    return op if isinstance(op, str) else ""


SB_HOLD = "Not serving: held by add-on io.darkbloom.sandbox"


def fresh_status(st, dstate, now):
    """`darkbloom status` text brought up to the second from Darkbloom's own state file
    (~/.darkbloom/daemon-state.json, rewritten every second or two; the file BloomGauge reads):
    warm models, the Sandbox hold, and a "Model loading: yes" line while a load is under way.
    The status text can be up to 5 min old (the collector's status.txt); without this the checks said "No model loaded"
    in the seconds a Sandbox job was starting or the model was reloading after one (2026-11-15).
    A missing or stale file (over 30 s) leaves the text as it is."""
    d = dstate if isinstance(dstate, dict) else None
    wa = d.get("written_at") if d else None
    if not isinstance(wa, (int, float)) or isinstance(wa, bool) or not (-5 <= now - wa <= 30):
        return st
    lines = st.splitlines()
    warm = d.get("warm_models")
    if isinstance(warm, list) and all(isinstance(x, str) for x in warm):
        val = ", ".join(warm) if warm else "none loaded"
        lines = [("Warm models: " + val) if l.startswith("Warm models: ") else l for l in lines]
        if not any(l.startswith("Warm models: ") for l in lines):
            lines.append("Warm models: " + val)
    ah = d.get("addon_hold")
    if isinstance(ah, dict) and isinstance(ah.get("holds"), list):
        hold = None
        for h in ah["holds"]:
            if isinstance(h, dict) and h.get("addon") == "io.darkbloom.sandbox":
                exp = h.get("lease_expires_at_ms")
                if isinstance(exp, (int, float)) and exp and exp < (now - 5) * 1000:
                    continue                      # a lease that ran out is not a hold
                hold = h
        had_hold = any(l.startswith(SB_HOLD) for l in lines)
        lines = [l for l in lines if not l.startswith(SB_HOLD) and not l.startswith("Sandbox hold just ended: ")]
        if hold is None and had_hold:
            # The status text is older than the release: its "Traffic: paused" is the hold's,
            # not a refusal. (2026-11-15: "Not approved for jobs" for 13 s after each job)
            lines.append("Sandbox hold just ended: yes")
        if hold is not None:
            since = hold.get("since_ms")
            iso = (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(since / 1000))
                   if isinstance(since, (int, float)) and since else None)
            state = hold.get("state") if isinstance(hold.get("state"), str) else "held"
            lines.append(SB_HOLD + ": " + state + (" since " + iso if iso else "") + ";")
    lines = [l for l in lines if not l.startswith("Model loading: ")]
    if d.get("load_transition_active") is True:
        lines.append("Model loading: yes")
    return "\n".join(lines)


def recent_jobs(now):
    """Local job counts from Darkbloom's own history (served jobs; pay lags a few minutes)."""
    h = read_usage_history(HIST)
    if not isinstance(h, list):
        return {"jobs_10m": 0, "jobs_60m": 0, "last_job_at": None, "started_at": None, "last_model": None}
    done = [x.get("completedAt") for x in h if x.get("completedAt") is not None]
    last = max(done) if done else None
    lastm = max((x for x in h if isinstance(x, dict) and isinstance(x.get("completedAt"), (int, float))),
                key=lambda x: x["completedAt"], default={}).get("model")
    start = g(h, -1, "sessionStartedAt")
    return {"jobs_10m": sum(1 for c in done if c >= now - 600),
            "jobs_60m": sum(1 for c in done if c >= now - 3600),
            "last_job_at": math.floor(last) if truthy(last) else None,
            "started_at": math.floor(start) if truthy(start) else None,
            "last_model": lastm if isinstance(lastm, str) else None}


def sandbox_net(net, now):
    """Is Darkbloom's whole Sandbox network down, from its public stats (network/sandbox.json,
    pages.py; a failed fetch keeps the last copy)? None when there's no usable copy, else
    {"down": bool, "stale": bool, "online": n, "since": epoch or None, "usual": jobs/hour}.
    down: no job running on any Mac although the hours before had real work (median >= 50
    jobs/hour), or the stats stopped updating (they come from the same server; the caller also
    requires our add-on to be unable to reach it). (2026-11-20: the Sandbox server stopped
    answering ~5 PM; 93 Macs online, 0 running, and our add-on 'cannot reach the plane'.)
    2026-12-08: it went down at ~10:15 AM after hours of 0-25 jobs, so "usual" (the median of the
    6 hours before) was under 50 and only "stale" caught it. Also returns "running" (jobs running
    at the last update) and "as_of", so callers only say other Macs are working when they are."""
    if not isinstance(net, dict) or not isinstance(net.get("as_of"), (int, float)):
        return None
    hours = [b for b in (g(net, "series", "hourly", "buckets") or []) if isinstance(b, dict)
             and isinstance(b.get("start"), (int, float)) and isinstance(b.get("jobs"), (int, float))]
    hours.sort(key=lambda b: b["start"])
    full = [b for b in hours if b["start"] + 3600 <= net["as_of"]]
    base = sorted(b["jobs"] for b in full[-7:-1]) if len(full) >= 4 else []
    usual = base[len(base) // 2] if base else None
    running, online = net.get("jobs_running"), g(net, "hosts", "online")
    stale = now - net["as_of"] > 30 * 60
    quiet = isinstance(running, (int, float)) and running == 0 and isinstance(online, (int, float)) and online >= 10
    dropped = bool(usual is not None and usual >= 50 and quiet)
    down = dropped or stale
    since = None
    if dropped:
        # first of the trailing hours that fell under a quarter of usual
        for b in reversed(hours):
            if b["jobs"] < usual / 4:
                since = b["start"]
            else:
                break
    return {"down": down, "stale": stale, "online": online, "since": since, "usual": usual,
            "running": running, "as_of": net["as_of"]}


def windowserver_ports(now, path=WS_FILE):
    """WindowServer's Mach port count from `top` (no sudo needed), plus the first reading for this
    WindowServer pid so the leak rate can be worked out. Saved to windowserver-ports.json.
    Returns {} if top can't be read."""
    try:
        out = subprocess.run(["/usr/bin/top", "-l", "1", "-stats", "pid,command,ports"],
                             capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    m = re.search(r"^\s*(\d+)\s+WindowServer\s+(\d+)", out, re.M)
    if not m:
        return {}
    pid, ports = int(m.group(1)), int(m.group(2))
    prev = read_json(path) or {}
    if prev.get("pid") != pid or not isinstance(prev.get("first_t"), (int, float)):
        prev = {"pid": pid, "first_t": now, "first_ports": ports}
    ws = dict(prev, t=now, ports=ports)
    try:
        write_json_atomic(path, ws)
    except OSError:
        pass
    return ws


def windowserver_check(ws, now):
    """The display-server leak check. Uses the rate since this WindowServer started once there are
    6 h of readings, to say how many days are left before macOS kills it."""
    ports = ws.get("ports") if isinstance(ws, dict) else None
    if not isinstance(ports, int) or isinstance(ports, bool):
        return None
    days_left = None
    span = now - ws.get("first_t", now) if isinstance(ws.get("first_t"), (int, float)) else 0
    first = ws.get("first_ports")
    if span >= 6 * 3600 and isinstance(first, int) and ports > first:
        per_day = (ports - first) / (span / 86400.0)
        days_left = max(0.0, (WS_KILL_AT - ports) / per_day)
    left = ""
    if days_left is not None:
        n = int(round(days_left))
        left = " At this rate it reaches the limit %s." % (
            "within a day" if n < 1 else "in about %d day%s" % (n, "" if n == 1 else "s"))
    detail = "%s handles used; it crashed at about %s on a Mac where this was measured.%s" % (format(ports, ","), format(WS_KILL_AT, ","), left)
    fix = "Restart the Studio at a quiet moment. If macOS kills the display server first, it logs the user out and Darkbloom stops until they log in again."
    if settings.has_sandbox():
        fix += " If Sandbox then says its App Attest key stopped working, " + reenroll()
    if ports >= WS_BAD_AT or (days_left is not None and days_left < 2):
        return {"id": "windowserver", "level": "bad", "label": "Display server is about to crash",
                "detail": detail, "fix": fix}
    if ports >= WS_WARN_AT or (days_left is not None and days_left < 7):
        return {"id": "windowserver", "level": "warn", "label": "Display server leak is building up",
                "detail": detail, "fix": fix}
    return {"id": "windowserver", "level": "ok", "label": "Display server healthy", "detail": detail}


def build(now, st, manager, bg_running, bg_mode, bg_dec, update_op, recent, ins, audit, ups, sandbox,
          jobs, stats, nh, rc, log, health=None, fleet_rows=None, sb_net=None, cache_st="", ws=None, sb_pay=None):
    """health (optional): the data pipeline's own problems, from collect.py (pipeline-health.json:
    db_problem, pay_gap) and helper_staleness(): which helper outputs stopped updating."""
    line = lambda k: status_line(st, k)
    daemon, traffic, warm = line("Daemon"), line("Traffic"), line("Warm models")
    switchl, notserving = line("Model switch"), line("Not serving")
    storage, enabled = line("Storage check"), line("Enabled model filter")
    # 0.10.24 stopped printing it in `darkbloom status`; `darkbloom cache status` (cache-status.txt,
    # saved by collect.py) still does (2026-12-09)
    if not storage:
        storage = status_line(cache_st or "", "Storage check")
    m = re.search(r"^darkbloom ([0-9][0-9.]*)$", st, re.M)
    version = m.group(1) if m else ""

    w = [] if warm in ("", "none loaded") else warm.split(", ")
    S = stats if isinstance(stats, dict) else {}
    # only object entries (a null in providers/models used to stop the advisor; QA 2026-11-12)
    S = dict(S, **{k: [x for x in S.get(k) or [] if isinstance(x, dict)] if isinstance(S.get(k), list) else []
                   for k in ("providers", "models")})
    ups = ups if isinstance(ups, dict) and settings.addon("ups") else {}
    if not settings.has_sandbox():
        sandbox = sb_net = sb_pay = None
    jobs = [j for j in jobs or [] if isinstance(j, dict)]
    est = alt(g(ins, "estimates"), [])
    E = {e["model"]: e for e in est}
    paid60 = (alt(sum(j["amount_micro_usd"] for j in jobs
                      if j["model"] != "base_reward" and epoch_iso(j["created_at"]) >= now - 3600) or None, 0)) / 1e6
    running = bool(re.match(r"running", daemon))
    eligible = bool(re.match(r"eligible", traffic))
    mu = re.search(r"up ([^)]+)", daemon)
    uptime = mu.group(1) if mu else None
    demand = []
    for mod in w:
        offs = [p.get("providers") for p in (S.get("models") or []) if p.get("id") == mod]
        demand.append({"model": mod, "offering": alt(offs[0] if offs else None, 0),
                       "serving": sum(1 for p in (S.get("providers") or [])
                                      if p.get("current_model") == mod and p.get("status") == "serving")})

    # ---- now ----
    exp = [g(E, x, "usd_per_hour") for x in w]
    exp = [x for x in exp if truthy(x)]
    nowp = {"updated": now, "version": version, "uptime": uptime, "running": running, "eligible": eligible,
            "loaded": w, "jobs_10m": recent["jobs_10m"], "jobs_60m": recent["jobs_60m"], "last_job_at": recent["last_job_at"],
            "paid_60m": r3(paid60), "pulse": alt(g(ins, "pulse", "rating"), None),
            "expected_per_hour": r3(sum(exp)) if exp else None,
            "manager": "BloomGauge" if manager == "bloomgauge" else manager,
            "bloomgauge": {"running": bg_running, "mode": None if bg_mode == "" else bg_mode}}

    # ---- why not earning? (in order; the first bad, else warn, else info is the headline) ----
    sb = sandbox if isinstance(sandbox, dict) else None
    sbv = lambda *p: g(sb, *p)
    busy_sb = alt(sbv("active"), alt(sbv("jobs_running"), 0) > 0)
    checks = []
    if running:
        checks.append({"id": "running", "level": "ok", "label": "Darkbloom is running", "detail": "up " + alt(uptime, "?")})
    else:
        checks.append({"id": "running", "level": "bad", "label": "Darkbloom isn't running",
                       "detail": daemon if daemon != "" else "no status",
                       "fix": "It relaunches itself about 5 min after a crash. If it stays down: " + ("press Restart on Control." if manager != "off" else "run darkbloom restart on this Mac.")})
    # Not you: Darkbloom API down (network-health.sh), or the Studio offline.
    if isinstance(nh, dict) and nh.get("status") == "down":
        since = local("%-I:%M %p", nh["since"])
        if nh.get("code") == "net":
            checks.append({"id": "network", "level": "bad", "label": "The Studio is offline",
                           "detail": "Can't reach the internet since " + since,
                           "fix": "Check your network and router. The Studio reconnects on its own once it's back."})
        else:
            checks.append({"id": "network", "level": "warn", "label": "Darkbloom itself is having trouble",
                           "detail": "It's not you: " + nh["why"] + " since " + since,
                           "fix": "Nothing to do on the Studio. Jobs come back when Darkbloom recovers."})
    # Not you either: Macs dropping off Darkbloom's network (fleet()).
    fl = fleet(fleet_rows or [], now)
    if fl is not None:
        checks.append(fleet_check(fl, local))
    # Update checks (changes.sh): an update that didn't come fully back, or one still being checked.
    rcl = [x for x in rc if isinstance(x, dict)] if isinstance(rc, list) else []
    fs = [x for x in rcl if x.get("status") == "failed" and not truthy(x.get("closed")) and x.get("t", 0) > now - 86400]
    cs = [x for x in rcl if x.get("status") == "checking"]
    f, c = (fs[-1] if fs else None), (cs[-1] if cs else None)
    what = lambda x: {"darkbloom": "Darkbloom ", "addon": "Sandbox add-on "}.get(x.get("kind"), "macOS ") + x["to"]
    broken = lambda x: [v.get("why") for v in (x.get("links") or {}).values() if v.get("ok") is False]
    waiting = lambda x: [k for k, v in (x.get("links") or {}).items() if v.get("ok") is None]
    if f is not None:
        b = " ".join(broken(f))
        checks.append({"id": "update_check", "level": "warn", "label": "Update to " + what(f) + " didn't check out",
                       "detail": "; ".join(broken(f)),
                       "fix": ("See the Sandbox card. After a macOS update or a restart, Sandbox often needs re-enrolling: " + reenroll() + " Don't remove the Mac in the console or uninstall."
                               if re.search("Sandbox", b, re.I) else
                               "Check darkbloom cache status and that %s is connected; the cache comes back when the model reloads." % ((settings.drive("external") or {}).get("name") or "the cache drive")
                               if re.search("cache", b, re.I) else
                               "A Darkbloom restart usually clears it; if not, check darkbloom status on the Studio.")})
    elif c is not None and (len(broken(c)) > 0 or now - c["started"] > 900):
        checks.append({"id": "update_check", "level": "info", "label": "Checking the update to " + what(c),
                       "detail": "; ".join(broken(c) + ["waiting on " + k for k in waiting(c)]),
                       "fix": "Nothing to do yet; it has an hour to come fully back."})
    if re.search("update", update_op):
        checks.append({"id": "update", "level": "info", "label": "Updating Darkbloom",
                       "detail": "Finishing current jobs, then restarting on the new version", "fix": "Nothing to do; jobs resume in a few minutes."})
    if alt(sbv("agent_session"), False) and not (alt(sbv("jobs_running"), 0) > 0):
        checks.append({"id": "sandbox", "level": "info", "label": "Running a Sandbox agent session",
                       "detail": "Someone is using a Sandbox VM on this Mac; model work is paused until they finish", "fix": "Nothing to do."})
    elif truthy(busy_sb):
        checks.append({"id": "sandbox", "level": "info", "label": "Running a Sandbox job",
                       "detail": "Inference is paused on purpose while a paid CI job runs", "fix": "Nothing to do."})
    # Sandbox unable to take jobs (error, waiting for approval, not installed).
    if sb is not None and not isinstance(sb.get("state"), (str, type(None))):
        sb = dict(sb, state=str(sb["state"]))          # a number here used to stop the advisor
    sn = sandbox_net(sb_net, now)
    unreachable = lambda d: re.search(r"plane|connect|reach|timed out|offline", d, re.I)
    if sb is not None and not SANDBOX_OK.match(alt(sb.get("state"), "")) and not re.search("approv", sb["state"]) \
            and unreachable(alt(sb.get("detail"), "")) and sn is not None and sn["down"]:
        checks.append({"id": "sandbox_down", "level": "warn", "label": "Darkbloom's Sandbox server is down",
                       "detail": ("It's not you: its public stats stopped updating at %s, and this Studio can't reach it either."
                                  % local("%-I:%M %p", sn["as_of"]) if sn["stale"] else
                                  "It's not you: no Sandbox jobs are running on any of the %s Macs%s (usually ~%s an hour). This Studio can't reach it either."
                                  % (jstr(sn["online"]), " since " + local("%-I %p", sn["since"]) if sn["since"] else "", jstr(sn["usual"]))),
                       "fix": "Nothing to do on the Studio; the add-on keeps retrying and reconnects on its own. Model jobs carry on meanwhile. Don't run darkbloom sandbox setup for this."})
    elif sb is not None and not SANDBOX_OK.match(alt(sb.get("state"), "")):
        det = alt(sb.get("detail"), "")
        # Only blame this Studio when the fresh public stats show jobs running elsewhere (2026-12-08:
        # "not down" alone wrongly said "Other Macs are still getting Sandbox jobs" during an outage).
        others = sn is not None and not sn["down"] and isinstance(sn["running"], (int, float)) \
            and sn["running"] > 0 and unreachable(det)
        checks.append({"id": "sandbox_down", "level": "warn", "label": "Sandbox can't take jobs",
                       "detail": "Sandbox state: " + sb["state"] if det == "" else det,
                       "fix": ("Approve this Mac in the Sandbox console (darkbloom sandbox status shows the link)."
                               if re.search("approv", sb["state"]) else
                               "Re-enroll (often needed after a restart): " + reenroll() + " Don't remove the Mac in the console or run uninstall: uninstall deletes them."
                               if re.search("App Attest|enroll", det, re.I) else
                               "Other Macs are running Sandbox jobs right now, so it's likely this Studio. It retries on its own; if it lasts more than 30 minutes, check darkbloom sandbox logs on the Studio."
                               if others else
                               "It may be Darkbloom's side: it retries and reconnects on its own. If it lasts more than 30 minutes, run darkbloom sandbox status on the Studio for details.")})
    # A reading for the health grid's Sandbox light: ready only when the add-on said so (review,
    # 2026-12-09: no status, or an empty state, used to read as a green "Ready").
    if sb is not None and SANDBOX_OK.match(alt(sb.get("state"), "")) and alt(sb.get("state"), "") \
            and not any(c["id"] == "sandbox" for c in checks):
        checks.append({"id": "sandbox", "level": "ok", "label": "Sandbox ready", "detail": "State: " + sb["state"]})
    if running:
        if eligible:
            checks.append({"id": "approved", "level": "ok", "label": "Approved for jobs"})
        elif truthy(busy_sb):
            checks.append({"id": "approved", "level": "ok", "label": "Model jobs paused for Sandbox",
                           "detail": "Darkbloom holds model work while a Sandbox job runs; it resumes after"})
        elif line("Sandbox hold just ended") == "yes":
            checks.append({"id": "approved", "level": "ok", "label": "Resuming after the Sandbox job",
                           "detail": "The Sandbox hold just ended; model work reopens within seconds"})
        else:
            checks.append(refusal(st, traffic))
        if notserving != "" and not truthy(busy_sb) and not re.search("sandbox", notserving):
            checks.append({"id": "switch", "level": "warn", "label": "Refusing new work", "detail": notserving,
                           "fix": "A model switch didn't finish. A restart clears it."})
        elif switchl and not re.search(r"^(serving|switched)", switchl):
            checks.append({"id": "switch", "level": "info", "label": "Changing models", "detail": switchl})
        if len(w) > 0:
            checks.append({"id": "loaded", "level": "ok", "label": "Model loaded", "detail": ", ".join(short(x) for x in w)})
        elif truthy(busy_sb):
            checks.append({"id": "loaded", "level": "info", "label": "Model unloaded for the Sandbox job",
                           "detail": "Memory goes to the Sandbox VM; the model reloads when the job ends"})
        elif line("Model loading") == "yes":
            checks.append({"id": "loaded", "level": "info", "label": "Loading the model",
                           "detail": "Enabled: " + (enabled if enabled != "" else "none")})
        elif alt(sbv("ended_at"), 0) > now - 600:
            # After a Sandbox job Darkbloom loads the model again on the next request, which can
            # take a few minutes on a quiet network; it is only a problem if it stays unloaded.
            checks.append({"id": "loaded", "level": "info", "label": "Model reloads after the Sandbox job",
                           "detail": "Sandbox job ended " + mins(now - sbv("ended_at")) + " ago; the model loads on the next request"})
        else:
            checks.append({"id": "loaded", "level": "bad", "label": "No model loaded",
                           "detail": "Enabled: " + (enabled if enabled != "" else "none"),
                           "fix": "Darkbloom only earns with a model loaded. " + ("On Control, pick one and press Switch. If it's already picked, press Restart."
                                                                                       if manager != "off" else "Load one with darkbloom switch on this Mac.")})
    idle_for = now - recent["last_job_at"] if truthy(recent["last_job_at"]) else None
    busy_on = lambda x: (x["serving"] >= max(2, 0.05 * alt(x["offering"], 0))
                         and (x["serving"] >= 0.2 * alt(x["offering"], 0) or idle_for is None or idle_for >= 1800))
    others_busy = any(busy_on(x) for x in demand)
    net_d = "; ".join("%s: %s of %s Macs busy" % (short(x["model"]), jstr(x["serving"]), jstr(x["offering"])) for x in demand)
    if running and eligible and len(w) > 0:
        if recent["jobs_10m"] > 0:
            checks.append({"id": "jobs", "level": "ok", "label": "Getting jobs",
                           "detail": "%s in the last 10 min, %s in the last hour" % (jstr(recent["jobs_10m"]), jstr(recent["jobs_60m"]))})
        # Right after Sandbox work the model reloads and jobs take a few minutes to come back.
        elif max(alt(sbv("model_loaded_at"), 0), alt(sbv("ended_at"), 0)) > now - 600:
            checks.append({"id": "jobs", "level": "info", "label": "Model just reloaded",
                           "detail": "Model reloaded " + mins(now - alt(sbv("model_loaded_at"), sbv("ended_at"))) + " ago; jobs usually return within 10 min",
                           "fix": "Nothing to do."})
        elif not truthy(recent["last_job_at"]):
            # A new install, or pay that can't be read yet (its own check): no history to call this Mac stuck.
            checks.append({"id": "jobs", "level": "info", "label": "No jobs seen yet", "detail": "Network: " + net_d,
                           "fix": "They show up here once Darkbloom pays for one. If that takes over an hour, run python3 ~/darkbloom-dash/doctor.py"})
        else:
            d = net_d
            ago = ("Last job " + mins(now - recent["last_job_at"]) + " ago. " if truthy(recent["last_job_at"]) else "")
            # "Stuck" only when the network is clearly busy with this model: 2 of 48 Macs busy is a
            # quiet model, not a stuck Studio (2026-11-14: that case told the owner to restart mid-Sandbox-job).
            # 2026-12-09: Qwen 4 demand fell from 53 to 7 of 58 Macs busy and 12 quiet minutes read
            # "may be stuck, restart". When most of a model's Macs are idle, being idle is normal for
            # a while, so that needs 30 minutes without jobs before it counts as stuck.
            last_model = recent.get("last_model")
            if last_model and last_model not in w:
                # The model was switched after the last job: nothing has been served on it here yet.
                checks.append({"id": "jobs", "level": "warn" if not others_busy else "info", "label": "No jobs yet on the new model",
                               "detail": ago + "That job was " + short(last_model) + "; now serving " + ", ".join(short(x) for x in w) + ". Network: " + d,
                               "fix": ("Give it a few more minutes; other Macs are getting this model's jobs."
                                       if others_busy else
                                       "Demand is low for this model. Switching back to " + short(last_model) + " will likely earn more.")})
            else:
                checks.append({"id": "jobs", "level": "bad" if others_busy else "warn", "label": "No jobs in the last 10 min",
                               "detail": ago + "Network: " + d,
                               "fix": ("Other Macs are getting this model's jobs, so this Studio may be stuck. A restart usually fixes it."
                                       if others_busy else "Demand is low for this model right now: most of its Macs are idle too, and jobs come back when demand does. A different model may earn more meanwhile (see the shadow manager).")})
    # Health grid (2026-12-09): how busy the loaded model is across the network, on its own, so a
    # quiet spell reads as "everyone" or "just this Studio" at a glance. ok or info only: a quiet
    # network is not a fault, so the pill never changes for it. "Busy" is the jobs check's own
    # others_busy, so the two lights never disagree (review, 2026-12-09).
    seen = [x for x in demand if alt(x["offering"], 0) > 0]
    if seen:
        b = [x for x in seen if busy_on(x)]
        q = [x for x in seen if not busy_on(x)]
        if b and q:      # two models loaded, one busy and one quiet: say which (2026-12-09)
            checks.append({"id": "demand", "level": "info", "detail": net_d,
                           "label": "Mixed: busy on %s, quiet on %s" % (", ".join(short(x["model"]) for x in b), ", ".join(short(x["model"]) for x in q))})
        else:
            checks.append({"id": "demand", "level": "ok" if b else "info", "detail": net_d,
                           "label": ("Other Macs are getting this model's jobs" if len(seen) == 1 else "Other Macs are getting these models' jobs") if b
                           else ("Your model is quiet on the network" if len(seen) == 1 else "Your models are quiet on the network")})
    # An old audit says nothing about now, and one that found no jobs to check isn't "being paid"
    # (both stayed green; audit, 2026-12-23).
    audit_at = g(audit, "at")
    is_num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    if is_num(audit_at) and now - audit_at > 1800:
        checks.append({"id": "unpaid", "level": "info", "label": "Pay hasn't been checked lately",
                       "detail": "Last checked %s ago" % mins(now - audit_at)})
    elif g(audit, "checked") == 0:
        paid = paid_before(jobs, now)
        if paid >= 20:
            checks.append({"id": "unpaid", "level": "warn", "label": "The pay check isn't working",
                           "detail": "%d jobs were paid, but Darkbloom's job log on this Studio shows none to check them against" % paid,
                           "fix": "Pay itself is arriving. A Darkbloom update may have moved its job log (~/.darkbloom/usage-history)."})
        else:
            checks.append({"id": "unpaid", "level": "info", "label": "No recent jobs to check",
                           "detail": "Nothing finished in the last " + audit_window(audit) if alt(g(audit, "window_min"), 120) >= 5 else "The dashboard has only just started watching"})
    elif alt(g(audit, "unexplained_pct"), 0) >= 5:
        checks.append({"id": "unpaid", "level": "warn", "label": "Some jobs aren't being paid",
                       "detail": "%s%% of jobs in the last %s had no payment (%s jobs)" % (jstr(audit["unexplained_pct"]), audit_window(audit), jstr(audit.get("unexplained"))),
                       "fix": "See the Unpaid jobs card; download the CSV for Darkbloom support."})
    elif truthy(g(audit, "checked")):
        checks.append({"id": "unpaid", "level": "ok", "label": "Jobs are being paid",
                       "detail": "%s%% unpaid in the last %s" % (jstr(alt(audit.get("unexplained_pct"), 0)), audit_window(audit))})
    spc = sandbox_pay.check(sb_pay, now, earnings_ok=pay_feed_check(g(health, "earnings"), now) is None)
    if spc:
        checks.append(spc)
    if isinstance(ups.get("status"), str) and re.search("OB", ups["status"]):
        checks.append({"id": "ups", "level": "warn", "label": "Running on battery",
                       "detail": "UPS %s%%, about %d min left" % (jstr(ups.get("charge")), math.floor(ups["runtime"] / 60) if isinstance(ups.get("runtime"), (int, float)) and not isinstance(ups.get("runtime"), bool) else 0),
                       "fix": "The Studio stays up only as long as the battery lasts, unless something shuts it down first."})
    # Readings for the health grid (2026-12-09): green only when something was read. The UPS
    # reading must be under 20 min old; the cache drive only when Darkbloom printed a storage check
    # (0.10.24 doesn't, so that light reads "No reading" until it does).
    ups_t = ups.get("t")
    if isinstance(ups.get("status"), str) and re.match("OL", ups["status"]) and isinstance(ups_t, (int, float)) \
            and not isinstance(ups_t, bool) and now - ups_t < 1200:
        checks.append({"id": "ups", "level": "ok", "label": "On wall power",
                       "detail": "UPS %s%%, about %d min runtime" % (jstr(ups.get("charge")), math.floor(ups["runtime"] / 60) if isinstance(ups.get("runtime"), (int, float)) and not isinstance(ups.get("runtime"), bool) else 0)})
    if re.search("passed", storage):
        checks.append({"id": "cache", "level": "ok", "label": "Cache drive passed Darkbloom's check", "detail": storage})
    if storage != "" and not re.search("passed", storage):
        checks.append({"id": "cache", "level": "warn", "label": "Cache drive problem", "detail": storage,
                       "fix": "Check %s is plugged in and unlocked." % ((settings.drive("external") or {}).get("name") or "the cache drive")})
    wsc = windowserver_check(ws, now)
    if wsc:
        checks.append(wsc)
    if bg_running and manager == "ours":
        # in any mode: even on Manual it restarts Darkbloom when work stops, as our watchdog does (2026-12-23)
        checks.append({"id": "managers", "level": "warn", "label": "BloomGauge is open too",
                       "detail": "It and our watchdog could both restart Darkbloom",
                       "fix": "Quit BloomGauge on the Studio. If it comes back after a restart, remove it from Login Items."})
    elif manager == "bloomgauge" and not bg_running:
        checks.append({"id": "managers", "level": "warn", "label": "Nobody is managing",
                       "detail": "Handed to BloomGauge, but BloomGauge isn't running", "fix": "Open Control and press Take control back."})

    if settings.problem():
        checks.append({"id": "settings", "level": "warn", "label": "Settings file problem", "detail": "settings.json: " + settings.problem(),
                       "fix": "Those settings are off or on their defaults until it's fixed. Test it with: python3 ~/darkbloom-dash/backend/settings.py check"})

    # The data pipeline's own problems (QA 2026-11-12): without these, a broken piece just
    # left part of the dashboard quietly out of date.
    hh = health if isinstance(health, dict) else {}
    if hh.get("db_problem"):
        checks.append({"id": "history", "level": "warn", "label": "Job history problem", "detail": str(hh["db_problem"]),
                       "fix": "Earnings totals on the dashboard may be wrong until it's fixed. The job database is ~/darkbloom-dash/darkbloom.db on the Studio."})
    if hh.get("unpaid_problem"):
        checks.append({"id": "unpaid_record", "level": "warn", "label": "Unpaid-jobs record problem", "detail": str(hh["unpaid_problem"]),
                       "fix": "The file is ~/darkbloom-dash/unpaid-jobs.json on the Studio."})
    pf = pay_feed_check(hh.get("earnings"), now)
    if pf:
        checks.append(pf)
    gap = hh.get("pay_gap") if isinstance(hh.get("pay_gap"), dict) else None
    # Only a real gap (2026-12-02): Darkbloom's count can run a couple of $0 jobs ahead of its
    # job list for one run.
    if gap and (gap.get("jobs", 0) > 5 or gap.get("usd", 0) > 0.01):
        checks.append({"id": "pay_gap", "level": "warn", "label": "Some pay records were missed",
                       "detail": "Darkbloom counts %s more jobs ($%s) than this history holds. Either collecting was down for a while, or jobs came faster than it reads them (the newest 1,000 at a time)." % (jstr(gap.get("jobs")), jstr(r3(gap.get("usd", 0)))),
                       "fix": "Nothing to fix on the Studio; all-time totals here are short by that much (Darkbloom's own total is right)."})
    # A second model costing pay (managerscore.py, 2026-11-30): BloomGauge is running a combo and
    # this Studio has earned well under what its main model alone earns here, demand allowed for.
    cb = hh.get("combo") if isinstance(hh.get("combo"), dict) else None
    if cb and cb.get("main"):
        extra = ", ".join(short(m) for m in cb.get("others") or []) or "a second model"
        checks.append({"id": "combo", "level": "warn", "label": "A second model is costing pay",
                       "detail": "%s is running beside %s. Over %s model hours here it earned %s/h; %s alone usually earns ~%s/h at this demand (%sx vs %sx an average Mac)"
                                 % (extra, short(cb["main"]), jstr(cb.get("hours")), usd(cb.get("pay_h")), short(cb["main"]),
                                    usd(cb.get("expected_alone_h")), jstr(cb.get("ratio")), jstr(cb.get("baseline"))),
                       "fix": ("On Control, switch to %s alone. Nothing changes on its own." if manager != "off" else
                               "Running %s alone would pay more. Nothing changes on its own.") % short(cb["main"])})
    stale = [x for x in (hh.get("stale") or []) if isinstance(x, str)]
    # capacity.json is only rewritten when console.darkbloom.dev answers: when it's old, that's
    # Darkbloom's side, not the dashboard (review, 2026-12-09).
    if FEEDS_NAME in stale:
        stale = [x for x in stale if x != FEEDS_NAME]
        checks.append({"id": "feeds", "level": "info", "label": "Darkbloom's public feeds aren't answering",
                       "detail": "Network figures (Macs, demand, prices) haven't updated in over 20 min",
                       "fix": "Nothing to do; they update again when Darkbloom's console answers."})
    if stale:
        checks.append({"id": "stale", "level": "warn", "label": "Part of the dashboard isn't updating",
                       "detail": "Not updated in over 20 min: " + ", ".join(stale),
                       "fix": "See ~/darkbloom-dash/collect.err on the Studio for why."})
    checks = [worded(c, manager) for c in checks]
    top = next((x for lvl in ("bad", "warn", "info") for x in checks if x["level"] == lvl), None)
    why = {"level": top["level"] if top else "ok", "headline": top["label"] if top else "Earning normally", "checks": checks}

    # ---- shadow manager ----
    prev = log[-1] if log else None
    cur = next((x for x in w if truthy(E.get(x))), None)
    # Only models with enough recent hours here are compared; one that hasn't run lately has a guess,
    # not a measurement (audit, 2026-12-23). "tested" is missing in an older insights.json.
    known = lambda x: g(E, x, "tested") is not False
    best = max_by([e for e in est if e.get("usd_per_hour") is not None and e.get("tested") is not False], lambda e: e["usd_per_hour"])
    held = alt(g(prev, "pick"), cur)
    if cur is not None and not known(held):
        held = cur
    changes = [log[i] for i in range(1, len(log)) if log[i].get("pick") != log[i - 1].get("pick")]
    last_change = alt(changes[-1].get("t") if changes else None, 0)
    changes_24h = sum(1 for x in changes if x.get("t", 0) >= now - 86400)
    if best is None:
        dec = {"pick": held, "why": "no model has enough recent hours here to compare" if est else "no estimates yet"}
    elif held is None:
        dec = {"pick": best["model"], "why": "nothing loaded; %s pays most (~%s/h)" % (short(best["model"]), usd(best["usd_per_hour"]))}
    elif held == best["model"]:
        dec = {"pick": held, "why": "%s already pays most (~%s/h)" % (short(held), usd(best["usd_per_hour"]))}
    else:
        h = alt(g(E, held, "usd_per_hour"), 0)
        b = best["usd_per_hour"]
        if (now - last_change) < SHADOW_DWELL_MIN * 60 and last_change > 0:
            dec = {"pick": held, "why": "would like %s, but picked %s only %s ago" % (short(best["model"]), short(held), mins(now - last_change))}
        elif changes_24h >= SHADOW_MAX_PER_DAY:
            dec = {"pick": held, "why": "would like %s, but already changed %s times today" % (short(best["model"]), jstr(changes_24h))}
        elif b < SHADOW_RATIO * h or (b - h) < SHADOW_MIN_GAIN:
            dec = {"pick": held, "why": "%s (~%s/h) isn't clearly better than %s (~%s/h)" % (short(best["model"]), usd(b), short(held), usd(h))}
        else:
            dec = {"pick": best["model"], "why": "switch: %s ~%s/h vs %s ~%s/h" % (short(best["model"]), usd(b), short(held), usd(h))}
    untested = [short(e["model"]) for e in est if e.get("tested") is False and e.get("model") != dec["pick"]]
    if untested and best is not None:
        dec["why"] += "; not compared, too few recent hours here: " + ", ".join(untested)
    bgpick = alt(g(bg_dec, "target"), g(bg_dec, "model"), None)
    if bgpick == "":
        bgpick = None
    if manager != "bloomgauge":
        # We manage (2026-12-23): compare with what's really loaded, not with BloomGauge's choice.
        # Same shape as its pairs, for managerscore.py's second-model warning.
        bg_dec, bgpick = None, None if not w else w[0] if len(w) == 1 else "@combo:" + json.dumps(sorted(w))
    entry = {"t": now, "pick": dec["pick"], "why": dec["why"], "running_model": w[0] if w else None, "bg": bgpick,
             "bg_phase": alt(g(bg_dec, "phase"), None),
             # BloomGauge may serve a pair: our single pick agrees when it's one of the two
             "agree": None if bgpick is None else (dec["pick"] in (combo(bgpick) or [bgpick])),
             # strict (2026-11-30): BloomGauge runs exactly our pick, not our pick plus another
             "same": None if bgpick is None else ((combo(bgpick) or [bgpick]) == [dec["pick"]])}
    L = log + [entry]
    day = [x for x in L if x.get("t", 0) >= now - 86400 and x.get("agree") is not None]
    shadow = {"pick": dec["pick"], "why": dec["why"], "expected": alt(g(E, dec["pick"], "usd_per_hour") if dec["pick"] is not None else None, None),
              "running": w,
              "bloomgauge": ({"model": bgpick, "phase": bg_dec.get("phase"), "reason": bg_dec.get("reason"),
                              "at": math.floor(bg_dec["updated"])} if truthy(bg_dec) else None),
              "agree": entry["agree"],
              "agree_pct_24h": jround(100 * sum(1 for x in day if truthy(x.get("agree"))) / len(day)) if day else None,
              "checks_24h": len(day), "changes_24h": changes_24h,
              # only checks logged since "same" existed (2026-11-30) count, so older ones don't read as "different"
              "same_pct_24h": (lambda ds: jround(100 * sum(1 for x in ds if truthy(x["same"])) / len(ds)) if ds else None)([x for x in day if x.get("same") is not None]),
              "same_checks_24h": sum(1 for x in day if x.get("same") is not None),
              "log": [L[i] for i in range(len(L)) if i == 0 or L[i].get("pick") != L[i - 1].get("pick") or L[i].get("bg") != L[i - 1].get("bg")][-8:],
              "entry": entry}

    # ---- Macs like mine ----
    p = [x for x in (S.get("providers") or []) if x.get("chip") == settings.chip()]
    # "busy" counts as working too, and every model is kept (the top 6 left Qwen 4 out, 2026-12-09):
    # Home's Market shows how busy Max Macs are on each model, since the network share is mostly Ultras.
    by_model = [{"model": grp[0]["current_model"], "macs": len(grp), "serving": sum(1 for x in grp if x.get("status") in ("serving", "busy"))}
                for grp in group_by([x for x in p if x.get("current_model") not in (None, "")], lambda x: x["current_model"])]
    by_model = sorted(by_model, key=lambda x: -x["macs"])
    peers = {"chip": settings.chip(), "count": len(p), "serving": sum(1 for x in p if x.get("status") == "serving"),
             "by_model": by_model, "same_memory": sum(1 for x in p if x.get("memory_gb") == settings.memory_gb())}
    return {"now": nowp, "why": why, "shadow": shadow, "peers": peers}


def paid_before(jobs, now):
    """Model jobs paid 30+ min ago in the given list: the pay check should have seen these."""
    n = 0
    for j in jobs or []:
        m, t = g(j, "model"), g(j, "created_at")
        if isinstance(m, str) and m != "base_reward" and not m.startswith("sandbox:") and isinstance(t, str):
            try:
                n += jobs_db.epoch(t) < now - 1800
            except ValueError:
                pass
    return n


def pay_feed_check(e, now):
    """Pay data that stopped arriving (collect.py's earnings_state). Same id as missed pay records:
    it uses the "Being paid" light and already reaches the phone. A refused sign-in or our own
    database is ours to fix, so it warns after 15 min; Darkbloom's own outages only after 45, as
    the phone alerts do. (2026-12-23)"""
    at, problem = g(e, "ok_at"), g(e, "problem")
    if not problem or not isinstance(at, (int, float)) or isinstance(at, bool) or now - at < 900:
        return None
    refused = problem == "refused"
    ours = refused or "database" in problem
    return {"id": "pay_gap", "level": "warn" if ours or now - at >= 2700 else "info", "label": "Pay data isn't arriving",
            "detail": "None for %s, so recent earnings here read too low: %s" % (mins(now - at), "Darkbloom refused this Studio's sign-in" if refused else problem),
            "fix": "Sign in again on the Studio with darkbloom login." if refused else
                   "Check free space on the Studio and ~/darkbloom-dash/collect.err." if ours else
                   "Usually Darkbloom's side; it catches up when their service answers. If the console shows pay as normal, the dashboard needs a fix."}


FEEDS_NAME = "Darkbloom's network feeds"
# stats.json is the collector's own output and network/capacity.json is only rewritten when Darkbloom's
# feeds answer; both every 5 min (health grid, 2026-12-09).
HELPER_OUTPUTS = (("insights.json", "insights"), ("agent-sessions.json", "agent sessions"),
                  ("stats.json", "collector"), ("network/capacity.json", FEEDS_NAME),
                  ("network-health.json", "network check"))


def helper_staleness(now, max_age=1200):
    """Which helpers' outputs exist but haven't been rewritten in max_age seconds."""
    out = []
    for f, name in HELPER_OUTPUTS:
        if f == "agent-sessions.json" and not settings.has_sandbox():
            continue
        try:
            if now - os.stat(os.path.join(DIR, f)).st_mtime > max_age:
                out.append(name)
        except OSError:
            pass
    return out


def pipeline_health(now):
    h = read_json(os.path.join(DIR, "pipeline-health.json"), {})
    h = h if isinstance(h, dict) else {}
    # The combo alert from managerscore.py (written by pages.py), while it's fresh.
    ms = read_json(os.path.join(DIR, "manager-score.json"), {})
    cb = ms.get("combo") if isinstance(ms, dict) and isinstance(ms.get("at"), (int, float)) and now - ms["at"] < 3600 else None
    return dict(h, stale=helper_staleness(now), combo=cb)


def cache_status_text():
    """`darkbloom cache status` as collect.py last saved it ("" if never)."""
    try:
        with open(os.path.join(DIR, "cache-status.txt")) as fh:
            return fh.read()
    except OSError:
        return ""


def main():
    now = int(os.environ.get("ADVISOR_NOW") or time.time())
    try:
        with open(os.path.join(DIR, "status.txt")) as fh:
            st = fh.read().rstrip("\n")
    except OSError:
        st = ""
    if not os.environ.get("ADVISOR_NOW"):          # replays keep the status they were given
        st = fresh_status(st, read_json(os.path.join(HOME, ".darkbloom/daemon-state.json")), time.time())
    manager = settings.manager()
    bg_running, bg_mode, bg_dec = bloomgauge()
    health = pipeline_health(now)
    try:
        con = jobs_db.connect(this_mac=True)
        jobs = jobs_db.export(con, since=time.time() - 7200)
        con.close()
    except Exception as e:
        # say so now (collect.py only reports it one run later); was a crash every run (QA 2026-11-12)
        jobs = []
        health["db_problem"] = health.get("db_problem") or "The job history database can't be read (%s)" % str(e)[:100]
    rd = lambda n, d=None: read_json(os.path.join(DIR, n), d)
    log = read_jsonl(SHLOG)[-2016:]
    out = build(now, st, manager, bg_running, bg_mode, bg_dec, update_operation(), recent_jobs(now),
                rd("insights.json"), rd("audit.json"), rd("ups.json"), rd("sandbox.json"), jobs, rd("stats.json"),
                rd("network-health.json"), rd("release-checks.json", []), log, health,
                read_jsonl(os.path.join(DIR, "network-history.jsonl"))[-80:], rd("network/sandbox.json"),
                cache_st=cache_status_text(),
                ws=windowserver_ports(now) if not os.environ.get("ADVISOR_NOW") else rd("windowserver-ports.json"),
                sb_pay=rd("sandbox-pay.json"))
    # Append this run to the shadow log (7 days), then publish.
    lines = [json.dumps(x, separators=(",", ":"), ensure_ascii=False) for x in log + [out["shadow"]["entry"]]][-2016:]
    with open(SHLOG + ".tmp", "w") as fh:
        fh.write("\n".join(lines) + "\n")
    os.replace(SHLOG + ".tmp", SHLOG)
    del out["shadow"]["entry"]
    write_json_atomic(OUT, out, pretty=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
