#!/usr/bin/env python3
"""jobs_db.py: the Studio's paid-job history in SQLite (2026-11-12).

Replaces reading jobs.json (88 MB, ~350k rows, re-parsed about 10 times every 5 minutes)
with one SQLite file, ~/darkbloom-dash/darkbloom.db. Standard library only (Python 3.9 on
the Studio): nothing to install.

Every row is one credit from Darkbloom's earnings API, with the same fields jobs.json kept:
id (Darkbloom's number, rises over time), job_id (missing on the oldest rows), model,
amount_micro_usd, prompt_tokens, completion_tokens, created_at (ISO, UTC).

Commands (output is JSON on stdout, shaped like the jq code that reads it expects):
  import FILE             add or update rows from an earnings API answer ({"earnings": [...]})
                          or a jobs.json-style array; prints {"added": n, "updated": n}
  export [filters]        rows as a JSON array, oldest id first, jobs.json shape
      --days N | --hours N | --since EPOCH   only rows created since then
      --prefix P          only models starting with P (e.g. "sandbox:")
      --no-base-reward    leave out base_reward rows
      --with-job-id       only rows that have a job_id
      --compact           [t, model, amount_micro_usd, completion_tokens, prompt_tokens] rows
                          (data.json's job list)
  totals                  all-time totals for data.json: {usd, jobs, first_job, by_model, models}
  last [--no-base-reward] [--by-model]
                          newest created_at as epoch seconds (or {model: epoch} with --by-model)
  last-since EPOCH        newest created_at (ISO) at or after EPOCH, or nothing
  count                   {"jobs": n, "micro_usd": n} (for checks against jobs.json)

DB path: $JOBS_DB, else $DIR/darkbloom.db with DIR=$HOME/darkbloom-dash.
"""
import argparse
import bisect
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone

FIELDS = ("id", "job_id", "model", "amount_micro_usd", "prompt_tokens", "completion_tokens", "created_at")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  job_id TEXT,
  model TEXT NOT NULL,
  amount_micro_usd INTEGER NOT NULL,
  prompt_tokens INTEGER,
  completion_tokens INTEGER,
  created_at TEXT NOT NULL,
  t REAL NOT NULL,              -- created_at as epoch seconds, for range queries
  provider_id TEXT              -- which provider earned it (each Mac has one for model jobs, one for Sandbox)
);
CREATE INDEX IF NOT EXISTS jobs_t ON jobs (t);
CREATE INDEX IF NOT EXISTS jobs_model_t ON jobs (model, t);
-- Jobs this Mac served, from Darkbloom's own ~/.darkbloom/usage-history.json. That file keeps
-- only its last 4,096 jobs (about 1.4 h at Gemma's pace), less than the pay audit's 2.5 h, so
-- collect.py adds each run's copy here and keeps SERVED_KEEP_H hours. (2026-11-12)
CREATE TABLE IF NOT EXISTS served (
  id TEXT PRIMARY KEY,
  model TEXT,
  completedAt REAL NOT NULL,
  sessionStartedAt REAL,
  inputTokens INTEGER,
  outputTokens INTEGER,
  cachedInputTokens INTEGER,
  reasoningTokens INTEGER,
  exact INTEGER
);
CREATE INDEX IF NOT EXISTS served_completed ON served (completedAt);
"""
SERVED_FIELDS = ("id", "model", "completedAt", "sessionStartedAt", "inputTokens", "outputTokens",
                 "cachedInputTokens", "reasoningTokens", "exact")


def db_path():
    """JOBS_DB, else the data folder's darkbloom.db (DASH_DIR, like every other script; DIR is
    still read for old callers). Following DASH_DIR means a test run pointed at a copy can't
    open the live database by accident (QA 2026-11-12)."""
    if os.environ.get("JOBS_DB"):
        return os.environ["JOBS_DB"]
    d = os.environ.get("DASH_DIR") or os.environ.get("DIR") or os.path.expanduser("~/darkbloom-dash")
    return os.path.join(d, "darkbloom.db")


def only_this_mac(con, folder=None):
    """Hide the account's other Macs from this connection's reads, for figures about this Mac (is it
    getting jobs, what does its model earn an hour). A temporary view named jobs stands in front of the
    table, so every query works unchanged. With one Mac nothing is hidden and no view is made.
    Sandbox jobs carry no Mac's ID; ours are the ones with a receipt in this Mac's own log. (2026-12-23)"""
    folder = folder or os.path.dirname(db_path())
    try:
        with open(os.path.join(folder, "macs.json")) as f:
            macs = [m for m in json.load(f)["macs"] if isinstance(m, dict)]
        others = [i for m in macs if not m.get("local") for i in m["ids"] if isinstance(i, str)] if len(macs) > 1 else []
    except (OSError, ValueError, KeyError, TypeError):
        others = []
    if not others:
        return con
    try:
        with open(os.path.join(folder, "sandbox-receipts.json")) as f:
            mine = [("sandbox:sbx_" + k,) for k in json.load(f)]
    except (OSError, ValueError, TypeError):
        mine = []
    con.execute("CREATE TEMP TABLE other_macs (id TEXT PRIMARY KEY)")
    con.execute("CREATE TEMP TABLE my_receipts (id TEXT PRIMARY KEY)")
    con.executemany("INSERT OR IGNORE INTO other_macs VALUES (?)", [(i,) for i in others])
    con.executemany("INSERT OR IGNORE INTO my_receipts VALUES (?)", mine)
    con.execute("CREATE TEMP VIEW jobs AS SELECT * FROM main.jobs WHERE (provider_id IS NULL OR provider_id NOT IN (SELECT id FROM other_macs)) "
                "AND (model NOT LIKE 'sandbox:%' OR job_id IN (SELECT id FROM my_receipts))")
    con.commit()
    return con


def connect(path=None, this_mac=False):
    con = sqlite3.connect(path or db_path(), timeout=30)
    con.execute("PRAGMA journal_mode=WAL")   # readers never block the collector's writes
    con.executescript(SCHEMA)
    # provider_id was added 2026-12-23; rows from before then stay empty. Darkbloom only lists the
    # newest 1,000 payments, so it can't be filled in later.
    if "provider_id" not in [r[1] for r in con.execute("PRAGMA table_info(jobs)")]:
        try:
            con.execute("ALTER TABLE jobs ADD COLUMN provider_id TEXT")
        except sqlite3.OperationalError as e:      # another process added it first
            if "duplicate column" not in str(e):
                raise
    return only_this_mac(con, os.path.dirname(path) if path else None) if this_mac else con


ISO_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]00:?00)?$")


def normalize_time(iso):
    """Darkbloom's created_at in one form, "YYYY-MM-DDTHH:MM:SS[.ffffff]Z" (UTC), or None.
    Accepts a trailing Z, +00:00 or no zone (all UTC); anything else is refused. Every script
    downstream expects the Z form, so an odd one used to stop the dashboard for 31 days."""
    m = ISO_RE.match(iso) if isinstance(iso, str) else None
    return "%sT%s%sZ" % (m.group(1), m.group(2), m.group(3) or "") if m else None


def epoch(iso):
    """ISO time from Darkbloom ("2026-11-12T23:05:27.419429Z") to epoch seconds. Matches the jq
    the scripts used (sub("\\.[0-9]+Z$"; "Z") | fromdate): fractions of a second are dropped."""
    base = iso.split(".")[0].rstrip("Z")
    return float(datetime.strptime(base, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp())


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _whole(x):
    """A whole number (int, or a float/str that is exactly one), else None."""
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    try:
        f = float(x)
        return int(f) if f == f and f.is_integer() and abs(f) < 1e15 else None
    except (TypeError, ValueError, OverflowError):
        return None


def import_rows(con, rows):
    """Upsert. A row seen again keeps any value the newer copy lacks (older rows had no job_id).
    A row that doesn't look right (no id, an amount that isn't a whole number of micro-dollars,
    an unreadable time) is skipped and counted, never allowed to stop the rest of the batch; a
    missing amount never overwrites one already stored. (QA 2026-11-12)"""
    added = updated = skipped = 0
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            skipped += 1
            continue
        rid, amount, created = _whole(r.get("id")), _whole(r.get("amount_micro_usd")), normalize_time(r.get("created_at"))
        if rid is None or amount is None or created is None or not isinstance(r.get("model"), str) or not r["model"]:
            skipped += 1
            continue
        job_id = r.get("job_id") if isinstance(r.get("job_id"), str) else None
        vals = (rid, job_id, r["model"], amount, _whole(r.get("prompt_tokens")), _whole(r.get("completion_tokens")),
                created, epoch(created), r.get("provider_id") if isinstance(r.get("provider_id"), str) else None)
        cur = con.execute("SELECT 1 FROM jobs WHERE id = ?", (vals[0],)).fetchone()
        con.execute("""
            INSERT INTO jobs (id, job_id, model, amount_micro_usd, prompt_tokens, completion_tokens, created_at, t, provider_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
              job_id = COALESCE(excluded.job_id, jobs.job_id),
              model = excluded.model,
              amount_micro_usd = excluded.amount_micro_usd,
              prompt_tokens = COALESCE(excluded.prompt_tokens, jobs.prompt_tokens),
              completion_tokens = COALESCE(excluded.completion_tokens, jobs.completion_tokens),
              created_at = excluded.created_at,
              t = excluded.t,
              provider_id = COALESCE(excluded.provider_id, jobs.provider_id)""", vals)
        if cur:
            updated += 1
        else:
            added += 1
    con.commit()
    return {"added": added, "updated": updated, "skipped": skipped}


def import_served(con, rows, keep_since=None):
    """Add Darkbloom's local job history (usage-history.json entries); entries already here are
    left as they are. With keep_since, drop entries that completed before it. Returns rows added."""
    before = con.total_changes
    con.executemany(
        "INSERT OR IGNORE INTO served (%s) VALUES (%s)" % (", ".join(SERVED_FIELDS), ", ".join("?" * len(SERVED_FIELDS))),
        [tuple((int(r[k]) if k == "exact" and isinstance(r.get(k), bool) else r.get(k)) for k in SERVED_FIELDS)
         for r in rows if isinstance(r, dict) and r.get("id") is not None and r.get("completedAt") is not None])
    added = con.total_changes - before
    if keep_since is not None:
        con.execute("DELETE FROM served WHERE completedAt < ?", (keep_since,))
    con.commit()
    return added


def served(con, since=None):
    """Our copy of Darkbloom's local job history, oldest first, as usage-history.json entries."""
    cur = con.execute("SELECT %s FROM served%s ORDER BY completedAt, id" % (
        ", ".join(SERVED_FIELDS), " WHERE completedAt >= ?" if since is not None else ""), (since,) if since is not None else ())
    out = []
    for r in cur:
        d = dict(zip(SERVED_FIELDS, r))
        d["exact"] = bool(d["exact"]) if d["exact"] is not None else None
        out.append(d)
    return out


def row_dict(row):
    """A row in jobs.json's shape: job_id left out when missing, like the old file."""
    d = dict(zip(FIELDS, row))
    if d["job_id"] is None:
        del d["job_id"]
    return d


def export(con, since=None, prefix=None, no_base_reward=False, with_job_id=False, compact=False):
    where, args = [], []
    if since is not None:
        where.append("t >= ?"); args.append(since)
    if prefix:
        where.append("substr(model, 1, ?) = ?"); args += [len(prefix), prefix]
    if no_base_reward:
        where.append("model != 'base_reward'")
    if with_job_id:
        where.append("job_id IS NOT NULL AND job_id != ''")
    sql = "SELECT %s FROM jobs%s ORDER BY id" % (
        "t, model, amount_micro_usd, completion_tokens, prompt_tokens" if compact else ", ".join(FIELDS),
        (" WHERE " + " AND ".join(where)) if where else "")
    cur = con.execute(sql, args)
    if compact:
        # data.json sorted its list by time; ids rise with time but not strictly, so sort the same way
        return sorted(([int(r[0]), r[1], r[2], r[3], r[4]] for r in cur), key=lambda r: r[0])
    return [row_dict(r) for r in cur]


def totals(con):
    usd, jobs, first = con.execute("SELECT COALESCE(SUM(amount_micro_usd), 0), COUNT(*), MIN(t) FROM jobs").fetchone()
    by_model = [{"model": m, "usd": s / 1e6, "jobs": n}
                for m, s, n in con.execute("SELECT model, SUM(amount_micro_usd), COUNT(*) FROM jobs GROUP BY model ORDER BY model")]
    return {"usd": usd / 1e6, "jobs": jobs, "first_job": int(first) if first is not None else None,
            "by_model": by_model, "models": [b["model"] for b in by_model]}


def last(con, no_base_reward=False, by_model=False, upto=None):
    """Newest job time (or per model). upto: ignore rows dated after it (a future-dated row used
    to switch the stall watchdog off until that date)."""
    where = []
    if no_base_reward:
        where.append("model != 'base_reward'")
    if upto is not None:
        where.append("t <= %f" % float(upto))
    cond = (" WHERE " + " AND ".join(where)) if where else ""
    if by_model:
        return {m: int(t) for m, t in con.execute("SELECT model, MAX(t) FROM jobs%s GROUP BY model" % cond)}
    t = con.execute("SELECT MAX(t) FROM jobs" + cond).fetchone()[0]
    return int(t) if t is not None else 0


def paid_summary(con, since):
    """For the pay audit, straight from SQL (it used to load and parse ~350k rows in Python):
    (oldest time, count, micro-dollars) of paid jobs with a job_id since `since`, and the set
    of those job_ids."""
    t0, n, total = con.execute("SELECT MIN(t), COUNT(*), COALESCE(SUM(amount_micro_usd), 0) FROM jobs "
                               "WHERE t >= ? AND job_id IS NOT NULL AND job_id != ''", (since,)).fetchone()
    ids = set(r[0] for r in con.execute("SELECT job_id FROM jobs WHERE t >= ? AND job_id IS NOT NULL AND job_id != ''", (since,)))
    return t0, n, total, ids


def paid_shapes(con, since):
    """Pay records since `since` keyed by (model, prompt_tokens, completion_tokens), each a sorted
    list of times, for shape_paid(). Darkbloom 0.10.23 (2026-12-08) started saving its own hash as
    the job ID in usage-history.json while pay records keep the coordinator's UUID, so the pay
    audit can't match by ID any more. On 4,111 jobs that still matched by ID, the token counts
    were always equal and the pay record's time was 0-1 s before the job's completedAt."""
    out = {}
    for m, p, c, t in con.execute("SELECT model, prompt_tokens, completion_tokens, t FROM jobs WHERE t >= ? "
                                  "ORDER BY t", (since,)):
        out.setdefault((m, p, c), []).append(t)
    return out


def shape_paid(shapes, model, t, prompt, completion, tol=3.0):
    """True when a pay record with the same model and token counts lies within `tol` seconds
    of time t (a job's completedAt, possibly rounded down to the second)."""
    ts = shapes.get((model, prompt, completion))
    if not ts or not isinstance(t, (int, float)):
        return False
    k = bisect.bisect_left(ts, t - tol)
    return k < len(ts) and ts[k] <= t + tol


def sum_since(con, since, prefix=None):
    """(count, micro-dollars) of jobs since a time, optionally only models starting with prefix."""
    q, a = "SELECT COUNT(*), COALESCE(SUM(amount_micro_usd), 0) FROM jobs WHERE t >= ?", [since]
    if prefix:
        q += " AND substr(model, 1, ?) = ?"
        a += [len(prefix), prefix]
    return con.execute(q, a).fetchone()


def last_since(con, since):
    r = con.execute("SELECT created_at FROM jobs WHERE t >= ? ORDER BY t DESC LIMIT 1", (since,)).fetchone()
    return r[0] if r else None


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("import"); s.add_argument("file")
    s = sub.add_parser("export")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--days", type=float); g.add_argument("--hours", type=float); g.add_argument("--since", type=float)
    s.add_argument("--prefix"); s.add_argument("--no-base-reward", action="store_true")
    s.add_argument("--with-job-id", action="store_true"); s.add_argument("--compact", action="store_true")
    sub.add_parser("totals")
    s = sub.add_parser("last"); s.add_argument("--no-base-reward", action="store_true"); s.add_argument("--by-model", action="store_true")
    s = sub.add_parser("last-since"); s.add_argument("since", type=float)
    sub.add_parser("count")
    a = p.parse_args(argv)

    con = connect()
    now = time.time()
    if a.cmd == "import":
        with open(a.file) as f:
            data = json.load(f)
        rows = data.get("earnings", []) if isinstance(data, dict) else data
        out = import_rows(con, rows)
    elif a.cmd == "export":
        since = a.since if a.since is not None else (now - a.days * 86400 if a.days is not None else
                                                      (now - a.hours * 3600 if a.hours is not None else None))
        out = export(con, since, a.prefix, a.no_base_reward, a.with_job_id, a.compact)
    elif a.cmd == "totals":
        out = totals(con)
    elif a.cmd == "last":
        out = last(con, a.no_base_reward, a.by_model)
    elif a.cmd == "last-since":
        r = last_since(con, a.since)
        if r:
            print(r)
        return 0
    else:
        n, s = con.execute("SELECT COUNT(*), COALESCE(SUM(amount_micro_usd), 0) FROM jobs").fetchone()
        out = {"jobs": n, "micro_usd": s}
    json.dump(out, sys.stdout, separators=(",", ":"))
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
