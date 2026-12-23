#!/usr/bin/env python3
"""server.py: the dashboard's server on the Mac (LaunchAgent <service_prefix>.darkbloom-server).
Python port of control-server.rb (2026-11-12), plus a live stream, so the page updates as
things happen instead of every 5 minutes. Standard library only (Python 3.9).

It listens on 127.0.0.1:8790 only. Tailscale publishes it to the tailnet over HTTPS
(`tailscale serve`), so it's reachable from the owner's devices and nowhere else.

Who gets in: Tailscale adds a Tailscale-User-Login header to every request from a tailnet
user's device. Only the logins in settings.json ("users"; the older control-users file still counts)
get in, plus a browser on this Mac itself when "local_view" is on, which can look but never act.
No passwords anywhere. The buttons need the control add-on and a device listed in control-devices.

Every action goes through agent-gate.sh, the same gate a helper agent uses, so the same rules and log
apply (BloomGauge-manages refusal, Gemma-first loading, fallback to Gemma). A click counts as
the owner's approval: the server makes a one-time owner code for restart and switch.

Serves: the dashboard (at "/": its page and assets, and data/*.json written by pages.py),
  GET  /api/stream  live feed (Server-Sent Events): `live` events every few seconds while
                    someone watches (everything /api/live has, plus `status`: the advisor's
                    checks rerun on fresh `darkbloom status` and Sandbox status), and a
                    `pages` event when the collector has written new page files
  GET  /api/live    the same live view, once (for pages that can't stream)
  GET  /api/me      who you are, who manages, what's running
  POST /api/action  {"action": restart | switch | quiet | quiet_off | refresh | take_control,
                     "model", "minutes"}
  GET  /api/jobs    the last actions and their output

CONTROL_PORT overrides the port (to run it beside the old server while testing).
`python3 server.py status` prints the live status once (pill, problems, checks) and exits.
"""
import datetime
import glob
import gzip
import html
import http.server
import json
import math
import os
import random
import re
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dashlib  # noqa: E402
import settings  # noqa: E402
from dashlib import DIR, HOME, alt, rn, read_json, short, epoch_iso  # noqa: E402
from dashlib import read_usage_history  # noqa: E402
import jobs_db  # noqa: E402

WEB = settings.web_dir()
CODE = os.path.dirname(os.path.abspath(__file__))
GATE = os.path.join(CODE, "agent-gate.sh")
LOGF = os.path.join(DIR, "control.log")
PORT = int(os.environ.get("CONTROL_PORT") or 8790)
B = os.path.join(HOME, ".darkbloom/bin/darkbloom")
# Models the Control tab can switch to (Nemotron 3.5 Super removed 2026-11-16: deleted from the Studio).


def models():
    """The models Control can switch between: the ones downloaded on the Studio (models.json)."""
    return dashlib.downloaded_models()

# The dashboard (React, since 2026-11-11) is served at "/" since 2026-12-09, from the web folder's
# app/. Its old addresses (/v3/, and /v2/ and old.html, removed 2026-11-12) forward to "/" so saved
# links and the phone's home-screen icon keep working.
APP = "app"
DATA_PAGES = ("home", "earnings", "sandbox", "market", "control", "system", "news")
USAGE = os.path.join(HOME, ".darkbloom/usage-history.json")
SBLOG = os.path.join(HOME, "DarkbloomSandbox/agent/agent.log")
TOKEN = os.path.join(HOME, ".darkbloom/auth_token")
EARN_URL = "https://api.darkbloom.dev/v1/provider/account-earnings?limit=1000"
DSTATE = os.path.join(HOME, ".darkbloom/daemon-state.json")
AGENT_SESSIONS = os.path.join(DIR, "agent-sessions.json")
PRICING = os.path.join(DIR, "network", "pricing.json")   # Darkbloom's list prices, saved by pages.py every 6 h
PRICE_CHANGES = os.path.join(DIR, "network", "price-changes.json")   # last prices seen + when each changed
POLL_SEC = 15          # pay
FAST_SEC = 5           # Sandbox status, the agent log, pay totals, machine
WAKE_SEC = 1           # how often the live loop checks for a Sandbox change (cheap)
STATUS_SEC = 60        # how often the checks rerun on the status text.
# The status text is the collector's status.txt (rewritten every 5 min), not a `darkbloom status`
# of our own (2026-12-12): measured, each `darkbloom status` leaves ~2.5 WindowServer ports behind
# (it runs system_profiler SPDisplaysDataType), the leak that in the end makes macOS log the user out.
# Our own once-a-minute run was ~2/3 of the leak. daemon-state.json keeps the loaded model and the
# Sandbox hold up to the second (fresh_status). Only if status.txt is older than STATUS_FILE_MAX
# (collector stopped) do we run `darkbloom status` ourselves, at most every STATUS_RUN_SEC.
STATUS_FILE_MAX = 600
STATUS_RUN_SEC = 300
WATCH_SEC = 120        # keep polling this long after the last viewer


def log(line):
    """One line in control.log. Never raises (a full disk or too many open files must not take
    down the live loop or a job), and keeps whatever a client sent on one short line."""
    try:
        line = re.sub(r"[\x00-\x1f\x7f]", " ", str(line))[:300]
        with open(LOGF, "a") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), line))
    except Exception:
        pass


def control_devices():
    """Tailscale addresses that may use the buttons, one per line in control-devices ("#" starts a
    comment). No file means none. The login alone isn't enough: the owner's servers
    are signed in to Tailscale with the same login. (2026-12-23)"""
    try:
        with open(os.path.join(DIR, "control-devices")) as f:
            return {l.split("#")[0].strip() for l in f} - {""}
    except OSError:
        return set()


