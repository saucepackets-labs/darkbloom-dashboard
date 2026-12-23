#!/usr/bin/env python3
"""changes.py: log changes to the Studio that can interrupt or change Sandbox and model work:
macOS updates, Darkbloom and Sandbox add-on versions, Sandbox re-enrollment (new host ID),
restarts, and Sandbox going in and out of a state where it can't take jobs.
Python port of changes.sh (2026-11-12; same events, same files, same JSON shapes). Runs from
collect.sh every 5 min, after sandbox.json and status.txt are written.

Why: after the macOS 27.2.1 update (Nov 11) Sandbox silently stopped taking jobs
(app_attest_key_unusable) and needed re-enrolling. Nothing recorded it. This keeps a
timeline so the dashboard can show CI jobs per day before and after each change.

Inputs:  DIR/status.txt ("darkbloom X.Y.Z" line), DIR/sandbox.json, DIR/versions.json (backfill
         only), `sw_vers -productVersion`, `sysctl -n kern.boottime`,
         ~/.darkbloom/daemon-state.json and the job database (jobs_db.py) for update checks.
Output:  DIR/changes.jsonl, one event per line: {t, kind, from, to, detail}
           kinds: macos, darkbloom, addon, host, restart, sandbox_down, sandbox_up, paused,
           resumed, check_failed
State:   DIR/changes-state.json (what the last run saw).

Update checks (2026-11-12, idea from BloomGauge's release guard): Darkbloom's own update
watchdog only checks that a new version stays up. After each Darkbloom, add-on or macOS
update this checks the whole chain for up to an hour: the new version runs, the provider is
connected and authorized, a model is loaded with its SSD cache working, Sandbox can take jobs,
and pay comes in. Results go to DIR/release-checks.json (the Changes table shows them); a
failed check also lands in changes.jsonl (check_failed) and the advisor raises it.
The macOS 27.2.1 update (Sandbox App Attest broken) and Darkbloom 0.10.12 (SSD cache
unavailable at start) would both have been caught.

Environment: CHANGES_DIR (else DASH_DIR, else ~/darkbloom-dash), CHANGES_NOW (clock, testing),
CHECK_WINDOW (3600), CHECK_MAX (86400), DAEMON_STATE (path of daemon-state.json),
CHANGES_MACOS / CHANGES_BOOT (override the sw_vers / kern.boottime readings), JOBS_DB.

Values in the state file are strings (as the jq version wrote them with --arg), except t.
Readings follow jq's `.x // empty` with -r: a missing, null *or false* value reads as "".
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dashlib import DIR as DASH_DIR, HOME, alt, g, max_by, group_by, epoch_iso, write_json_atomic  # noqa: E402

CHECK_WINDOW = 3600   # an update has an hour to come fully back
CHECK_MAX = 86400     # a failed check keeps watching a day for the fix
OPEN = ("checking", "failed")

# Sandbox can take jobs in these states; anything else (error, waiting for approval,
# not installed, ...) means it can't.
SANDBOX_OK = ("ready", "running", "busy", "starting", "idle", "draining", "updating", "")


# ---------- jq / bash semantics ----------
def raw(v):
    """`jq -r '.x // empty'` captured with $(...): "" for null/false, strings as they are,
    other values as JSON; trailing newlines dropped like command substitution does."""
    if v is None or v is False:
        return ""
    if v is True:
        return "true"
    if isinstance(v, str):
        return v.rstrip("\n")
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def interp(v):
    """A value inside a jq string interpolation "\\(v)"."""
    return v if isinstance(v, str) else json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def jeq(a, b):
    """jq's ==: true is not 1."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    return a == b


def jlen(v):
    if v is None:
        return 0
    if isinstance(v, (int, float)):
        return abs(v)
    return len(v)


