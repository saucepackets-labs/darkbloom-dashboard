#!/usr/bin/env python3
"""agent_sessions.py: what Sandbox agent sessions pay and whether they block CI jobs.
Python port of agent-sessions.sh (2026-11-12; same output). Runs from collect.sh every
5 min, after sandbox.json is written. Only reads Darkbloom's and the Sandbox add-on's files.

Agent sessions (Sandbox add-on 1.3+) are interactive VMs. agent.log has no timestamps for
them, so every run that sees one open saves a snapshot: which sessions are open, free
Sandbox slots, CI jobs running, accepting. From the snapshots plus Darkbloom's own records
we work out, per session:
  start  last model job before it was first seen (model work stops when it begins)
  end    the model reload after it was last seen (Darkbloom hashes weights on load)
  pay    payments whose job_id names the session (sandbox:sbx_<session>.<allocation>[.N])
  slot   lowest free macOS slots seen while it ran with no CI job (0 = it holds the slot)
  ci     CI jobs that ran on this Mac during it (any = it doesn't block)
  net    macOS CI jobs the whole network ran during it (hourly public stats, prorated)

Inputs: the last 400 lines of the Sandbox agent log (open sessions), "Weight hash for" lines
of Darkbloom's provider.log (model loads), Darkbloom's usage-history.json (model job times),
Sandbox pay rows from the job database (jobs_db.py), and in DIR: sandbox.json,
sandbox-jobs.json (this Mac's CI job windows), network/sandbox.json (network Sandbox feed)
and the previous agent-sessions.json.
Outputs in DIR: agent-sessions.json (kept; a session's numbers are fixed once it's over)
and agent-snapshots.jsonl (one line per run with a session open; kept 60 days).

AGENT_SESSIONS_NOW overrides the clock (testing); DASH_DIR the data folder; JOBS_DB the
job database; SANDBOX_AGENT_LOG, PROVIDER_LOG and USAGE_HISTORY the files outside DIR.
"""
import json
import os
import re
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dashlib import DIR, HOME, alt, truthy, g, jround, r2, r4, group_by, epoch_iso, read_jsonl  # noqa: E402
from dashlib import load_usage_history  # noqa: E402
import jobs_db  # noqa: E402

SBLOG = os.environ.get("SANDBOX_AGENT_LOG") or os.path.join(HOME, "DarkbloomSandbox/agent/agent.log")
PLOG = os.environ.get("PROVIDER_LOG") or os.path.join(HOME, ".darkbloom/provider.log")
HIST = os.environ.get("USAGE_HISTORY") or os.path.join(HOME, ".darkbloom/usage-history.json")
SNAP = os.path.join(DIR, "agent-snapshots.jsonl")
OUTF = os.path.join(DIR, "agent-sessions.json")
ERR = os.path.join(DIR, "collect.err")

PAY_ID = re.compile(r"^sandbox:sbx_(?P<session>sbx-[0-9a-f]+)\.(?P<alloc>as-[0-9a-f]+)")
CI_MODEL = "sandbox:macos-arm64-12cpu-32gb"
KEEP_SNAPS = 60 * 86400


# ---------- jq ordering (null < false < true < numbers < strings < arrays < objects) ----------
def _jq_key(x):
    if x is None:
        return (0, 0)
    if x is False:
        return (1, 0)
    if x is True:
        return (2, 0)
    if isinstance(x, (int, float)):
        return (3, x)
    if isinstance(x, str):
        return (4, x)
    if isinstance(x, list):
        return (5, [_jq_key(y) for y in x])
    return (6, 0)


def jlt(a, b):
    return _jq_key(a) < _jq_key(b)


def jmin(xs):
    """jq's min: null for an empty list; a null in the list wins (null sorts first)."""
    xs = list(xs)
    return min(xs, key=_jq_key) if xs else None


def jmax(xs):
    xs = list(xs)
    return max(xs, key=_jq_key) if xs else None


def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


# ---------- reading the logs ----------
def tail_lines(path, n, needle=None, chunk=1 << 20):
    """The last n lines of a file (`tail -n`), or with needle the last n lines containing it
    (`grep needle | tail -n`). Reads backwards in chunks: provider.log is ~150 MB and we only
    want its end. A file that doesn't end in a newline still counts its last line, like tail."""
    out = []
    try:
        f = open(path, "rb")
    except OSError:
        return []
    nb = needle.encode() if needle is not None else None
    with f:
        f.seek(0, 2)
        pos = f.tell()
        buf = b""
        at_end = True
        while pos > 0 and len(out) < n:
            step = min(chunk, pos)
            pos -= step
            f.seek(pos)
            buf = f.read(step) + buf
            parts = buf.split(b"\n")
            if at_end:
                if parts[-1] == b"":       # the file's final newline ends a line, it doesn't start one
                    parts.pop()
                at_end = False
            # parts[0] may be cut off unless we've reached the start of the file
            buf = parts[0] if pos > 0 else b""
            whole = parts[1:] if pos > 0 else parts
            for line in reversed(whole):
                if nb is None or nb in line:
                    out.append(line)
                    if len(out) >= n:
                        break
    return [l.decode("utf-8", "replace") for l in reversed(out)]