def allowed_users():
    try:
        with open(os.path.join(DIR, "control-users")) as f:
            lst = [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
    except OSError:
        lst = []
    return lst + settings.get("users")


def manager():
    return settings.manager()


_bg = {"at": 0, "val": (False, "", None)}


def bloomgauge(max_age=60):
    """(running, mode, latest decision) from BloomGauge's database, read-only; cached."""
    if time.time() - _bg["at"] > max_age:
        import advisor
        _bg["val"] = advisor.bloomgauge()
        _bg["at"] = time.time()
    return _bg["val"]


def bloomgauge_mode():
    running, mode, _ = bloomgauge(max_age=5)
    return (mode or None) if running else None


# ---------- actions (through agent-gate.sh) ----------
# A switch is one 15-min try plus a 5-min load check, and the same again if it falls back to the
# models chosen before (agent-gate.sh, LOAD_TRIES=1; review 2026-12-09).
SWITCH_GATE_TIMEOUT = 2 * (900 + 300) + 300
REFRESH_TIMEOUT = 300


def gate(command, timeout=1200):
    """Run one gate command as if it came over the agent's SSH key."""
    env = dict(os.environ, SSH_ORIGINAL_COMMAND=command, GATE_CALLER="dashboard")
    # its own session: launchd kills this server's process group when it restarts, which would
    # cut off a model switch half-way (audit, 2026-12-23)
    p = subprocess.Popen([GATE], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode == 0, out.strip()
    except subprocess.TimeoutExpired:
        p.terminate()
        try:
            out, _ = p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out = ""
        return False, ((out or "") + "\n(timed out after %d min)" % (timeout // 60)).strip()


def owner_code():
    env = {k: v for k, v in os.environ.items() if k != "SSH_ORIGINAL_COMMAND"}
    out = subprocess.run([GATE, "approve"], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout
    m = re.search(r"APPROVED-\d{4}", out)
    return m.group(0) if m else None


def drop_code(code):
    """Forget an owner code the gate didn't use. It refuses some clicks (a Sandbox job is running)
    before reading the code, which then stayed valid for ever (audit, 2026-12-23)."""
    path = os.path.join(DIR, "agent-approvals")
    try:
        with open(path) as f:
            lines = f.read().splitlines()
        if code in lines:
            with open(path + ".tmp", "w") as f:
                f.write("".join(x + "\n" for x in lines if x != code))
            os.chmod(path + ".tmp", 0o600)
            os.replace(path + ".tmp", path)
    except OSError:
        pass


def gate_approved(command, timeout=1200):
    """A gate command with a one-time owner code, which never outlives the command."""
    code = owner_code()
    try:
        return gate("%s %s" % (command, code), timeout=timeout)
    finally:
        if code:
            drop_code(code)


SLOCK = threading.Lock()            # one settings save at a time
JOBS, JLOCK = [], threading.Lock()   # last actions: {id, action, by, started, finished, ok, output}


def busy():
    with JLOCK:
        return any(j["finished"] is None and j["_long"] for j in JOBS)


def public_job(j):
    return {k: v for k, v in j.items() if not k.startswith("_")}


def start_job(action, by, long, fn):
    job = {"id": "%d-%d" % (time.time(), random.randrange(1000)), "action": action, "by": by, "started": int(time.time()),
           "finished": None, "ok": None, "output": "", "_long": long}
    with JLOCK:
        if long and any(j["finished"] is None and j["_long"] for j in JOBS):
            return None                     # one restart/switch/refresh at a time (checked again under the lock)
        JOBS.append(job)
        # keep the last 15, but never drop one that's still running (busy() looks at this list)
        while len(JOBS) > 15:
            old = next((j for j in JOBS if j["finished"] is not None), None)
            if old is None:
                break
            JOBS.remove(old)
    log("%s: %s" % (by, action))

    def run():
        try:
            ok, out = fn()
        except Exception as e:
            ok, out = False, "error: %s" % e
        out = str(out)
        with JLOCK:
            job.update(ok=ok, output=out[-4000:], finished=int(time.time()))
        last = (out.strip().splitlines() or [""])[-1].strip()[:160]
        log("%s: %s -> %s: %s" % (by, action, "ok" if ok else "failed", last))
    if long:
        threading.Thread(target=run, daemon=True).start()
    else:
        run()
    return job


# ---------- live view ----------
# Pay poller: asks Darkbloom for recent pay every 15 s, always (_pay_loop says why). Rows are kept by id for 2 hours, so every viewer shares
# one copy. The token is read from its file for each call and never logged or sent anywhere
# but Darkbloom's API.
PAYID = {}                            # id -> the session that earned it (macs.py)
PAY, PLOCK = {}, threading.Lock()   # id -> (unix time, model, micro-usd, prompt tokens, completion tokens)
_pay = {"ok_at": None, "err": None, "balance": None}
_seen = {"at": 0}


def watched():
    return time.time() - _seen["at"] < WATCH_SEC


def poll_pay():
    try:
        with open(TOKEN) as f:
            token = f.read().strip()
        req = urllib.request.Request(EARN_URL, headers={"Authorization": "Bearer " + token, "User-Agent": "studio-dashboard"})
        with urllib.request.urlopen(req, timeout=20) as r:
            body = json.loads(r.read().decode())
        rows = body.get("earnings") or [] if isinstance(body, dict) else []
        # The same answer carries the balance (BloomGauge reads it from here every 20 s); the
        # 5-minute collector was the only place we read it before. (2026-11-15)
        bal = {k: num(body.get(k + "_balance_micro_usd"), None) for k in ("available", "withdrawable")} if isinstance(body, dict) else {}
        bal = {"balance_usd": bal["available"] / 1e6, "withdrawable_usd": (bal["withdrawable"] if bal["withdrawable"] is not None else bal["available"]) / 1e6,
               "at": int(time.time())} if bal.get("available") is not None else None
        cutoff = int(time.time()) - 2 * 3600
        with PLOCK:
            for x in rows if isinstance(rows, list) else []:
                try:
                    t = epoch_iso(x["created_at"])
                    if cutoff <= t <= time.time() + 300:          # a future-dated row would inflate today
                        PAY[int(x["id"])] = (t, str(x.get("model") or ""), int(x.get("amount_micro_usd") or 0),
                                             int(x.get("prompt_tokens") or 0), int(x.get("completion_tokens") or 0))
                        PAYID[int(x["id"])] = x.get("provider_id") or None
                except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
                    continue                                       # one bad row, not the whole poll
            for k in [k for k, v in PAY.items() if v[0] < cutoff]:
                del PAY[k]
                PAYID.pop(k, None)
            _pay.update(ok_at=int(time.time()), err=None, balance=bal or _pay.get("balance"))
        # Into the job database at once (the collector used to be the only writer, every 5
        # minutes), then every total from there. (2026-11-16)
        con = jobs_db.connect()
        try:
            jobs_db.import_rows(con, rows)
            con.commit()
            tot = db_totals(time.time(), con)
        finally:
            con.close()
        with PLOCK:
            _pay["totals"] = tot
    except Exception as e:
        with PLOCK:
            _pay["err"] = str(e)[:80]


def _pay_loop():
    # Always on, like BloomGauge's 20-second earnings read: the balance and today's pay are
    # current the moment a page opens. It used to run only within 2 minutes of the last page
    # request, so a page left open on its live stream fell back to the 5-minute balance and
    # disagreed with BloomGauge. (2026-11-15)
    while True:
        poll_pay()
        time.sleep(POLL_SEC)


def num(x, default=0):
    """A sane number from a file we don't fully trust, else default: finite, not true/false,
    and under 1e15 in size (huge values gave nonsense times or overflowed later)."""
    if isinstance(x, bool):
        return default
    try:
        v = float(x)
        return v if math.isfinite(v) and abs(v) < 1e15 else default
    except (TypeError, ValueError, OverflowError):
        return default


def src(m):
    return "sandbox" if m.startswith("sandbox") else "reward" if m == "base_reward" else "inference"


GZIP_TYPES = {"application/json", "text/javascript", "text/css", "text/html"}
_gzcache = {}   # path -> (mtime, body, gzipped body), for the page and its assets


SRC_SQL = "CASE WHEN model LIKE 'sandbox%' THEN 'sandbox' WHEN model = 'base_reward' THEN 'reward' ELSE 'inference' END"


def _split(rows):
    """[(source, micro_usd, jobs)] -> {sandbox, inference, reward, total, sandbox_jobs, inference_jobs}
    (the same shape and rounding as pages.py's srcsplit)."""
    o = {"sandbox": 0, "inference": 0, "reward": 0, "sandbox_jobs": 0, "inference_jobs": 0}
    for k, micro, n in rows:
        o[k] = rn((micro or 0) / 1e6, 4)
        if k != "reward":
            o[k + "_jobs"] = n
    o["total"] = rn(o["sandbox"] + o["inference"] + o["reward"], 4)
    return o


MODEL_SQL = "model NOT LIKE 'sandbox%' AND model <> 'base_reward'"   # model jobs, one model each
_days = {"key": None, "at": 0, "past": {}}
DLOCK = threading.Lock()


def _day0(now):
    lt = time.localtime(now)
    return int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))), time.strftime("%Y-%m-%d", lt)


def db_days(now, con):
    """Pay and jobs per local day and model, all history: {day: {model: [micro_usd, jobs]}}.
    Every Sandbox slot (sandbox:linux-arm64-8cpu-32gb ...) is one key, "sandbox". Finished
    days are kept and re-read every 10 minutes (0.17 s for all history); today is read each
    time (3 ms). For the Earnings calendar's ranges and model filter. (2026-11-17)"""
    day0, today = _day0(now)
    key = "CASE WHEN model LIKE 'sandbox%' THEN 'sandbox' ELSE model END"
    with DLOCK:
        if _days["key"] != today or now - _days["at"] >= 600:
            past = {}
            for d, m, micro, n in con.execute(
                    "SELECT date(t, 'unixepoch', 'localtime') AS d, " + key + " AS k, SUM(amount_micro_usd), COUNT(*) "
                    "FROM jobs WHERE t < ? GROUP BY d, k", (day0,)):
                past.setdefault(d, {})[m] = [micro or 0, n]
            _days.update(key=today, at=now, past=past)
        past = _days["past"]
    tod = {m: [micro or 0, n] for m, micro, n in con.execute(
        "SELECT " + key + " AS k, SUM(amount_micro_usd), COUNT(*) FROM jobs WHERE t >= ? GROUP BY k", (day0,))}
    return dict(past, **{today: tod}) if tod else dict(past)


_prices = {"mtime": None, "path": None, "prices": {}}
CHECK_MIN_JOBS = 50     # fewer jobs with tokens than this in 7 days: no pay check (too noisy)
CHECK_OK = 0.95         # paid at least this share of list = fine (cached input and price changes move it a little)
PER_HOUR_MIN = 30       # minutes serving before pay per hour is shown (fewer is too noisy)
CHECK_HIGH = 1.2        # paid more than this share of list = "high": likely a wrong price row, not a windfall


def load_prices(path=PRICING, changes_path=PRICE_CHANGES):
    """Darkbloom's list prices from pricing.json as {model id: {"input", "output"}} in USD per
    1M tokens (the file holds micro-dollars per 1M). {} if it's missing or unreadable. Re-read
    only when the file changes. (2026-12-09)
    A model whose price changed also gets "changed" (epoch): the last prices seen and when each
    changed are kept in changes_path, so this survives restarts. The pay check uses it to avoid
    calling a week valued at a new price "underpaid" (review, 2026-12-09)."""
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return {}
    if _prices["path"] == path and _prices["mtime"] == mt:
        return _prices["prices"]
    out = {}
    try:
        with open(path) as f:
            rows = json.load(f).get("prices")
        for p in rows if isinstance(rows, list) else []:
            if isinstance(p, dict) and isinstance(p.get("model"), str) and p["model"] and \
                    all(isinstance(p.get(k), (int, float)) and not isinstance(p.get(k), bool) for k in ("input_price", "output_price")):
                out[p["model"]] = {"input": rn(p["input_price"] / 1e6, 6), "output": rn(p["output_price"] / 1e6, 6)}
    except (OSError, ValueError, AttributeError, TypeError):
        out = {}
    if out:
        try:
            with open(changes_path) as f:
                st = json.load(f)
            seen, changed = st.get("prices") or {}, st.get("changed") or {}
            if not isinstance(seen, dict) or not isinstance(changed, dict):
                raise ValueError
        except (OSError, ValueError, AttributeError):
            seen, changed = {}, {}
        now, dirty = time.time(), False
        for m, p in out.items():
            old = seen.get(m)
            if isinstance(old, dict) and (old.get("input"), old.get("output")) != (p["input"], p["output"]):
                changed[m], dirty = now, True
            if old != p:
                seen[m], dirty = dict(p), True
        if dirty:
            try:
                os.makedirs(os.path.dirname(changes_path) or ".", exist_ok=True)
                with open(changes_path + ".new", "w") as f:
                    json.dump({"prices": seen, "changed": changed}, f)
                os.replace(changes_path + ".new", changes_path)
            except OSError:
                pass
        for m, t in changed.items():
            if m in out and isinstance(t, (int, float)):
                out[m]["changed"] = t
    _prices.update(path=path, mtime=mt, prices=out)
    return out


def db_models(now, con, days, prices=None, mine=None):
    """Each model's pay and jobs today, in the last 24 h and 7 days, and all time, plus its
    last paid job: the per-model figures BloomGauge shows. Newest-earning first. (2026-11-17)"""
    day0, _ = _day0(now)
    out, own, mine = {}, {}, mine or con
    for name, frm in (("today", day0), ("last24", now - 86400), ("last7", now - 7 * 86400)):
        for m, micro, n, last in con.execute(
                "SELECT model, SUM(amount_micro_usd), COUNT(*), MAX(t) FROM jobs WHERE t >= ? AND " + MODEL_SQL + " GROUP BY model", (frm,)):
            r = out.setdefault(m, {"model": m, "last_t": 0})
            r[name] = {"usd": rn((micro or 0) / 1e6, 4), "jobs": n}
            r["last_t"] = max(r["last_t"], int(last or 0))
    allm = {}
    for d in days.values():
        for m, (micro, n) in d.items():
            if m not in ("sandbox", "base_reward"):
                a = allm.setdefault(m, [0, 0])
                a[0] += micro
                a[1] += n
    for m, (micro, n) in allm.items():
        r = out.setdefault(m, {"model": m, "last_t": 0})
        r["all"] = {"usd": rn(micro / 1e6, 4), "jobs": n}
    if any(not r["last_t"] for r in out.values()):
        for m, last in con.execute("SELECT model, MAX(t) FROM jobs WHERE " + MODEL_SQL + " GROUP BY model"):
            if m in out and not out[m]["last_t"]:
                out[m]["last_t"] = int(last or 0)
    z = {"usd": 0, "jobs": 0}
    for r in out.values():
        for k in ("today", "last24", "last7", "all"):
            r.setdefault(k, dict(z))
    # Tokens and the pay check, over the last 7 days' jobs that have token counts only, so a
    # job without them never weighs pay against zero tokens. (2026-12-09)
    tok = {m: (pi or 0, po or 0, n, micro or 0) for m, pi, po, n, micro in con.execute(
        "SELECT model, SUM(prompt_tokens), SUM(completion_tokens), COUNT(*), SUM(amount_micro_usd) FROM jobs "
        "WHERE t >= ? AND prompt_tokens IS NOT NULL AND completion_tokens IS NOT NULL AND " + MODEL_SQL + " GROUP BY model",
        (now - 7 * 86400,))}
    # Minutes serving: 10-minute blocks with at least one paid job, so models loaded for
    # different lengths of time compare per hour, not by total (2026-12-09).
    # The block still running counts only the minutes gone by, and per hour waits for
    # PER_HOUR_MIN minutes: early in the day one job used to project x6 (2026-12-09).
    cur = int(now // 600)
    for name, frm in (("today", day0), ("last7", now - 7 * 86400)):
        for m, blocks, last, micro in mine.execute(
                "SELECT model, COUNT(DISTINCT CAST(t / 600 AS INTEGER)), MAX(CAST(t / 600 AS INTEGER)), SUM(amount_micro_usd) FROM jobs "
                "WHERE t >= ? AND amount_micro_usd > 0 AND " + MODEL_SQL + " GROUP BY model", (frm,)):
            if m in out:
                own[m, name] = (micro or 0) / 1e6      # this Mac's pay, over this Mac's serving time
                mins = blocks * 10
                if last == cur:
                    mins += min(10, round((now - cur * 600) / 60)) - 10
                out[m][name]["serving_min"] = mins
    for m, r in out.items():
        for name in ("today", "last7"):
            x = r[name]
            x.setdefault("serving_min", 0)
            x["per_hour"] = rn(own.get((m, name), 0) / (x["serving_min"] / 60), 4) if x["serving_min"] >= PER_HOUR_MIN else None
    prices = prices or {}
    for m, r in out.items():
        pi, po, n, micro = tok.get(m, (0, 0, 0, 0))
        r["last7"].update(tokens_in=pi, tokens_out=po)
        p = prices.get(m)
        r["price"] = {"input": p["input"], "output": p["output"]} if p else None
        listv = (pi * p["input"] + po * p["output"]) if p else 0     # micro-dollars: USD per 1M x tokens
        if p and listv > 0 and n >= CHECK_MIN_JOBS:
            of = rn(micro / listv, 3)
            r["check"] = {"of_list": of, "jobs": n, "ok": CHECK_OK <= of <= CHECK_HIGH}
            if of > CHECK_HIGH:
                r["check"]["high"] = True
            # A price change inside the 7 days values the whole week at the new price, so a low
            # reading then is the change, not underpayment: say so instead of warning.
            if isinstance(p.get("changed"), (int, float)) and p["changed"] >= now - 7 * 86400:
                r["check"].update(ok=True, price_changed=True)
                r["check"].pop("high", None)
        else:
            r["check"] = None
    return sorted(out.values(), key=lambda r: (-r["last7"]["usd"], -r["all"]["usd"]))


def db_totals(now, con=None, prices=None):
    """Every money figure the pages show, straight from the job database (which the pay check
    fills every 15 s): today and yesterday (calendar days), the last 24 h and 7 days, all time,
    and pay per clock hour for the last 24 hours. A few small indexed queries, ~50 ms.
    Before 2026-11-16 these came from the 5-minute pages plus the pay seen since, stitched
    together in the page; now there is one source.
    2026-11-17: also each model on its own (models, and models per hour), like BloomGauge."""
    own, mine = con is None, None
    con = con or jobs_db.connect()
    try:
        lt = time.localtime(now)
        day0 = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
        yl = time.localtime(day0 - 43200)
        yday0 = int(time.mktime((yl.tm_year, yl.tm_mon, yl.tm_mday, 0, 0, 0, 0, 0, -1)))
        q = lambda where, args=(): _split(con.execute(
            "SELECT %s AS k, SUM(amount_micro_usd), COUNT(*) FROM jobs WHERE %s GROUP BY k" % (SRC_SQL, where), args).fetchall())
        hour0 = int(now - now % 3600)
        hours = {int(h): {} for h in range(hour0 - 23 * 3600, hour0 + 1, 3600)}
        for h, k, micro, n in con.execute(
                "SELECT CAST(t - (t %% 3600) AS INTEGER) AS h, %s AS k, SUM(amount_micro_usd), COUNT(*) FROM jobs "
                "WHERE t >= ? GROUP BY h, k" % SRC_SQL, (hour0 - 23 * 3600,)):
            if int(h) in hours:
                hours[int(h)][k] = (micro, n)
        hmodels = {}
        for h, m, micro, n in con.execute(
                "SELECT CAST(t - (t % 3600) AS INTEGER) AS h, model, SUM(amount_micro_usd), COUNT(*) FROM jobs "
                "WHERE t >= ? AND " + MODEL_SQL + " GROUP BY h, model", (hour0 - 23 * 3600,)):
            hmodels.setdefault(int(h), {})[m] = {"usd": rn((micro or 0) / 1e6, 5), "jobs": n}
        first, = con.execute("SELECT MIN(t) FROM jobs").fetchone()
        allt = q("1")
        days = db_days(now, con)
        tod = dict(q("t >= ?", (day0,)), day=time.strftime("%Y-%m-%d", lt))
        try:
            import macs
            many = macs.current(int(now), con)
            mine = jobs_db.connect(this_mac=True) if many else None
        except Exception:                       # never lose the totals over the split
            many = mine = None
        return {
            **({"macs": many} if many else {}),
            "at": now,
            "today": tod,
            "yesterday": dict(q("t >= ? AND t < ?", (yday0, day0)), day=time.strftime("%Y-%m-%d", time.localtime(yday0))),
            "last24": q("t >= ?", (now - 86400,)),
            "last7": q("t >= ?", (now - 7 * 86400,)),
            "all": dict(allt, jobs=con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], first_job=int(first) if first else None),
            "hourly": [dict({"t": h, "models": hmodels.get(h, {})}, **_split([(k, v[0], v[1]) for k, v in d.items()]))
                       for h, d in sorted(hours.items())],
            "models": db_models(now, con, days, load_prices() if prices is None else prices, mine),
            "eod": eod_estimate(now, con, tod["total"]),
        }
    finally:
        if mine:
            mine.close()
        if own:
            con.close()


# /api/series ranges: (seconds shown, bucket seconds), about 24 to 42 bars each
SERIES = {"1h": (3600, 120), "3h": (10800, 300), "6h": (21600, 600), "12h": (43200, 1200),
          "24h": (86400, 3600), "3d": (259200, 7200), "7d": (604800, 14400)}


def series_view(now, rng, con=None):
    """Model jobs per model over time (2026-11-17, like BloomGauge's "cents per hour" chart):
    pay as dollars per hour and output tokens per hour, in fixed buckets, newest last. The
    last bucket is still filling, so its rate is over the time it has run so far."""
    span, step = SERIES.get(rng, SERIES["24h"])
    end = int(now - now % step) + step
    start = end - span
    own = con is None
    con = con or jobs_db.connect()
    try:
        rows = con.execute(
            "SELECT CAST(t - (t % ?) AS INTEGER) AS b, model, SUM(amount_micro_usd), SUM(COALESCE(completion_tokens, 0)), COUNT(*) "
            "FROM jobs WHERE t >= ? AND " + MODEL_SQL + " GROUP BY b, model", (step, start)).fetchall()
        # all pay by source in the same buckets, for the Home pay chart's ranges (2026-11-17)
        srows = con.execute(
            "SELECT CAST(t - (t % ?) AS INTEGER) AS b, " + SRC_SQL + " AS k, SUM(amount_micro_usd), COUNT(*) "
            "FROM jobs WHERE t >= ? GROUP BY b, k", (step, start)).fetchall()
    finally:
        if own:
            con.close()
    src_by = {}
    for b, k, micro, n in srows:
        src_by.setdefault(int(b), []).append((k, micro, n))
    by = {}
    for b, m, micro, tok, n in rows:
        by.setdefault(int(b), {})[m] = (micro or 0, tok or 0, n)
    out = []
    for b in range(start, end, step):
        hrs = max(60.0, min(step, now - b)) / 3600.0       # the running bucket: time so far
        d = by.get(b, {})
        out.append(dict({"t": b, "live": b + step > now,
                         "usd_h": {m: rn(v[0] / 1e6 / hrs, 5) for m, v in d.items()},
                         "tok_h": {m: int(v[1] / hrs) for m, v in d.items()},
                         "jobs": {m: v[2] for m, v in d.items()},
                         # pay in the bucket (not per hour), same shape as the totals' hourly rows
                         "models": {m: {"usd": rn(v[0] / 1e6, 5), "jobs": v[2]} for m, v in d.items()}},
                        **_split(src_by.get(b, []))))
    return {"at": now, "range": rng if rng in SERIES else "24h", "step": step, "rows": out}


_eod = {"key": None, "avg": None}


def eod_estimate(now, con, today_total):
    """Today's likely total by midnight: pay so far, plus what the last 7 complete days earned
    on average in the hours still to come (the current hour by the part left). The hourly
    averages are worked out once a day. (2026-11-17, like BloomGauge's "end of day")"""
    day0, today = _day0(now)
    if _eod["key"] != today:
        sums = [0.0] * 24
        for h, micro in con.execute(
                "SELECT CAST(strftime('%H', t, 'unixepoch', 'localtime') AS INTEGER) AS h, SUM(amount_micro_usd) FROM jobs "
                "WHERE t >= ? AND t < ? GROUP BY h", (day0 - 7 * 86400, day0)):
            sums[int(h)] = (micro or 0) / 1e6
        first, = con.execute("SELECT MIN(t) FROM jobs").fetchone()
        days = min(7, max(0, int((day0 - (first or day0)) // 86400)))
        _eod.update(key=today, avg=[x / days for x in sums] if days else None, days=days)
    if not _eod["avg"]:
        return None
    lt = time.localtime(now)
    left = _eod["avg"][lt.tm_hour] * (1 - (lt.tm_min * 60 + lt.tm_sec) / 3600.0) + sum(_eod["avg"][lt.tm_hour + 1:])
    return {"usd": rn(today_total + left, 2), "rest": rn(left, 4), "days": _eod["days"]}


_scores = {"at": 0, "val": None}
SLOCK = threading.Lock()


def scores_view(now):
    """/api/scores: load vs usual for every model on the network, and how often our pick was
    right in hours when two models served side by side, plus how often the hourly estimate
    held (insights.py). Inputs change every 5 minutes, so this is rebuilt at most once a
    minute. (2026-11-17, after BloomGauge)"""
    import scoring
    with SLOCK:
        if _scores["val"] is not None and now - _scores["at"] < 60:
            return _scores["val"]
        rows = read_jsonl_tail(os.path.join(DIR, "network-history.jsonl"), 7 * 288 + 50)
        nh = [r for r in rows if isinstance(r.get("t"), (int, float)) and isinstance(r.get("m"), dict)]
        for r in nh:
            r["m"] = {k: v for k, v in r["m"].items() if isinstance(v, list) and len(v) >= 2
                      and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v[:2])}
        st = read_jsonl_tail(os.path.join(DIR, "status.jsonl"), 7 * 288 + 50)
        sh = read_jsonl_tail(os.path.join(DIR, "shadow-manager.jsonl"), 7 * 288 + 50)
        ms = models()
        con = jobs_db.connect(this_mac=True)
        try:
            pay = {(int(h), m): (micro or 0) / 1e6 for h, m, micro in con.execute(
                "SELECT CAST(t - (t % 3600) AS INTEGER), model, SUM(amount_micro_usd) FROM jobs WHERE t >= ? AND model IN ("
                + ",".join("?" * len(ms)) + ") GROUP BY 1, 2", [now - 8 * 86400] + ms)}
        finally:
            con.close()
        ins = cached_json(os.path.join(DIR, "insights.json"), {}) or {}
        load = scoring.load_view(nh, now, mine=tuple(ms))
        for m in load["models"]:
            m["name"] = short(m["model"])                  # "Qwen 3.6 35B", not its raw id
        val = {"at": now, "load": load,
               "picks": scoring.pick_view(st, sh, pay, now, candidates=set(ms)),
               "estimates": ins.get("scores") if isinstance(ins.get("scores"), dict) else None}
        _scores.update(at=now, val=val)
        return val


def read_jsonl_tail(path, n):
    """The last n JSON lines of a file (bad lines skipped), without loading the whole file."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - n * 1200))
            lines = f.read().splitlines()[-n:]
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            x = json.loads(ln)
        except ValueError:
            continue
        if isinstance(x, dict):
            out.append(x)
    return out


def days_view(now):
    """/api/days: the Earnings calendar's history, {days: [{day, by: {model: [usd, jobs]}}],
    first_job}. Today is live (same database the 15-second pay check fills)."""
    con = jobs_db.connect()
    try:
        days = db_days(now, con)
        first, = con.execute("SELECT MIN(t) FROM jobs").fetchone()
    finally:
        con.close()
    return {"at": now, "first_job": int(first) if first else None,
            "days": [{"day": d, "by": {m: [rn(v[0] / 1e6, 6), v[1]] for m, v in sorted(by.items())}} for d, by in sorted(days.items())]}


def live_pay(now):
    """Pay, live: the payouts the 15-second check saw (last 2 h), the balance from the same
    answer, and every total from the job database (db_totals, refreshed after each check)."""
    with PLOCK:
        rows = list(PAY.values())
        newest = sorted(PAY.items(), key=lambda kv: -kv[1][0])[:30]
        sessions = dict(PAYID)
        ok_at, err, balance, totals = _pay["ok_at"], _pay["err"], _pay.get("balance"), _pay.get("totals")
    who = {}
    if (totals or {}).get("macs"):         # several Macs: which one earned each payout
        import macs
        who = macs.names_by_id()
    minutes = [now - now % 60 - (59 - i) * 60 for i in range(60)]
    by_min = {}
    for t, m, u, _, _ in rows:
        if t >= minutes[0]:
            d = by_min.setdefault(t - t % 60, {"inference": 0, "sandbox": 0, "reward": 0})
            d[src(m)] += u
    total = lambda frm: sum(u for t, _, u, _, _ in rows if t >= frm) / 1e6
    have_hour = ok_at is not None and rows and min(r[0] for r in rows) <= now - 3300
    pay_of = lambda r: {"t": r[0], "model": r[1], "usd": rn(r[2] / 1e6, 4)}
    sb_rows = [r for r in rows if r[1].startswith("sandbox")]
    return {"ok": ok_at is not None and now - ok_at < 90 and totals is not None, "polled_at": ok_at, "error": err,
            "minutes": [dict({"t": m}, **{k: rn(v / 1e6, 5) for k, v in by_min.get(m, {"inference": 0, "sandbox": 0, "reward": 0}).items()})
                        for m in minutes],
            "last_10m": rn(total(now - 600), 4), "last_60m": rn(total(now - 3600), 4) if have_hour else None,
            "rate_10m": rn(total(now - 600) * 6, 4),
            "balance": balance, "totals": totals, "today": (totals or {}).get("today", {}),
            "last_pay": pay_of(max(rows, key=lambda r: r[0])) if rows else None,
            "last_sandbox": pay_of(max(sb_rows, key=lambda r: r[0])) if sb_rows else None,
            # the newest 30 payouts, like the console's Recent activity
            "recent": [dict({"t": t, "model": m, "usd": rn(u / 1e6, 6), "tokens_in": pi, "tokens_out": po},
                            **({"mac": who[sessions.get(k)]} if sessions.get(k) in who else {})) for k, (t, m, u, pi, po) in newest]}


_sb = {"agent_seen": {}, "agent_ended": set(), "ended_at": None}
_ml = {"at": 0, "val": None}


def model_loaded_at():
    """When Darkbloom last loaded a model (it hashes the weights on every load); cached 20 s."""
    if time.time() - _ml["at"] >= 20:
        import collect
        _ml["at"] = time.time()
        v = collect.model_loaded_at()
        if v is not None:
            _ml["val"] = v
    return _ml["val"]


def agent_start(alloc):
    sessions = read_json(AGENT_SESSIONS, [])
    for x in sessions if isinstance(sessions, list) else []:
        if isinstance(x, dict) and x.get("alloc") == alloc and num(x.get("start")):
            return int(num(x["start"]))
    return None


def tail(path, n):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size, data = f.tell(), b""
            while size > 0 and data.count(b"\n") <= n:
                step = min(size, 1 << 16)
                size -= step
                f.seek(size)
                data = f.read(step) + data
        return data.decode("utf-8", "replace").splitlines(True)[-n:]
    except OSError:
        return []


def sandbox_live(now):
    """Whether a Sandbox job or agent session is running right now, from the end of the agent's
    log. A worker starts when Darkbloom assigns a job; model work is held from then on, about
    30 s before job_started. It ends with job_finished or worker_exited. Agent sessions log
    agent_session_worker_started/exited with no timestamps, so their start is when this server
    first saw them (or agent_sessions.py's better guess). (2026-11-09)"""
    sb = {"running": False, "starting": False, "since": None, "kind": None, "ended_at": _sb["ended_at"], "model_loaded_at": model_loaded_at()}
    lines = tail(SBLOG, 400)
    opened = {}
    seen_before = set(_sb["agent_seen"])     # only an exit we saw happen counts as "just ended"
    for i, l in enumerate(lines):
        m = re.search(r"agent_session_worker_started allocation_id=(\S+)", l)
        if m:
            w = m.group(1)
            if w not in _sb["agent_seen"]:
                _sb["agent_seen"][w] = agent_start(w) or now
                if len(_sb["agent_seen"]) > 500:      # keep it small: forget the oldest
                    for k in list(_sb["agent_seen"])[:100]:
                        _sb["agent_seen"].pop(k, None)
            p = re.search(r"profile=(\S+)", l)
            opened[w] = {"agent": True, "started": _sb["agent_seen"][w], "last": None, "idx": i, "profile": p.group(1) if p else None}
            continue
        m = re.search(r"agent_session_worker_exited allocation_id=(\S+)", l)
        if m:
            w = m.group(1)
            opened.pop(w, None)
            if w in seen_before and w not in _sb["agent_ended"]:
                _sb["ended_at"] = now
            _sb["agent_ended"].add(w)
            continue
        m = re.search(r"worker_started allocation_id=(\S+)", l)
        if m:
            p = re.search(r"profile=(\S+)", l)
            opened[m.group(1)] = {"started": None, "last": None, "idx": i, "profile": p.group(1) if p else None}
            continue
        m = re.search(r"worker_exited worker=(\S+)", l)
        if m:
            opened.pop(m.group(1), None)
            continue
        m = re.search(r"worker=(\S+)", l)
        if m:
            w = m.group(1)
            a = re.search(r'"at":([0-9.eE+-]+)', l)
            at = num(a.group(1), None) if a else None
            if '"event":"job_finished"' in l:
                opened.pop(w, None)
                if at:
                    _sb["ended_at"] = max(_sb["ended_at"] or 0, int(at))
                continue
            o = opened.setdefault(w, {"started": None, "last": None, "idx": i})
            if at:
                o["last"] = at
            if '"event":"job_started"' in l:
                o["started"] = at
    live = [o for o in opened.values()
            if (now - o["started"] < 12 * 3600 if o.get("agent") else
                now - o["last"] < 3 * 3600 if o["last"] else len(lines) - o["idx"] < 40)]
    if live:
        # Linux and macOS jobs can run at once (one slot each). Show a job that's running over one
        # still booting, or the page flips to "starting" each time a second job begins while the
        # first is running (seen 2026-11-13). `jobs` counts them all.
        going = [x for x in live if x.get("agent") or x.get("started") is not None]
        o = max(going or live, key=lambda x: x.get("started") or x.get("last") or 0)
        sb["jobs"] = len(live)
        # each one, for the slots on the Sandbox page (2026-12-23); since is None while it boots
        sb["list"] = sorted(({"os": "linux" if (x.get("profile") or "").startswith("linux") else "macos", "agent": bool(x.get("agent")),
                              "since": int(x["started"]) if x.get("started") else None} for x in live), key=lambda x: (x["os"], x["since"] or now))
        sb.update(running=True, starting=not o.get("agent") and o.get("started") is None,
                  since=int(o.get("started") or o.get("last") or now), kind="agent" if o.get("agent") else "job", profile=o.get("profile"))
    sb["ended_at"] = _sb["ended_at"]
    if not sb["running"]:
        # Darkbloom holds model work as soon as a job is assigned, then waits for model answers in
        # progress to finish ("draining") before the job's VM starts; a long answer can take many
        # minutes, and the agent log shows nothing until the VM starts. daemon-state.json (or
        # the saved `darkbloom status`, up to 5 min old) shows the hold, so count it as a job starting. (bug seen 2026-11-12)
        # The whole hold is "in Sandbox" (the console says so too), including the gaps between
        # back-to-back jobs, when the model stays unloaded. (between-jobs gap seen 2026-11-12)
        held = daemon_hold()
        if held is None:
            held = sandbox_hold(status_text())
        if held:
            between = bool(held["since"] and (sb["ended_at"] or 0) >= held["since"])
            sb.update(running=True, starting=True, since=held["since"] or now, kind="job",
                      phase="between" if between else ("draining" if held["phase"] == "draining" else "starting"))
    return sb


def daemon_hold(now_ms=None):
    """The Sandbox hold from Darkbloom's own state file, which it rewrites every second or two
    (the same file BloomGauge watches): {"phase", "since"}, False when Darkbloom says there is no
    hold, or None when the file is missing, old or doesn't say (then `darkbloom status` decides).
    Seen the moment a job is assigned, instead of up to 20 s later. (2026-11-13)"""
    d = read_json(DSTATE, None)
    if not isinstance(d, dict):
        return None
    now_ms = now_ms if now_ms is not None else time.time() * 1000
    if not (0 <= now_ms / 1000 - num(d.get("written_at"), 0) <= 30):
        return None
    ah = d.get("addon_hold")
    if not isinstance(ah, dict) or not isinstance(ah.get("holds"), list):
        return None
    for h in ah["holds"]:
        if not isinstance(h, dict) or h.get("addon") != "io.darkbloom.sandbox":
            continue
        exp = num(h.get("lease_expires_at_ms"), 0)
        if exp and exp < now_ms - 5000:           # a lease that ran out is not a hold
            continue
        since = num(h.get("since_ms"), 0)
        phase = h.get("state") if isinstance(h.get("state"), str) else "held"
        return {"phase": phase, "since": int(since / 1000) if since else None}
    return False


def hold_signature():
    """Cheap fingerprint of what the Sandbox is doing: the hold in daemon-state.json and the size
    of the agent log. When it changes, the live loop sends an update at once."""
    d = read_json(DSTATE, None)
    holds = d.get("addon_hold", {}).get("holds") if isinstance(d, dict) and isinstance(d.get("addon_hold"), dict) else None
    sig = tuple((h.get("hold_id"), h.get("state")) for h in holds if isinstance(h, dict)) if isinstance(holds, list) else None
    try:
        size = os.stat(SBLOG).st_size
    except OSError:
        size = None
    return (sig, size)


def status_text(now=None):
    """`darkbloom status` text, re-read at most every STATUS_SEC (shared by the live view and the
    status checks): the collector's status.txt while it's under STATUS_FILE_MAX old, otherwise
    our own `darkbloom status`, at most every STATUS_RUN_SEC (see STATUS_FILE_MAX)."""
    now = time.time() if now is None else now
    if now - _st["at"] < STATUS_SEC:
        return _st["text"]
    _st["at"] = now
    path = os.path.join(DIR, "status.txt")
    try:
        age = now - os.stat(path).st_mtime
        with open(path) as fh:
            txt = fh.read().rstrip("\n")
    except OSError:
        age, txt = None, ""
    if txt and age is not None and age <= STATUS_FILE_MAX:
        _st["text"] = txt
    elif now - _st.get("ran", 0) >= STATUS_RUN_SEC:
        import collect
        _st.update(text=collect.run_out([B, "status"], "status.txt"), ran=now)
    return _st["text"]


def sandbox_hold(status_text):
    """The Sandbox hold on model work from `darkbloom status`, e.g. "Not serving: held by add-on
    io.darkbloom.sandbox: draining since 2026-11-13T03:39:44Z; lease expires in 51s"."""
    for l in (status_text or "").splitlines():
        if l.startswith("Not serving: held by add-on io.darkbloom.sandbox"):
            m = re.search(r"io\.darkbloom\.sandbox:\s*([a-z_]+)(?: since (\S+?))?[;,\s]", l + " ")
            since = None
            if m and m.group(2):
                try:
                    since = epoch_iso(m.group(2))
                except ValueError:
                    since = None
            return {"phase": m.group(1) if m else "held", "since": since}
    return None


_mach = {"at": 0, "val": None}
_dsk = {"at": 0, "val": []}


def drives():
    """Free space on the Studio's drives, at most once a minute. df, not a call in this process,
    so a drive that stops answering costs one 10 s timeout and never the server. A drive that
    isn't there says so. (2026-12-23)"""
    if time.time() - _dsk["at"] >= 60:
        got, want = {}, [("internal", "/")] + [(d["key"], d["path"]) for d in settings.get("drives")]
        for l in _cmd(["df", "-k"] + [p for _, p in want]).splitlines()[1:]:
            m = re.match(r"\S+\s+(\d+)\s+\d+\s+(\d+)\s+\d+%\s+\d+\s+\d+\s+\d+%\s+(/.*)$", l)
            if m:
                got[m.group(3)] = (int(m.group(1)) * 1024 / 1e9, int(m.group(2)) * 1024 / 1e9)
        _dsk.update(at=time.time(), val=[{"key": k, "total_gb": round(got[p][0]), "free_gb": round(got[p][1])} if p in got else {"key": k, "missing": True}
                                         for k, p in want] if got else [])
    return _dsk["val"]


def _cmd(args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return ""


SOC_SEC = 60           # soc_temp.py at most once a minute (was every machine() refresh, ~10-20 s, until
                       # 2026-12-10): each run opens an IOHID connection in WindowServer, which leaks.
_soc = {"at": 0, "val": None}


def soc_temps():
    """Chip and SSD temperatures (C), the Mac's own power (W) and GPU busy %, read without root by soc_temp.py
    in its own process (so a sensor problem can't affect this server). Empty dict if unavailable.
    Cached SOC_SEC; a failed read is cached too, so a broken sensor isn't retried every refresh."""
    if _soc["val"] is not None and time.time() - _soc["at"] < SOC_SEC:
        return _soc["val"]
    val = _soc_read()
    _soc.update(val=val, at=time.time())
    return val


def _soc_read():
    try:
        r = json.loads(_cmd(["/usr/bin/python3", os.path.join(os.path.dirname(os.path.abspath(__file__)), "soc_temp.py")]) or "{}")
    except ValueError:
        return {}
    t = r.get("temps", {}) if isinstance(r.get("temps"), dict) else {}
    die = [v for k, v in t.items() if k.startswith("PMU tdie")]
    ssd = [v for k, v in t.items() if k.startswith("NAND")]
    return {"chip_temp_c": max(die) if die else None,
            "chip_temp_avg_c": round(sum(die) / len(die), 1) if die else None,
            "ssd_temp_c": max(ssd) if ssd else None,
            "power_w": r.get("power_w"), "gpu_pct": r.get("gpu_pct")}


def machine():
    """Machine health, like the console's machine card: Darkbloom's own state file (GPU memory,
    requests running, connection) plus macOS for CPU, memory and thermal. Cached 10 s."""
    if _mach["val"] is not None and time.time() - _mach["at"] < 10:
        return _mach["val"]
    try:
        d = read_json(DSTATE, {}) or {}
        cap, st, conn = d.get("capacity") or {}, d.get("stats") or {}, d.get("coordinator_connection") or {}
        act = cap.get("model_activity") or []
        try:
            cores = int(_cmd(["sysctl", "-n", "hw.logicalcpu"]).strip())
        except ValueError:
            cores = 0
        cores = cores if cores > 0 else 1
        cpu = round(sum(float(x) for x in _cmd(["ps", "-A", "-o", "%cpu="]).split()) / cores)
        vm = _cmd(["vm_stat"])
        pg = int((re.search(r"page size of (\d+)", vm) or [None, 16384])[1])
        pages = lambda k: int((re.search(k + r":\s+(\d+)", vm) or [None, 0])[1])
        used = (pages("Pages active") + pages("Pages wired down") + pages("Pages occupied by compressor")) * pg / 1e9
        try:
            total = int(_cmd(["sysctl", "-n", "hw.memsize"]).strip()) / 1e9
        except ValueError:
            total = 0
        th = re.search(r"thermal warning level.*?(\d+)", _cmd(["pmset", "-g", "therm"]), re.S)
        r1 = lambda x: round(x, 1) if isinstance(x, (int, float)) else None
        val = {"at": int(d.get("written_at") or 0), "state_age": round(time.time() - float(d.get("written_at") or 0)),
               "connected": conn.get("connected"), "connected_since": int(conn.get("since") or 0),
               "last_request_at": int(conn.get("last_request_at") or 0),
               "inference_active": d.get("inference_active"), "warm": d.get("warm_models") or [],
               "running": sum(int(a.get("running") or 0) for a in act), "waiting": sum(int(a.get("waiting") or 0) for a in act),
               "gpu_active_gb": r1(cap.get("gpu_memory_active_gb")), "gpu_cache_gb": r1(cap.get("gpu_memory_cache_gb")),
               "free_for_load_gb": r1(cap.get("free_for_load_gb")), "total_gb": cap.get("total_memory_gb") or settings.memory_gb() or round(total),
               "mem_used_gb": round(used, 1), "mem_pct": round(used / total * 100) if total else None, "cpu_pct": cpu, "cores": cores,
               "thermal": ("Nominal" if int(th.group(1)) == 0 else "Warning level %s" % th.group(1)) if th else "Nominal",
               "requests": st.get("requests_served"), "tokens_out": st.get("tokens_generated"), "tokens_in": st.get("prompt_tokens_processed"),
               "cancelled": st.get("cancellations_partial_complete"), "usage_gaps": st.get("usage_gaps")}
        val.update(soc_temps())
        val["drives"] = drives()
        # written by a separate UPS script (settings.py, addons.ups)
        u = (read_json(os.path.join(DIR, "ups.json"), {}) or {}) if settings.addon("ups") else {}
        val["ups"] = {"status": {"OL": "On mains", "OB": "ON BATTERY", "LB": "LOW BATTERY"}.get(str(u.get("status", "")).split(" ")[0], u.get("status")),
                      "charge": u.get("charge"), "runtime_min": round(u["runtime"] / 60) if isinstance(u.get("runtime"), (int, float)) else None,
                      "load": u.get("load"), "age_s": round(time.time() - u["t"]) if u.get("t") else None}
        _mach.update(val=val, at=time.time())
        return val
    except Exception as e:
        return {"error": str(e)[:80]}


def live_view():
    """Model jobs per minute over the last hour (Darkbloom's own job history, current to the
    second), the Sandbox right now, pay per minute and today, and machine health."""
    now = int(time.time())
    first_view = now - _seen["at"] > WATCH_SEC
    _seen["at"] = now
    if first_view or _pay["ok_at"] is None:
        poll_pay()                      # don't make the first viewer wait 15 s
    raw = read_usage_history(USAGE, [])
    # Darkbloom's own job history, cleaned: only entries with a real finish time (one bad entry
    # used to break the whole live view)
    done = [(num(j.get("completedAt")), num(j.get("outputTokens"))) for j in raw if isinstance(j, dict)] if isinstance(raw, list) else []
    done = [(t, o) for t, o in done if 0 < t <= now + 300]
    recent = [(t, o) for t, o in done if t >= now - 3600]
    minutes = [now - now % 60 - (59 - i) * 60 for i in range(60)]
    by_min = {}
    for t, o in recent:
        t = int(t)
        by_min.setdefault(t - t % 60, []).append(o)
    # model jobs per model in the last 10 and 60 minutes (2026-11-17), from the same history
    per_model = {}
    for j in raw if isinstance(raw, list) else []:
        if isinstance(j, dict) and isinstance(j.get("model"), str):
            t = num(j.get("completedAt"))
            if now - 3600 <= t <= now + 300:
                c = per_model.setdefault(j["model"], [0, 0])
                c[1] += 1
                c[0] += t >= now - 600
    out = {"now": now,
           "models_jobs": {m: {"jobs_10m": c[0], "jobs_60m": c[1]} for m, c in per_model.items()},
           "minutes": [{"t": m, "jobs": len(by_min.get(m, [])), "tokens": int(sum(by_min.get(m, [])))} for m in minutes],
           "jobs_10m": sum(1 for t, _ in recent if t >= now - 600), "jobs_60m": len(recent),
           "last_job_at": int(max((t for t, _ in done), default=0))}
    # each part on its own, so one bad input can't blank the rest
    for key, fn, fallback in (("sandbox", lambda: sandbox_live(now), {"running": False, "starting": False, "since": None, "kind": None,
                                                                       "ended_at": None, "model_loaded_at": None}),
                              ("pay", lambda: live_pay(now), {"ok": False, "error": "unavailable", "minutes": [], "today": {}, "recent": []}),
                              ("machine", machine, {"error": "unavailable"})):
        try:
            out[key] = fn()
        except Exception as e:
            out[key] = fallback
            log("server: live view %s: %r" % (key, e))
    return out


# ---------- live status: the advisor's checks on fresh readings ----------
_files = {}


def cached_json(path, default=None):
    """read_json, re-read only when the file changes (stats.json is over 1 MB)."""
    try:
        m = os.stat(path).st_mtime
    except OSError:
        return default
    c = _files.get(path)
    if not c or c[0] != m:
        c = (m, read_json(path, default))
        _files[path] = c
    return c[1]


_st = {"at": 0, "text": ""}
_jobs2h = {"at": 0, "rows": []}


def live_status(now):
    """The status pill, problems and "Right now" from the saved `darkbloom status` (see status_text) and
    Sandbox status (every run), with everything else as the collector last saw it."""
    import advisor
    import collect
    import pages
    # Darkbloom's state file is seconds old where `darkbloom status` can be a minute old: it decides
    # the hold and the loaded model, as it does for BloomGauge. (2026-11-15)
    st = advisor.fresh_status(status_text(), read_json(DSTATE, None), time.time())
    sb = collect.sandbox_now(st.splitlines(), mloaded=model_loaded_at())
    if time.time() - _jobs2h["at"] >= 30:
        con = jobs_db.connect(this_mac=True)
        _jobs2h.update(rows=jobs_db.export(con, since=time.time() - 7200), at=time.time())
        con.close()
    running, mode, dec = bloomgauge()
    rd = lambda n, d=None: cached_json(os.path.join(DIR, n), d)
    out = advisor.build(now, st, manager(), running, mode, dec, advisor.update_operation(), advisor.recent_jobs(now),
                        rd("insights.json"), rd("audit.json"), rd("ups.json"), sb, _jobs2h["rows"], rd("stats.json"),
                        rd("network-health.json"), rd("release-checks.json", []), [], advisor.pipeline_health(now),
                        # the outage history, so a fleet-wide outage reaches the live status too (review, 2026-12-09)
                        fleet_rows=read_jsonl_tail(os.path.join(DIR, "network-history.jsonl"), 80),
                        # the cache drive's storage check, which `darkbloom status` stopped printing (2026-12-09)
                        cache_st=advisor.cache_status_text(),
                        # the display-server leak reading the 5-min collector saves (2026-12-10)
                        ws=rd("windowserver-ports.json"), sb_pay=rd("sandbox-pay.json"))
    pill, problems = pages.pill_and_problems(out["why"]["checks"])
    n = out["now"]
    return {"at": now, "status_at": int(_st["at"]), "pill": pill, "problems": problems, "why": out["why"],
            "now": {"model": [short(x) for x in n["loaded"]], "running": n["running"], "eligible": n["eligible"],
                    "sandbox": pages.home_sandbox(sb), "jobs_10m": n["jobs_10m"], "jobs_60m": n["jobs_60m"],
                    "manager": n["manager"], "version": n["version"], "uptime": n["uptime"]}}


_once = threading.Lock()


def live_once():
    """The live view for one request: the stream's latest one when it's fresh, else one built
    now, one at a time (20 requests at once used to start 20 `darkbloom status` runs)."""
    _seen["at"] = int(time.time())
    with _once:
        v = _snap["live"]
        if v is not None and time.time() - v.get("now", 0) <= FAST_SEC + 3:
            return v
        v = live_view()
        try:
            v["status"] = live_status(v["now"])
        except Exception as e:
            v["status"] = None
            v["status_error"] = str(e)[:120]
        with _cond:
            _snap["live"] = v
            _snap["v"] += 1
            _cond.notify_all()
        return v


# ---------- the stream ----------
_snap = {"v": 0, "live": None, "pages": 0}
_cond = threading.Condition()
_viewers = {"n": 0}


def pages_written():
    return int(max((os.stat(p).st_mtime for p in glob.glob(os.path.join(WEB, "data/*.json"))), default=0))


def _live_loop():
    """Always: a fresh live view (with status) every FAST_SEC, and notice new
    page files from the collector. Nothing in here may end the loop: the server would keep
    running with a dead stream that launchd never restarts."""
    while True:
        # Note the Sandbox state before building the view: a change during the build (a second
        # or two) then still wakes the next one at once, instead of waiting FAST_SEC. (2026-11-13)
        sig = None
        try:
            sig = hold_signature()
        except Exception:
            pass
        try:
            # Always (2026-11-16): the newest view is never more than a few seconds old, so a page
            # that opens gets the truth at once instead of a snapshot from the last time anyone looked.
            if True:
                with _once:
                    v = live_view()
                    try:
                        v["status"] = live_status(v["now"])
                    except Exception as e:
                        v["status"] = None
                        v["status_error"] = str(e)[:120]
                pw = pages_written()
                with _cond:
                    _snap["live"] = v
                    _snap["pages"] = pw
                    _snap["v"] += 1
                    _cond.notify_all()
        except BaseException as e:          # noqa: B902 (even SystemExit from a helper)
            try:
                log("server: live loop: %s" % str(e)[:160])
            except BaseException:
                pass
        # Wait FAST_SEC, but wake at once when the Sandbox changes (a hold placed or released, a
        # line in the agent log): BloomGauge shows a new job within about 2 s. (2026-11-13)
        waited = 0.0
        while waited < FAST_SEC:
            time.sleep(WAKE_SEC)
            waited += WAKE_SEC
            try:
                if hold_signature() != sig:
                    break
            except Exception:
                pass


# ---------- HTTP ----------
MAX_VIEWERS = 100      # live streams at once (each holds a thread and a file handle)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "studio"
    protocol_version = "HTTP/1.1"
    # An idle or half-sent connection is dropped after 30 s instead of holding a thread and a
    # file handle for ever (about 250 of those used to lock everyone out). Live streams aren't
    # affected: they write every few seconds and only wait on the server's own updates.
    timeout = 30

    def parse_request(self):
        """Refuse what could smuggle a second request onto the same connection: chunked bodies
        (this server never reads them), and a body on anything but POST (do_GET never reads it,
        so it used to be run as the next request, with its own login header; QA 2026-11-12)."""
        if not super().parse_request():
            return False
        te = self.headers.get("Transfer-Encoding")
        cl = self.headers.get("Content-Length")
        has_body = cl not in (None, "", "0")
        if te or (has_body and self.command != "POST"):
            self.close_connection = True
            self.send_error(400, "request body not allowed here")
            return False
        return True

    def log_message(self, fmt, *args):     # no access log
        pass

    def user(self):
        u = (self.headers.get("Tailscale-User-Login") or "").strip()
        return u or None

    def send(self, code, body=b"", ctype="application/json", headers=None, gz=None):
        """gz: the body already gzipped (a cached file), else text over 1 KB is gzipped here
        when the browser accepts it. The page's script is 1.09 MB, 336 KB gzipped: over a slow
        Tailscale path that was 9 s to 50 s of blank page. (2026-11-17)"""
        if isinstance(body, str):
            body = body.encode()
        headers = dict(headers or {})
        if "gzip" in (self.headers.get("Accept-Encoding") or "") and (gz is not None or (
                len(body) > 1024 and ctype.split(";")[0] in GZIP_TYPES)):
            body = gz if gz is not None else gzip.compress(body, 5)
            headers["Content-Encoding"] = "gzip"
        if ctype.split(";")[0] in GZIP_TYPES:
            headers.setdefault("Vary", "Accept-Encoding")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, obj):
        self.send(200, json.dumps(obj, separators=(",", ":"), ensure_ascii=False), headers={"Cache-Control": "no-store"})

    def deny(self, code, msg):
        self.send(code, json.dumps({"error": msg}, ensure_ascii=False))

    def redirect(self, to):
        self.send(302, "", "text/plain", {"Location": to})

    def authorized(self):
        u = self.user()
        if (u and u in allowed_users()) or self.on_this_mac():
            return True
        path = urllib.parse.urlsplit(self.path).path
        log("denied %s %s from %s (%s)" % (self.command, path, u or "no Tailscale login", self.client_address[0]))
        self.close_connection = True
        self.deny(403, ("%s isn't allowed to open this dashboard" % u) if u else "open this through Tailscale (https://…ts.net)")
        return False

    def on_this_mac(self):
        """A browser on this Mac itself (settings.py, local_view), which may look but never act.
        Tailscale's proxy also connects from 127.0.0.1 but always adds X-Forwarded-For; the Host check
        stops another website from reading the dashboard through the visitor's browser."""
        host = re.sub(r":\d+$", "", (self.headers.get("Host") or "").strip().lower())
        return (settings.get("local_view") and self.client_address[0] == "127.0.0.1" and host in ("localhost", "127.0.0.1")
                and not any(self.headers.get(h) for h in ("X-Forwarded-For", "X-Forwarded-Host", "Forwarded", "Tailscale-User-Login")))

    def can_control(self):
        """May this device use the buttons? Tailscale's proxy sets X-Forwarded-For itself and drops
        any the caller sent; more than one address means it didn't come straight from there."""
        if settings.addon("control") is not True:
            self.deny(403, "Control is off on this Mac: it's only watched.")
            return False
        ip = (self.headers.get("X-Forwarded-For") or "").strip()
        if len(self.headers.get_all("X-Forwarded-For") or []) == 1 and ip in control_devices():
            return True
        if self.command == "POST":
            log("denied %s %s from %s on %s: not a control device" % (self.command, urllib.parse.urlsplit(self.path).path, self.user(), ip or "an unknown device"))
        self.deny(403, "This device can look but not change anything. The buttons work from the devices listed in control-devices.")
        return False

    def page(self):
        """The page, told which Mac this is (settings.for_page) so its first paint is right."""
        try:
            with open(os.path.join(WEB, APP, "index.html"), encoding="utf-8") as f:
                t = f.read()
        except OSError:
            return self.deny(404, "not found")
        esc = lambda s: html.escape(s, quote=True)
        m = settings.for_page()
        for old, new in (('name="dash" content=""', 'name="dash" content="%s"' % esc(json.dumps(m, ensure_ascii=False))),
                         ("<title>Studio</title>", "<title>%s</title>" % esc(m["name"])),
                         ('web-app-title" content="Studio"', 'web-app-title" content="%s"' % esc(m["name"]))):
            t = t.replace(old, new, 1)
        self.send(200, t, "text/html; charset=utf-8", {"Cache-Control": "no-store"})

    def file(self, path, ctype, cache):
        try:
            mt = os.stat(path).st_mtime
            c = _gzcache.get(path)
            if not c or c[0] != mt:
                with open(path, "rb") as f:
                    body = f.read()
                c = (mt, body, gzip.compress(body, 9) if len(body) > 1024 and ctype.split(";")[0] in GZIP_TYPES else None)
                if len(_gzcache) > 40:          # old builds' assets, after a few deploys
                    _gzcache.clear()
                _gzcache[path] = c
        except OSError:
            return self.deny(404, "not found")
        self.send(200, c[1], ctype, {"Cache-Control": cache}, gz=c[2])

    def do_GET(self):
        if not self.authorized():
            return
        path = urllib.parse.urlsplit(self.path).path
        if re.match(r"^/(v3|v2)(/.*)?$|^/old\.html$", path):
            return self.redirect("/")
        m = re.match(r"^/data/([a-z]+)\.json$", path)
        if m and m.group(1) in DATA_PAGES:
            # The dashboard's small per-page data files (pages.py, every 5 min).
            return self.file(os.path.join(WEB, "data/%s.json" % m.group(1)), "application/json", "no-store")
        if path == "/unpaid.json":
            # Earnings' unpaid-jobs CSV (pages.py); only Apache served it before 2026-12-09.
            return self.file(os.path.join(WEB, "unpaid.json"), "application/json", "no-store")
        m = re.match(r"^/(?:index\.html|(assets/[A-Za-z0-9_-]+\.(js|css)))?$", path)
        if m:
            # The dashboard: its page and built assets, kept in the web folder's app/. Asset names
            # carry a content hash, so they can be cached; the page itself can't.
            if m.group(1):
                ctype = {"js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8"}[m.group(2)]
                return self.file(os.path.join(WEB, APP, m.group(1)), ctype, "public, max-age=31536000, immutable")
            return self.page()
        if path == "/api/me":
            # the page shows its buttons only when this answers
            if not self.can_control():
                return
            return self.json({"user": self.user(), "manager": manager(), "bloomgauge_mode": bloomgauge_mode(), "models": models(), "busy": busy()})
        if path == "/api/settings":
            try:
                return self.json(settings.editable())
            except (OSError, ValueError, TypeError):
                return self.deny(500, "The settings can't be read.")
        if path == "/api/live":
            return self.json(dict(live_once(), sent=time.time()))     # sent: the page's clock check
        if path == "/api/stream":
            return self.stream()
        if path == "/api/days":
            return self.json(days_view(time.time()))
        if path == "/api/scores":
            return self.json(scores_view(time.time()))
        if path == "/api/series":
            rng = (urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("range") or ["24h"])[0]
            return self.json(series_view(time.time(), rng))
        if path == "/api/jobs":
            with JLOCK:
                jobs = [public_job(j) for j in JOBS][::-1]
            return self.json({"jobs": jobs})
        return self.deny(404, "not found")

    def stream(self):
        """Server-Sent Events: the newest live view right away, then each new one; a comment
        line every 20 s keeps proxies from closing a quiet connection."""
        if _viewers["n"] >= MAX_VIEWERS:
            self.close_connection = True
            return self.deny(503, "too many live viewers; try again in a minute")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.close_connection = True
        _seen["at"] = int(time.time())
        with _cond:
            _viewers["n"] += 1
            _cond.notify_all()
        sent_v, sent_pages = -1, None
        self.connection.settimeout(60)          # a viewer that stops reading is dropped
        try:
            self.wfile.write(b"retry: 5000\n\n")
            self.wfile.flush()
            # The newest view can be hours old when nobody was watching (the loop only builds
            # while someone is): build a fresh one first instead of sending that. A page opened
            # after a Sandbox job used to show "in Sandbox" and the old balance. (2026-11-16)
            live = _snap["live"]
            if live is None or time.time() - live.get("now", 0) > FAST_SEC + 3:
                try:
                    live_once()
                except Exception as e:
                    log("server: stream: first view: %s" % str(e)[:120])
            while True:
                with _cond:
                    # wait for something new (before the first snapshot exists there's nothing
                    # to send: not waiting then flooded the first viewer with keep-alives)
                    if _snap["v"] == sent_v or _snap["live"] is None:
                        _cond.wait(timeout=20)
                    v, live, pw = _snap["v"], _snap["live"], _snap["pages"]
                _seen["at"] = int(time.time())
                if v != sent_v and live is not None:
                    # sent: when this left the server, so the page can tell how far off its own
                    # clock is (a phone a minute off used to reject every update). (2026-11-16)
                    self.wfile.write(("event: live\ndata: %s\n\n" % json.dumps(dict(live, sent=time.time()), separators=(",", ":"), ensure_ascii=False)).encode())
                    if sent_pages is not None and pw != sent_pages:
                        self.wfile.write(("event: pages\ndata: %d\n\n" % pw).encode())
                    sent_v, sent_pages = v, pw
                else:
                    self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with _cond:
                _viewers["n"] -= 1

    def save_settings(self, body):
        """Names and prices (settings.save_page). They only change what the pages show, so everyone who
        may open the dashboard may set them, also where it only watches (Jerry, 2026-12-23)."""
        try:
            with SLOCK:
                now = settings.save_page(body)
        except (OSError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as e:
            log("server: settings not saved: %s" % str(e)[:120])
            return self.deny(500, "The settings file can't be read or written, so nothing was changed.")
        except ValueError as e:
            return self.deny(400, str(e))
        log("settings changed by %s: %s" % (self.user() or "a browser on this Mac", ", ".join(sorted(body))))
        self.json(now)

    def do_POST(self):
        # Read the body first, whatever the answer: left unread on a kept-alive connection it
        # would be taken for the next request. Small bodies only.
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > 65536:
            self.close_connection = True
            return self.deny(413, "too large")
        raw = self.rfile.read(n) if n > 0 else b""
        if not self.authorized():
            return
        path = urllib.parse.urlsplit(self.path).path
        if path != "/api/settings" and not self.can_control():
            return
        if path not in ("/api/action", "/api/settings"):
            return self.deny(404, "not found")
        # Only our own page can post: JSON body + a custom header (forces a CORS preflight,
        # which this server never answers) + a matching Origin when the browser sends one.
        if self.headers.get("X-Studio-Control") != "1" or not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self.deny(400, "bad request")
        origin = self.headers.get("Origin") or ""
        if origin and not same_origin(origin, self.headers.get("Host") or ""):
            return self.deny(403, "wrong origin")
        try:
            body = json.loads(raw.decode() or "{}") if raw else {}
            if not isinstance(body, dict):
                body = {}
        except (ValueError, UnicodeDecodeError, RecursionError):
            body = {}
        if path == "/api/settings":
            return self.save_settings(body)
        by = "%s (dashboard)" % self.user()
        action = str(body.get("action") or "")
        if action in ("restart", "switch"):
            if manager() == "bloomgauge":
                return self.deny(409, "BloomGauge manages Darkbloom now. Restart or switch from BloomGauge, or take control back first.")
            if busy():
                return self.deny(409, "another restart or switch is still running")
            if action == "switch":
                model = str(body.get("model") or "")
                if model not in models():
                    return self.deny(400, "unknown model")
                job = start_job("switch to " + model, by, True, lambda: gate_approved("switch " + model, timeout=SWITCH_GATE_TIMEOUT))
            else:
                job = start_job("restart", by, True, lambda: gate_approved("restart"))
            if job is None:
                return self.deny(409, "another restart or switch is still running")
            return self.json({"job": public_job(job)})
        if action == "quiet":
            mv = body.get("minutes")
            # a plain whole number only (not true, 1.9, "1_0" or other digits)
            m = mv if isinstance(mv, int) and not isinstance(mv, bool) else int(mv) if isinstance(mv, str) and re.fullmatch(r"[0-9]{1,4}", mv) else 0
            if not 1 <= m <= 1440:
                return self.deny(400, "minutes must be 1-1440")

            def quiet():
                ok, out = gate("quiet %d own use (dashboard)" % m, timeout=30)
                until = time.strftime("%-I:%M %p", time.localtime(time.time() + m * 60))
                return ok, ("quiet until %s" % until) if ok else out
            return self.json({"job": public_job(start_job("quiet %d min" % m, by, False, quiet))})
        if action == "quiet_off":
            def off():
                ok, out = gate("quiet off", timeout=30)
                return ok, "quiet mode ended" if ok else out
            return self.json({"job": public_job(start_job("quiet off", by, False, off))})
        if action == "refresh":
            def refresh():
                try:     # a stuck refresh used to lock Restart and Switch until the server restarted
                    p = subprocess.run([os.path.join(CODE, "collect.sh")], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=REFRESH_TIMEOUT)
                except subprocess.TimeoutExpired:
                    return False, "the refresh took over %d min, so it was stopped" % (REFRESH_TIMEOUT // 60)
                out = (p.stdout + p.stderr).strip()
                return p.returncode == 0, out or "dashboard data refreshed"
            job = start_job("refresh", by, True, refresh)
            if job is None:
                return self.deny(409, "a refresh, restart or switch is still running")
            return self.json({"job": public_job(job)})
        if action == "take_control":
            if bloomgauge_mode() == "best":
                return self.deny(409, "Quit BloomGauge on the Studio first, so two managers never run at once.")

            def take():
                with open(os.path.join(DIR, "manager"), "w") as f:
                    f.write("ours\n")
                return True, "our watchdog and reloads are back on; models stay as you chose them"
            return self.json({"job": public_job(start_job("take control back", by, False, take))})
        return self.deny(400, "unknown action")


def same_origin(origin, host):
    """Origin (scheme://host[:port]) names the same host and port as the Host header."""
    try:
        o = urllib.parse.urlsplit(origin)
        default = {"https": 443, "http": 80}.get(o.scheme)
        oport = o.port or default
        h = urllib.parse.urlsplit("//" + host)
        hport = h.port or default
        return bool(o.hostname) and o.hostname == (h.hostname or "") and oport == hport
    except ValueError:
        return False


MAX_CONNECTIONS = 400        # open connections at once (each is a thread and a file handle)


def raise_file_limit(want=4096):
    """launchd starts us with 256 open files; ~250 slow clients used to use them all up. Raise
    the soft limit (the hard one allows it) so the connection cap below is what bites."""
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        target = want if hard == resource.RLIM_INFINITY else min(want, hard)
        if soft < target:
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
    except (ImportError, ValueError, OSError):
        pass


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128     # bursts of new connections (a page load is ~10) used to be reset at 6
    _open = 0
    _open_lock = threading.Lock()

    def process_request(self, request, client_address):
        # Past MAX_CONNECTIONS, close new ones at once instead of starting a thread for each:
        # clients trickling a header line every few seconds could otherwise hold every file
        # handle (QA 2026-11-12).
        with self._open_lock:
            if self._open >= MAX_CONNECTIONS:
                self.shutdown_request(request)
                return
            self._open += 1
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._open_lock:
                self._open -= 1

    def handle_error(self, request, client_address):
        # a viewer closing the page mid-answer is normal; log anything else
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return
        log("server: error answering %s: %r" % (client_address[0], sys.exc_info()[1]))


def main():
    raise_file_limit()
    # `python3 server.py status`: print the live status once and exit (agent-gate.sh `checks`,
    # so a helper agent gets the same verdict as the dashboard's pill without going through the server).
    if sys.argv[1:] == ["status"]:
        print(json.dumps(live_status(int(time.time())), indent=2, ensure_ascii=False))
        return 0
    srv = Server(("127.0.0.1", PORT), Handler)
    threading.Thread(target=_pay_loop, daemon=True).start()
    threading.Thread(target=_live_loop, daemon=True).start()
    log("dashboard server (server.py) started on 127.0.0.1:%d" % PORT)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