def cdiv(a, b):
    """bash's $(( a / b )): integer division rounding toward zero."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q


def to_int(s):
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def ev(t, kind, frm="", to="", detail=""):
    """One change-log event; empty string = null."""
    return {"t": t, "kind": kind, "from": frm or None, "to": to or None, "detail": detail or None}


def dumps_line(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


# ---------- one-time backfill ----------
def backfill(versions):
    """Events for an empty changes.jsonl: Darkbloom versions (versions.json: install time of
    each), sorted by time."""
    out = []
    if isinstance(versions, list):
        for i, v in enumerate(versions):
            out.append({"t": g(v, "from"), "kind": "darkbloom",
                        "from": g(versions, i - 1, "v") if i > 0 else None, "to": g(v, "v"), "detail": None})
    return sorted(out, key=lambda e: _order(e.get("t")))   # stable, like jq's sort_by


def _order(k):
    # jq orders null < false < true < numbers < strings
    if k is None:
        return (0, 0)
    if isinstance(k, bool):
        return (1, int(k))
    if isinstance(k, (int, float)):
        return (2, k)
    return (3, str(k))


# ---------- what we see now ----------
def parse_dbver(status_text):
    """First "darkbloom X.Y.Z" line of `darkbloom status`."""
    for line in (status_text or "").split("\n"):
        m = re.match(r"^darkbloom ([0-9][0-9.]*)$", line)
        if m:
            return m.group(1)
    return ""


def parse_boot(sysctl_text):
    """`sysctl -n kern.boottime`: "{ sec = 1794448641, usec = 499877 } Wed Nov 11 ..." -> "1794448641"."""
    for line in (sysctl_text or "").split("\n"):
        m = re.match(r"^\{ sec = ([0-9]*),", line)
        if m:
            return m.group(1)
    return ""


def accepting_text(v):
    if v is True:
        return "true"
    if v is False:
        return "false"
    return raw(v)


def is_open(c):
    """Still being checked: "checking", or "failed" and not yet closed. A failed check closes
    after CHECK_MAX (a day); before 2026-11-12 it stayed open for ever and kept the pay lookup
    reaching back to its start."""
    return isinstance(c, dict) and c.get("status") in OPEN and not c.get("closed")


def readings(macos, status_text, boot, sandbox):
    """What we see now, as the strings the shell version had. sandbox: parsed sandbox.json (or None)."""
    cur = {"macos": macos or "", "dbver": parse_dbver(status_text), "boot": boot or "",
           "addon": "", "host": "", "sbstate": "", "sbdetail": "", "accepting": ""}
    if isinstance(sandbox, dict):
        cur.update(addon=raw(sandbox.get("version")), host=raw(sandbox.get("host_id")),
                   sbstate=raw(sandbox.get("state")), sbdetail=raw(sandbox.get("detail")),
                   # A paused Sandbox has accepting: false. (The jq version read false as
                   # "missing", so paused/resumed never fired; fixed 2026-11-12.)
                   accepting=accepting_text(sandbox.get("accepting")))
    cur["sbok"] = "true" if cur["sbstate"] in SANDBOX_OK else "false"
    return cur


# ---------- compare with the last run ----------
def compare(now, cur, prev):
    """Events since the last run. prev: the state dict (values read like `jq -r '.k // empty'`).
    Returns (events, checks to start as (kind, from, to), down_since)."""
    p = {k: raw(prev.get(k)) if isinstance(prev, dict) else "" for k in
         ("macos", "darkbloom", "addon", "host", "boot", "t", "sbstate", "sbok", "accepting", "down_since")}
    events, starts = [], []
    down_since = p["down_since"]

    boot, pb, pt = to_int(cur["boot"]), to_int(p["boot"]), to_int(p["t"])
    if boot is not None and pb is not None and boot > pb + 60:
        off = ""
        if pt is not None and boot > pt:
            off = "offline about %d min" % (cdiv(boot - pt, 60) + 1)
        events.append(ev(boot, "restart", "", "", off))
    for kind, mine, theirs in (("macos", cur["macos"], p["macos"]), ("darkbloom", cur["dbver"], p["darkbloom"]),
                               ("addon", cur["addon"], p["addon"])):
        if mine and theirs and mine != theirs:
            events.append(ev(now, kind, theirs, mine))
            starts.append((kind, theirs, mine))
    if cur["host"] and p["host"] and cur["host"] != p["host"]:
        events.append(ev(now, "host", p["host"], cur["host"], "Sandbox enrolled as a new host"))
    if cur["sbstate"]:
        if cur["sbok"] == "false" and p["sbok"] != "false":
            events.append(ev(now, "sandbox_down", p["sbstate"], cur["sbstate"], cur["sbdetail"]))
            down_since = str(now)
        elif cur["sbok"] == "true" and p["sbok"] == "false":
            pdown = to_int(p["down_since"])
            d = "down %d min" % cdiv(now - pdown, 60) if pdown is not None else ""
            events.append(ev(now, "sandbox_up", p["sbstate"], cur["sbstate"], d))
            down_since = ""
        if cur["accepting"] == "false" and p["accepting"] == "true":
            events.append(ev(now, "paused", "", "", "Sandbox paused (no new jobs)"))
        if cur["accepting"] == "true" and p["accepting"] == "false":
            events.append(ev(now, "resumed", "", "", "Sandbox resumed"))
    return events, starts, down_since


def next_state(now, cur, old, down_since):
    """Remember what we saw. Keep the previous value when this run couldn't read one."""
    old = old if isinstance(old, dict) else {}

    def keep(k, v):
        return alt(old.get(k), None) if v == "" else v
    return {"t": now, "macos": keep("macos", cur["macos"]), "darkbloom": keep("darkbloom", cur["dbver"]),
            "addon": keep("addon", cur["addon"]), "host": keep("host", cur["host"]), "boot": keep("boot", cur["boot"]),
            "sbstate": keep("sbstate", cur["sbstate"]),
            "sbok": alt(old.get("sbok"), None) if cur["sbstate"] == "" else cur["sbok"],
            "accepting": keep("accepting", cur["accepting"]), "down_since": down_since or None}