def _after(line, key):
    """awk's sub(/.*key=/, ""); sub(/ .*/, ""): the word after the last `key=`."""
    i = line.rfind(key)
    if i >= 0:
        line = line[i + len(key):]
    return line.split(" ", 1)[0]


def open_sessions(lines):
    """Agent sessions open at the end of these agent.log lines: [{alloc, session}]."""
    open_ = {}
    for l in lines:
        if "agent_session_worker_started allocation_id=" in l:
            open_[_after(l, "allocation_id=")] = _after(l, "session_id=")
        elif "agent_session_worker_exited allocation_id=" in l:
            open_.pop(_after(l, "allocation_id="), None)
    # (awk listed them in its hash order; only the set matters downstream)
    return [{"alloc": a, "session": s} for a, s in open_.items()]


def snapshot(now, open_, sb):
    """This run's snapshot line, from sandbox.json (sb)."""
    return {"t": now, "open": open_, "macos_free": g(sb, "slots", "macos", "free"),
            "macos_total": g(sb, "slots", "macos", "total"), "linux_free": g(sb, "slots", "linux", "free"),
            "jobs_running": alt(g(sb, "jobs_running"), 0), "accepting": g(sb, "accepting")}


def model_loads(lines):
    """Model load times (epoch, sorted, unique) from "Weight hash for" lines, which start with
    a local time like 2026-11-12T15:35:59-0600. Lines whose first 24 characters don't parse
    are skipped (date -j -f did the same)."""
    out = set()
    for l in lines:
        try:
            out.add(int(datetime.strptime(l[:24].strip(), "%Y-%m-%dT%H:%M:%S%z").timestamp()))
        except ValueError:
            pass
    return sorted(out)


# ---------- facts from the Sandbox pay rows ----------
def payments(rows):
    """Agent-session payments: [{session, alloc, t, usd, model}] in job-database order. Any
    row with an unreadable time drops them all (jq failed as a whole)."""
    out = []
    try:
        for r in rows:
            m = PAY_ID.match(alt(r.get("job_id"), ""))
            if not m:
                continue
            out.append({"session": m.group("session"), "alloc": m.group("alloc"), "t": epoch_iso(r["created_at"]),
                        "usd": r["amount_micro_usd"] / 1e6, "model": r.get("model")})
    except (ValueError, TypeError, KeyError):
        return []
    return out


def ci_avg_pay(rows):
    """Average pay of the last 50 macOS CI jobs (0.5 when there are none)."""
    xs = [r["amount_micro_usd"] / 1e6 for r in rows if r.get("model") == CI_MODEL][-50:]
    return sum(xs) / len(xs) if xs else 0.5


def our_share(rows, net, now):
    """Our share of the network's Sandbox jobs in the last 24 h (our macOS jobs / all jobs)."""
    total = alt(g(net, "last_24h", "jobs"), 0)
    ours = sum(1 for r in rows if (r.get("model") or "").startswith("sandbox:macos-arm64")
               and epoch_iso(r["created_at"]) > now - 86400)
    return ours / total if num(total) and total > 0 else 0


