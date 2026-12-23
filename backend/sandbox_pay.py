#!/usr/bin/env python3
"""sandbox_pay.py: was every finished Sandbox job paid? Run by collect.py every 5 minutes.

Darkbloom's add-on logs a receipt for each finished job (`receipt_asserted attempt_id=<id>`), and
the payment carries the same id (job_id `sandbox:sbx_<id>`). So a receipt with no payment is an
unpaid job. Nearly all are paid within
seconds, but some take over an hour, so a job counts as unpaid after WAIT.

The log rotates, so receipts from the last KEEP_DAYS are kept in sandbox-receipts.json. The answer
goes to sandbox-pay.json, for the advisor's check and the Sandbox page."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dashlib import DIR, HOME, read_json, write_json_atomic  # noqa: E402

LOG = os.environ.get("SANDBOX_AGENT_LOG") or os.path.join(HOME, "DarkbloomSandbox/agent/agent.log")
WAIT = 2 * 3600
KEEP_DAYS = 35
ID = re.compile(r"receipt_asserted attempt_id=([0-9A-Za-z-]+)")


def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def receipts(lines):
    """{attempt id: {t, start, profile}} from the agent log. Receipt lines have no time, so each
    takes the job that finished last before it (the add-on writes them right after)."""
    prof, start, last, out = {}, {}, None, {}
    for l in lines:
        if " worker_started " in l:
            m = re.search(r"allocation_id=(\S+).*?profile=(\S+)", l)
            if m:
                prof[m.group(1)] = m.group(2)
        elif '"event":"job_started"' in l or '"event":"job_finished"' in l:
            m = re.search(r'worker=(\S+).*"at":([0-9.]+)', l)
            if m and '"event":"job_started"' in l:
                start[m.group(1)] = float(m.group(2))
            elif m:
                last = (m.group(1), float(m.group(2)))
        elif " receipt_asserted " in l:
            m = ID.search(l)
            if m and last and m.group(1) not in out:
                out[m.group(1)] = {"t": last[1], "start": start.get(last[0]), "profile": prof.get(last[0])}
    return out


def merge(old, new, now):
    keep = {k: v for k, v in (old if isinstance(old, dict) else {}).items() if isinstance(v, dict) and num(v.get("t"))}
    return {k: v for k, v in dict(new, **keep).items() if v["t"] >= now - KEEP_DAYS * 86400}


def summary(recs, paid, now, since=0):
    """paid: ids with a payment. since: when the payment history starts (older jobs can't be checked)."""
    due = {k: v for k, v in recs.items() if since <= v["t"] <= now - WAIT}
    un = sorted((dict(v, id=k) for k, v in due.items() if k not in paid), key=lambda v: -v["t"])
    n = lambda rows, days: sum(1 for v in rows if v["t"] > now - days * 86400)
    return {"at": now, "days": KEEP_DAYS,
            "checked_24h": n(due.values(), 1), "unpaid_24h": n(un, 1),
            "checked_7d": n(due.values(), 7), "unpaid_7d": n(un, 7),
            "checked": len(due), "waiting": sum(1 for k, v in recs.items() if v["t"] > now - WAIT and k not in paid),
            "unpaid": un[:50]}


def run(now, con):
    path = os.path.join(DIR, "sandbox-receipts.json")
    new = {}
    if os.path.exists(LOG):
        with open(LOG, errors="replace") as f:
            new = receipts(f)
    recs = merge(read_json(path, {}), new, now)
    if not recs:
        return None                              # no Sandbox here, or nothing finished yet
    write_json_atomic(path, recs)
    paid = {r[0][12:] for r in con.execute("SELECT job_id FROM jobs WHERE model LIKE 'sandbox:%' AND job_id LIKE 'sandbox:sbx\\_%' ESCAPE '\\'")}
    first = con.execute("SELECT MIN(t) FROM jobs WHERE model LIKE 'sandbox:%'").fetchone()[0]
    out = summary(recs, paid, now, first or now)
    write_json_atomic(os.path.join(DIR, "sandbox-pay.json"), out)
    return out


def check(sp, now, earnings_ok=True):
    """The advisor's check, or None when there's nothing to say."""
    if not isinstance(sp, dict) or not num(sp.get("at")) or now - sp["at"] > 1800 or not earnings_ok:
        return None                              # no fresh answer, or pay itself isn't arriving (its own check says so)
    c, u = sp.get("checked_24h") or 0, sp.get("unpaid_24h") or 0
    if not c:
        return None
    if u >= 2 and u >= 0.1 * c:                  # one lost payment in a day has always been a job of seconds
        return {"id": "sandbox_pay", "level": "warn", "label": "Some Sandbox jobs weren't paid",
                "detail": "%d of %d Sandbox jobs that finished in the last day have no payment after 2 hours" % (u, c),
                "fix": "The job IDs are on the Sandbox page, for Darkbloom support."}
    return {"id": "sandbox_pay", "level": "ok", "label": "Sandbox jobs are being paid", "detail": "%d of %d Sandbox jobs in the last day" % (c - u, c)}