# ---------- update checks ----------
def start_check(rc, t, kind, frm, to):
    """A new check; an older open check of the same kind is superseded. Keeps the last 40."""
    rc = [dict(c, status="superseded") if c.get("kind") == kind and is_open(c) else c for c in rc]
    rc.append({"t": t, "kind": kind, "from": frm, "to": to, "started": t, "status": "checking", "links": {}})
    return rc[-40:]


def seed_checks(now, log):
    """First run: pick up updates from the last 24 hours, checked from now (late, so a problem
    that already cleared won't show)."""
    picked = [{"t": e.get("t"), "kind": e.get("kind"), "from": e.get("from"), "to": e.get("to"), "started": now,
               "status": "checking", "links": {}, "late": True}
              for e in log if isinstance(e, dict) and isinstance(e.get("t"), (int, float))
              and not isinstance(e.get("t"), bool) and e["t"] > now - 86400
              and e.get("kind") in ("darkbloom", "addon", "macos")]
    latest = [max_by(grp, lambda c: _order(c["t"])) for grp in group_by(picked, lambda c: c["kind"])]
    return sorted(latest, key=lambda c: _order(c["t"]))


def has_open(rc):
    return any(is_open(c) for c in rc)


def oldest_open(rc):
    return min(c["started"] for c in rc if is_open(c))


def link(ok, why):
    return {"ok": ok, "why": why if ok is False else None}