# ---------- the summary ----------
def session(s, now, prev, snaps, pays, model_jobs, loads, ci, buckets, share, ci_avg):
    p = alt(prev.get(s["alloc"]), {})
    seen = [z for z in snaps if any(o.get("alloc") == s["alloc"] for o in z["open"])]
    pay = sorted((x for x in pays if x["alloc"] == s["alloc"]), key=lambda x: x["t"])
    first = jmin(z.get("t") for z in seen)
    last = jmax(z.get("t") for z in seen)
    # still open if the newest snapshot (from this run) has it
    z = alt(snaps[-1] if snaps else None, {})
    is_open = (not jlt(alt(z.get("t"), 0), now - 30)) and any(o.get("alloc") == s["alloc"] for o in alt(z.get("open"), []))
    # With no snapshots (it ran before tracking began, or between runs), fall back to the
    # payments: the session sits in the gap in model jobs around its first payment.
    a1 = alt(first, pay[0]["t"] if pay else None, None)
    a2 = alt(last, pay[-1]["t"] if pay else None, None)
    reach = 900 if truthy(first) else 6 * 3600
    mstart = jmax(t for t in model_jobs if t < a1 and t > a1 - reach) if truthy(a1) else None
    mend = jmin(t for t in loads if t > a2 and t < a2 + 900) if truthy(a2) and not is_open else None
    start = alt(p.get("start"), mstart, first - 150 if truthy(first) else None)
    end = None if is_open else alt(p.get("end"), mend, last + 150 if truthy(last) else None)
    until = alt(end, now)
    secs = (until - start) if truthy(start) else None
    slot_free = jmin(z.get("macos_free") for z in seen if z.get("jobs_running") == 0
                     and not isinstance(z.get("jobs_running"), bool))
    ci_during = None
    net_jobs = None
    if truthy(start):
        ci_during = sum(1 for c in ci if jlt(start, c.get("end")) and jlt(alt(c.get("vm"), c.get("start"), c.get("end")), until))
        parts = []
        for b in buckets:
            ov = min(b["start"] + 3600, until) - max(b["start"], start)
            if ov > 0:
                parts.append(b["macos_jobs"] * ov / 3600)
        net_jobs = alt(sum(parts) if parts else None, 0)
    paid = alt(sum(x["usd"] for x in pay) if pay else None, 0)
    if truthy(p.get("start")):
        how = p.get("start_how")
    elif truthy(mstart) and truthy(first):
        how = "last model job"
    elif truthy(mstart):
        how = "model-job gap (before tracking)"
    elif truthy(first):
        how = "first seen"
    else:
        how = "unknown"
    o = {"alloc": s["alloc"], "session": s["session"], "open": is_open,
         "start": start, "end": end, "minutes": jround(secs / 60) if truthy(secs) else None,
         "start_how": how,
         "usd": r4(paid), "payments": len(pay), "pay_times": [x["t"] for x in pay],
         "model": alt(pay[0]["model"] if pay else None, None),
         "usd_per_hour": r2(paid / (secs / 3600)) if alt(secs, 0) > 300 else None,
         "snapshots": len(seen),
         "slot_free_min": alt(slot_free, p.get("slot_free_min"), None),
         "macos_slots": alt(seen[0].get("macos_total") if seen else None, p.get("macos_slots"), None),
         "ci_during": alt(ci_during, p.get("ci_during"), None),
         "net_macos_jobs": jround(net_jobs) if truthy(net_jobs) and net_jobs > 0 else alt(p.get("net_macos_jobs"), None),
         # Our network share and the average CI job pay follow the session while it's open and
         # are kept once it ends (until 2026-11-12 they froze at the first run that saw it).
         "share_pct": jround(share * 1000) / 10 if is_open else alt(p.get("share_pct"), jround(share * 1000) / 10),
         "ci_avg_usd": r2(ci_avg) if is_open else alt(p.get("ci_avg_usd"), r2(ci_avg))}
    # (the jq did `x * y / 100 * 10 | round / 10`; same operation order kept for the same floats)
    o["expected_ci_jobs"] = jround(o["net_macos_jobs"] * o["share_pct"] / 100 * 10) / 10 if truthy(o["net_macos_jobs"]) else None
    o["expected_ci_usd"] = r2(o["expected_ci_jobs"] * o["ci_avg_usd"]) if truthy(o["expected_ci_jobs"]) else None
    if jlt(0, alt(o["ci_during"], 0)):
        o["blocks"] = "no"
    elif o["slot_free_min"] == 0 and not isinstance(o["slot_free_min"], bool):
        o["blocks"] = "yes"
    elif o["slot_free_min"] is not None:
        o["blocks"] = "no"
    else:
        o["blocks"] = "unknown"
    return o


def build(now, old, snaps, pays, hist, loads, ci, net, share, ci_avg):
    """agent-sessions.json from: the previous file (old), all snapshots (this run's last),
    payments(), usage history (hist), model loads, CI job windows (ci), the network feed
    (net), our_share() and ci_avg_pay(). Pure: reads nothing."""
    model_jobs = [x.get("completedAt") for x in hist]
    model_jobs = [t for t in model_jobs if num(t)]   # (non-numbers never matched the jq's window test)
    buckets = alt(g(net, "series", "hourly", "buckets"), [])
    prev = {x.get("alloc"): x for x in old}
    # every session seen in a snapshot or a payment (jq's unique_by: sorted, first of each)
    cand = [o for z in snaps for o in z["open"]] + [{"alloc": x["alloc"], "session": x["session"]} for x in pays]
    every = [grp[0] for grp in group_by(cand, lambda x: x.get("alloc"))]
    rows = [session({"alloc": s.get("alloc"), "session": s.get("session")}, now, prev, snaps, pays, model_jobs,
                    loads, ci, buckets, share, ci_avg) for s in every]
    return sorted(rows, key=lambda r: _jq_key(alt(r["start"], 0)))


def keep_recent(snaps, now):
    """Snapshots to keep: the last 60 days."""
    c = now - KEEP_SNAPS
    return [z for z in snaps if jlt(c, z.get("t"))]


# ---------- I/O ----------
def slurp(path):
    """jq --slurpfile's first value: an error for a missing or broken file, None for an empty one."""
    with open(path) as f:
        txt = f.read()
    return json.loads(txt) if txt.strip() else None


def jq_numbers(x):
    """Whole floats as ints (0.0 -> 0), the way jq prints numbers it computed, so the files
    stay byte-for-byte what the jq wrote."""
    if isinstance(x, float) and x.is_integer() and abs(x) < 1e17:
        return int(x)
    if isinstance(x, list):
        return [jq_numbers(y) for y in x]
    if isinstance(x, dict):
        return {k: jq_numbers(v) for k, v in x.items()}
    return x


def dumps(x):
    return json.dumps(jq_numbers(x), separators=(",", ":"), ensure_ascii=False)


def main():
    now = int(os.environ.get("AGENT_SESSIONS_NOW") or time.time())
    open(SNAP, "a").close()
    if not os.path.exists(OUTF) or os.path.getsize(OUTF) == 0:
        with open(OUTF, "w") as f:
            f.write("[]\n")

    # 1. Snapshot, if a session is open now.
    open_ = open_sessions(tail_lines(SBLOG, 400))
    if open_:
        # The open sessions come from the agent log; sandbox.json only adds the slot details.
        # If it's missing or broken this run, still record the snapshot (slots unknown), so an
        # open session doesn't look closed. (The jq wrote nothing then; changed 2026-11-12.)
        try:
            with open(os.path.join(DIR, "sandbox.json")) as f:
                txt = f.read()
            sb = json.loads(txt) if txt.strip() else None
        except (OSError, ValueError):
            sb = None
        with open(SNAP, "a") as f:
            f.write(dumps(snapshot(now, open_, sb if isinstance(sb, dict) else None)) + "\n")

    # 2. Facts the summary needs: model loads (recent), model job times, CI job windows, pay.
    loads = model_loads(tail_lines(PLOG, 400, "Weight hash for"))
    try:
        con = jobs_db.connect()
        rows = jobs_db.export(con, prefix="sandbox:")   # all of Sandbox, small
        con.close()
    except Exception:
        rows = []
    pays = payments(rows)
    try:
        ci_avg = ci_avg_pay(rows)
    except (TypeError, KeyError):
        ci_avg = 0.5
    try:
        share = our_share(rows, slurp(os.path.join(DIR, "network/sandbox.json")), now)
    except (OSError, ValueError, TypeError, KeyError):
        share = 0

    # The previous agent-sessions.json: if it's damaged, start from nothing (the sessions are
    # rebuilt from the snapshots and payments) instead of failing on every run for good.
    try:
        old = slurp(OUTF)
    except (OSError, ValueError):
        old = None
    if not isinstance(old, list):
        if old is not None:
            with open(ERR, "a") as f:
                f.write("agent_sessions.py: agent-sessions.json damaged; rebuilt\n")
        old = []
    old = [x for x in old if isinstance(x, dict)]
    try:
        hist = load_usage_history(HIST)
        cj = os.path.join(DIR, "sandbox-jobs.json")
        ci = slurp(cj) if os.path.exists(cj) else []      # pages.py makes it at the end of the first run
        net = slurp(os.path.join(DIR, "network/sandbox.json"))
        snaps = read_jsonl(SNAP)
        out = build(now, old, snaps, pays, hist, loads, ci, net, share, ci_avg)
        with open(OUTF + ".new", "w") as f:
            f.write(dumps(out) + "\n")
        os.replace(OUTF + ".new", OUTF)
    except Exception as e:   # leave the old file in place, like the jq did
        with open(ERR, "a") as f:
            f.write("agent_sessions.py: %s: %s\n" % (type(e).__name__, e))

    # keep snapshots for 60 days
    snaps = keep_recent(read_jsonl(SNAP), now)
    with open(SNAP + ".new", "w") as f:
        f.write("".join(dumps(z) + "\n" for z in snaps))
    os.replace(SNAP + ".new", SNAP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