def links(c, now, ds, cur, paid_at, win):
    """Each link: true (fine), false (broken, with why) or null (can't tell yet, e.g. a Sandbox
    job is holding the model)."""
    have = isinstance(ds, dict)
    held = jlen(alt(g(ds, "addon_hold", "holds"), [])) > 0
    warm = jlen(alt(g(ds, "warm_models"), [])) > 0
    kind, to = c.get("kind"), c.get("to")
    if kind == "darkbloom":
        version = link(jeq(alt(g(ds, "version"), ""), to),
                       "Running %s, not %s" % (interp(alt(g(ds, "version"), "nothing")), interp(to)))
    elif kind == "addon":
        version = link(jeq(cur["addon"], to), "Sandbox add-on is %s, not %s"
                       % ("not answering" if cur["addon"] == "" else cur["addon"], interp(to)))
    else:
        version = link(jeq(cur["macos"], to), "macOS is %s, not %s" % (cur["macos"], interp(to)))
    trust = g(ds, "trust")
    authorized = (jeq(alt(g(trust, "status"), ""), "online")
                  and (jeq(alt(g(trust, "trust_level"), ""), "hardware")
                       or not jeq(alt(g(trust, "authorization", "path"), ""), "")))
    if warm:
        model = link(True, None)
    elif held:
        model = {"ok": None, "why": "Sandbox job holding the model"}
    else:
        model = link(False, "No model loaded")
    slots = alt(g(ds, "slots"), [])
    if held and not warm:
        cache = {"ok": None, "why": "Sandbox job holding the model"}
    elif jlen(slots) == 0:
        cache = {"ok": None, "why": "No model slot yet"}
    else:
        vals = slots.values() if isinstance(slots, dict) else slots
        bad = next((s for s in vals if not jeq(alt(g(s, "prefix_cache_state"), "ready"), "ready")), None)
        cache = link(bad is None, "SSD cache %s: %s" % (interp(g(bad, "prefix_cache_state")),
                                                         interp(alt(g(bad, "prefix_cache_reason"), ""))))
    if paid_at is not None and paid_at >= c["started"]:
        paid = link(True, None)
    else:
        paid = {"ok": False if now - c["started"] > win else None, "why": "No pay since the update"}
    return {
        "version": version,
        "running": link(have and (now - alt(ds.get("written_at"), 0)) < 180, "Darkbloom isn't running (no fresh state)"),
        "connected": link(jeq(g(ds, "coordinator_connection", "connected"), True), "Not connected to Darkbloom's coordinator"),
        "authorized": link(bool(authorized), "Not authorized to serve (%s)"
                           % interp(alt(g(trust, "reason"), g(trust, "status"), "no trust state"))),
        "model": model,
        "cache": cache,
        "sandbox": link(cur["sbok"] == "true", "Sandbox can't take jobs (%s)"
                        % (cur["sbdetail"] if cur["sbdetail"] != "" else cur["sbstate"])),
        "paid": paid,
    }


def evaluate(rc, now, ds, cur, lastpay, win=CHECK_WINDOW, mx=CHECK_MAX):
    """Re-check every open check. Returns (new rc, check_failed events for newly failed checks).
    lastpay: newest pay (ISO) since the oldest open check, or ""."""
    paid_at = epoch_iso(lastpay) if lastpay else None
    out, failed = [], []
    for c in rc:
        if not is_open(c):
            out.append(c)
            continue
        c = dict(c)
        if now - c["started"] > mx:
            c["status"] = "failed" if c["status"] == "failed" else "unclear"
            c["closed"] = True
            out.append(c)
            continue
        L = links(c, now, ds, cur, paid_at, win)
        broken = [v["why"] for v in L.values() if v["ok"] is False]
        c["links"] = L
        c["checked"] = now
        if all(v["ok"] is True for v in L.values()):
            if c["status"] == "failed":
                c["status"] = "fixed"; c["fixed_at"] = now
            else:
                c["status"] = "passed"; c["passed_at"] = now
        elif c["status"] == "checking" and now - c["started"] > win and broken:
            c["status"] = "failed"; c["failed_at"] = now
            # a newly failed check goes in the change log (once)
            failed.append({"t": now, "kind": "check_failed", "from": c.get("kind"), "to": c.get("to"),
                           "detail": "; ".join(broken)})
        out.append(c)
    return out, failed


# ---------- file I/O ----------
def _text(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def _nonempty(path):
    try:
        return os.path.getsize(path) > 0
    except OSError:
        return False


def _json(text):
    """(ok, value) for file text; empty text is (True, None)."""
    if not text.strip():
        return True, None
    try:
        return True, json.loads(text)
    except ValueError:
        return False, None


def _append(path, events):
    if events:
        with open(path, "a") as f:
            for e in events:
                f.write(dumps_line(e) + "\n")


def _cmd(args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def read_macos():
    if "CHANGES_MACOS" in os.environ:
        return os.environ["CHANGES_MACOS"]
    return _cmd(["sw_vers", "-productVersion"]).rstrip("\n")


def read_boot():
    if "CHANGES_BOOT" in os.environ:
        return os.environ["CHANGES_BOOT"]
    return parse_boot(_cmd(["sysctl", "-n", "kern.boottime"]))


def db_lastpay(since):
    """Newest pay since the oldest open check (from the job database, jobs_db.py), or ""."""
    try:
        import jobs_db
        con = jobs_db.connect()
        try:
            return jobs_db.last_since(con, since) or ""
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001 (the shell version ignored errors here too)
        print("changes.py: job DB: %s" % e, file=sys.stderr)
        return ""


def run(d, now, macos, boot, daemon_state_path, lastpay_fn=db_lastpay, win=CHECK_WINDOW, mx=CHECK_MAX):
    """One run against folder d, with the system readings passed in."""
    log_p, state_p, rc_p = (os.path.join(d, n) for n in ("changes.jsonl", "changes-state.json", "release-checks.json"))

    if not _nonempty(log_p):
        ok, versions = _json(_text(os.path.join(d, "versions.json")))
        with open(log_p, "w") as f:
            for e in backfill(versions if ok else None):
                f.write(dumps_line(e) + "\n")

    ok, sb = _json(_text(os.path.join(d, "sandbox.json")))
    cur = readings(macos, _text(os.path.join(d, "status.txt")), boot, sb if ok else None)

    # release-checks.json that isn't valid JSON is left alone (the jq version failed on it)
    rc_ok, rc = _json(_text(rc_p))
    rc_ok = rc_ok and (rc is None or isinstance(rc, list))
    rc_changed = False

    old = None
    down_since = ""
    if _nonempty(state_p):
        _, old = _json(_text(state_p))
        events, starts, down_since = compare(now, cur, old if isinstance(old, dict) else {})
        _append(log_p, events)
        if rc_ok:
            for kind, frm, to in starts:
                rc = start_check(rc or [], now, kind, frm, to)
                rc_changed = True

    if rc_ok and not _nonempty(rc_p) and not rc_changed:
        log, strict = [], True
        for line in _text(log_p).split("\n"):
            if line.strip():
                try:
                    v = json.loads(line)
                except ValueError:
                    strict = False   # jq -s fails on a bad line, and then nothing is seeded
                    continue
                if isinstance(v, dict):
                    log.append(v)
        rc = seed_checks(now, log) if strict else []
        with open(rc_p, "w") as f:
            f.write(json.dumps(rc, separators=(",", ":"), ensure_ascii=False) + "\n")
    elif rc_changed:
        write_json_atomic(rc_p, rc, pretty=True)

    if rc_ok and rc and has_open(rc):
        ok, ds = _json(_text(daemon_state_path))
        lastpay = lastpay_fn(oldest_open(rc))
        try:
            paid_ok = ok and (not lastpay or epoch_iso(lastpay) is not None)
        except ValueError:
            paid_ok = False
        if paid_ok:   # (jq failed, leaving the checks unchanged, on unreadable state or pay time)
            rc, failed = evaluate(rc, now, ds, cur, lastpay, win, mx)
            write_json_atomic(rc_p, rc, pretty=True)
            _append(log_p, failed)

    write_json_atomic(state_p, next_state(now, cur, old, down_since))
    return 0


def main():
    d = os.environ.get("CHANGES_DIR") or DASH_DIR
    now = int(os.environ.get("CHANGES_NOW") or time.time())
    ds_path = os.environ.get("DAEMON_STATE") or os.path.join(HOME, ".darkbloom/daemon-state.json")
    return run(d, now, read_macos(), read_boot(), ds_path,
               win=int(os.environ.get("CHECK_WINDOW") or CHECK_WINDOW), mx=int(os.environ.get("CHECK_MAX") or CHECK_MAX))


if __name__ == "__main__":
    sys.exit(main())
