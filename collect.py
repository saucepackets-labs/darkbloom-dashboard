#!/usr/bin/env python3
"""collect.py: the dashboard's collector. Runs every 5 minutes on the Studio (LaunchAgent
<prefix>.darkbloom-dash, through the one-line collect.sh). Python port of collect.sh
(2026-11-12; same files and the same rules).

Each run, in order:
  1. earnings from Darkbloom's API into the job database (the provider token never leaves
     this Mac: it is read here and sent only to api.darkbloom.dev) and balance.json
  2. provider status (`darkbloom status`), Sandbox status, then the helpers agent-sessions
     and changes; one line per run in status.jsonl
  2b. watchdog (restart if no paid jobs, or a model stuck while other Macs serve it) and
      repairs (reload Gemma in the safe order); both stand down while BloomGauge manages
  2b2. model switcher (paused; also stands down for BloomGauge)
  2c. pay audit of recent work and the durable unpaid-jobs record
  2d-2h. leaderboard, homelab side info, goals, insights, advisor
  3. data.json (read by pages and agent-gate.sh), the dashboard's unpaid list, the pages
  last: the watchdog's restart, if one is due, so the page already shows why

Environment: DASH_DIR / DASH_WEB (folders), COLLECT_NOW (clock), WATCHDOG_DRY_RUN=1,
SWITCH_DRY_RUN=1, SWITCH_ENABLED=1, MODEL_STALL_MIN, GEMMA_STALL_MIN, MODEL_BUSY_MIN,
SWITCH_RATIO, SWITCH_DWELL_MIN, SANDBOX_JOBS_TEST. For testing only: COLLECT_REPLAY=dir reads
every outside answer (API calls, darkbloom commands, pmset, boot time) from files in dir
instead; COLLECT_NO_ACTIONS=1 never restarts or reloads anything (logs what it would do);
COLLECT_SKIP_HELPERS=1 skips agent-sessions, changes, insights, advisor and pages.
"""
import datetime
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

import dashlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import settings  # noqa: E402
from dashlib import (DIR, HOME, alt, truthy, g, jround, r1, r3, r4, max_by, group_by, jkey, jsum,  # noqa: E402
                     epoch_iso, local, read_json, read_jsonl, write_json_atomic)
from dashlib import read_usage_history  # noqa: E402
import jobs_db  # noqa: E402

WEB = settings.web_dir()
B = os.path.join(HOME, ".darkbloom/bin/darkbloom")
REPLAY = os.environ.get("COLLECT_REPLAY")
NO_ACTIONS = os.environ.get("COLLECT_NO_ACTIONS") == "1"
SKIP_HELPERS = os.environ.get("COLLECT_SKIP_HELPERS") == "1"
API = "https://api.darkbloom.dev"
GEMMA_ID = "gemma-4-26b-qat-4bit"
P = lambda *n: os.path.join(DIR, *n)
ERR = P("collect.err")


# ---------- outside world (replaceable for tests) ----------
def replay(name):
    try:
        with open(os.path.join(REPLAY, name)) as f:
            return f.read()
    except OSError:
        return None


HTTP_STATUS = {}     # name -> the HTTP error code of its last failed answer (None: no answer at all)


def http_get(url, timeout, name, headers=None):
    """Body of a GET, or None on any failure (like `curl -s`)."""
    if REPLAY:
        return replay(name)
    try:
        req = urllib.request.Request(url, headers=dict(headers or {}, **{"User-Agent": "studio-dashboard"}))
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:
        HTTP_STATUS[name] = getattr(e, "code", None)
        return None


def run_out(args, name):
    """stdout of a command (stderr dropped), trailing newlines stripped like $(...)."""
    if REPLAY:
        out = replay(name)
        return (out or "").rstrip("\n")
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=120).stdout.rstrip("\n")
    except Exception:
        return ""


def earnings_state(prev, ok, problem, now):
    """When pay data last arrived and why it isn't arriving now, for pipeline-health.json. A failed
    fetch used to show as $0.00 with nothing said (audit, 2026-12-23)."""
    if ok:
        return {"ok_at": now, "problem": None}
    last = g(prev, "ok_at")
    good = isinstance(last, (int, float)) and not isinstance(last, bool)
    return {"ok_at": last if good else now, "problem": problem or "no usable answer"}


def earnings_problem(body, ans):
    """Why the earnings answer can't be used: "refused" needs the owner, the rest is Darkbloom's side."""
    if body is None:
        code = HTTP_STATUS.get("earnings.json")
        if code in (401, 403):
            return "refused"
        return "Darkbloom answered HTTP %s" % code if code else "Darkbloom didn't answer"
    return "Darkbloom's answer has changed or is incomplete"


def earnings_answer():
    try:
        with open(os.path.join(HOME, ".darkbloom/auth_token")) as f:
            token = f.read().strip()
    except OSError:
        token = ""
    return http_get(API + "/v1/provider/account-earnings?limit=1000", 30, "earnings.json",
                    {"Authorization": "Bearer " + token})


def boot_time():
    out = run_out(["sysctl", "-n", "kern.boottime"], "boottime.txt")
    m = re.search(r"\{ sec = ([0-9]+)", out)
    return int(m.group(1)) if m else None


def pid_alive(path):
    try:
        pid = int(open(path).read().strip())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def spawn(args, why):
    """Start a long job in its own session so it outlives this run (was `nohup ... &`)."""
    if NO_ACTIONS:
        print("would run: %s (%s)" % (" ".join(args), why))
        return
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def helper(args):
    """Run a helper the way collect.sh did (`... 2>>collect.err || true`)."""
    if SKIP_HELPERS:
        return
    with open(ERR, "a") as err:
        subprocess.run(args, stdout=subprocess.DEVNULL, stderr=err)


# ---------- small file helpers ----------
def text(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def tail_lines(path, n):
    return text(path).splitlines()[-n:]


def append_line(path, obj):
    with open(path, "a") as f:
        f.write(json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n")


def keep_last(path, n, limit=None):
    """`tail -n n file > file.new && mv` (only when longer than limit, if given)."""
    lines = text(path).splitlines()
    if limit is not None and len(lines) <= limit:
        return
    with open(path + ".new", "w") as f:
        f.write("".join(l + "\n" for l in lines[-n:]))
    os.replace(path + ".new", path)


def _read_pid(lock):
    try:
        with open(os.path.join(lock, "pid")) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def dict_lines(lines):
    """JSON objects from JSON-lines text; a garbled or non-object line is skipped (one used to
    stop every run until it scrolled out of the last 600 lines, ~50 hours)."""
    out = []
    for l in lines:
        try:
            v = json.loads(l)
        except ValueError:
            continue
        if isinstance(v, dict) and isinstance(v.get("t"), (int, float)):
            out.append(v)
    return out


def _err(msg):
    try:
        with open(ERR, "a") as f:
            f.write("collect.py: %s\n" % msg)
    except OSError:
        pass


def load_state(path, default, kind):
    """A file we keep and must never lose: (value, ok). Missing or empty: the default (written).
    Unreadable, half-written or the wrong shape: the default *not* written, ok False, so the
    caller leaves the file alone (it used to be replaced with an empty one, losing e.g. the
    unpaid-jobs record; QA 2026-11-12)."""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        _write_text(path, json.dumps(default) + "\n")
        return default, True
    try:
        with open(path) as f:
            v = json.load(f)
    except (OSError, ValueError) as e:
        _err("%s unreadable, left as it is: %s" % (os.path.basename(path), e))
        return default, False
    if not isinstance(v, kind):
        _err("%s has the wrong shape, left as it is" % os.path.basename(path))
        return default, False
    return v, True


def last_t(path):
    """`tail -n 1 file | jq -r '.t // 0'`."""
    rows = dict_lines(tail_lines(path, 5))
    return rows[-1]["t"] if rows else 0


def jtext(x):
    """A number the way `jq -r` prints it."""
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def status_line(st, key):
    for l in st.splitlines():
        if l.startswith(key + ": "):
            return l[len(key) + 2:]
    return ""


def warm_list(warm):
    return [] if warm in ("", "none loaded") else warm.split(", ")


def warm_streak_start(r, m):
    """Index into the newest-first status list where model m was last not warm (its streak start)."""
    ks = [i for i, x in enumerate(r) if m not in (x.get("warm") or [])]
    return min(ks) if ks else len(r)


# ---------- the run ----------
def main():
    os.makedirs(DIR, exist_ok=True)
    # One run at a time: two overlapping runs rewrite the same .new files and can wipe the
    # unpaid-jobs record (2026-11-04). A lock older than 15 minutes is from a run that died.
    lock = P(".collect.lock")
    try:
        os.mkdir(lock)
    except FileExistsError:
        # A run that was killed leaves its lock behind: take it over when its process is gone
        # (or after an hour whatever), never from a run that is still going. (QA 2026-11-12)
        holder = _read_pid(lock)
        try:
            alive = holder is not None and (os.kill(holder, 0) is None)
        except OSError:
            alive = False
        try:
            age = time.time() - os.stat(lock).st_mtime
        except OSError:
            age = 0
        if (holder is not None and not alive) or (holder is None and age > 15 * 60) or age > 3600:
            shutil.rmtree(lock, ignore_errors=True)
            try:
                os.mkdir(lock)
            except OSError:
                return 0
        else:
            return 0
    with open(os.path.join(lock, "pid"), "w") as f:
        f.write(str(os.getpid()))
    try:
        return run()
    finally:
        if _read_pid(lock) == os.getpid():
            shutil.rmtree(lock, ignore_errors=True)


def ours_counted(con):
    """(jobs, micro-dollars) in our history, counted the way Darkbloom's own totals are."""
    return (con.execute("SELECT COUNT(*) FROM jobs WHERE model != 'base_reward'").fetchone()[0],
            con.execute("SELECT COALESCE(SUM(amount_micro_usd), 0) FROM jobs").fetchone()[0])


def pay_before_install(ph, totals, now):
    """(new install?, what the account was paid before it). A new install only gets the newest 1,000
    jobs, so older pay isn't "missed": it's noted once, at the first good answer. An install from
    before this note existed has a pipeline-health.json without it, and is left as it was."""
    new = not ph or ph.get("new_install") is True
    before = ph.get("before_install") if isinstance(ph.get("before_install"), dict) else None
    if new and before is None and totals:
        try:
            con = jobs_db.connect()
            try:
                n, micro = ours_counted(con)
            finally:
                con.close()
            before = {"at": now, "jobs": max(totals["count"] - n, 0), "micro_usd": max(totals["micro_usd"] - micro, 0)}
        except Exception as e:
            _err("pay before the install: %r" % e)
    return new, before


def run():
    now = int(os.environ.get("COLLECT_NOW") or time.time())
    STATUS = P("status.jsonl")

    # 1. Earnings (the provider token only ever stays on this Mac)
    earn_ok, earn_problem = False, None
    api_totals = None
    body = earnings_answer()
    try:
        ans = json.loads(body) if body else None
    except ValueError:
        ans = None
    if isinstance(ans, dict) and isinstance(ans.get("earnings"), list):
        div = lambda k: ans[k] / 1e6 if isinstance(ans.get(k), (int, float)) else None
        write_json_atomic(P("balance.json"), {"balance_usd": div("available_balance_micro_usd"),
                                              "withdrawable_usd": div("withdrawable_balance_micro_usd")}, pretty=True)
        # Job history in SQLite (jobs_db.py). jobs.json is no longer written (2026-11-12).
        try:
            con = jobs_db.connect()
            res = jobs_db.import_rows(con, ans["earnings"])
            con.close()
            if res.get("skipped"):
                _err("earnings: skipped %d row(s) that didn't look right" % res["skipped"])
            earn_ok = True
        except Exception as e:
            earn_problem = "the job database couldn't be written (%s)" % str(e)[:80]
            _err("job database: %s" % e)
        # Darkbloom's own all-time count and total: the API only lists the newest 1,000 rows
        # (~15-35 min of jobs), so if collecting stops for longer, rows are missed. Comparing
        # totals shows it. (QA 2026-11-12)
        if isinstance(ans.get("count"), int) and isinstance(ans.get("total_micro_usd"), int):
            api_totals = {"count": ans["count"], "micro_usd": ans["total_micro_usd"]}
    else:
        earn_problem = earnings_problem(body, ans)
        _err("earnings: " + earn_problem)
    ph = read_json(P("pipeline-health.json"))
    ph = ph if isinstance(ph, dict) else {}
    earnings = earnings_state(ph.get("earnings"), earn_ok, earn_problem, now)
    new_install, before_install = pay_before_install(ph, api_totals if earn_ok else None, now)
    # saved now, not only at the end, so this run's advisor sees it
    write_json_atomic(P("pipeline-health.json"), dict(ph, earnings=earnings, new_install=new_install, before_install=before_install))

    # 2. Provider status (parsed from `darkbloom status`)
    st = run_out([B, "status"], "status.txt")
    with open(P("status.txt"), "w") as f:
        f.write(st + "\n")
    lines = st.splitlines()
    running = any(l.startswith("Daemon: running") for l in lines)
    eligible = any(l.startswith("Traffic: eligible") for l in lines)
    warm, enabled = status_line(st, "Warm models"), status_line(st, "Enabled model filter")
    # The models on disk, for Control, the gate and our pick (dashlib.downloaded_models; 2026-12-09).
    # Kept as it was when Darkbloom doesn't answer.
    # The cache drive's storage check, which `darkbloom status` stopped printing in 0.10.24; the
    # advisor reads it from here (2026-12-09). Kept as it was when Darkbloom doesn't answer.
    cst = run_out([B, "cache", "status"], "cache-status.txt")
    if cst.strip():
        _write_text(P("cache-status.txt"), cst + "\n")
    on_disk = dashlib.parse_models_list(run_out([B, "models", "list", "--all", "--json"], "models-list.json"))
    if on_disk:
        write_json_atomic(P("models.json"), {"t": now, "models": on_disk})
    sbjson = sandbox_now(lines)
    with open(P("sandbox.json"), "w") as f:
        f.write(json.dumps(sbjson, separators=(",", ":"), ensure_ascii=False) + "\n")
    # Agent sessions: pay, length, and whether they hold the macOS slot (2026-11-09).
    if settings.has_sandbox():
        helper(_helper_cmd("agent_sessions.py", "agent-sessions.sh"))
    # Change log: macOS/Darkbloom/add-on versions, re-enrollment, restarts, Sandbox errors (2026-11-11).
    helper(_helper_cmd("changes.py", "changes.sh"))
    sandbox_jobs = sandbox_jobs_from(sbjson, lines)
    if os.environ.get("SANDBOX_JOBS_TEST"):
        sandbox_jobs = int(os.environ["SANDBOX_JOBS_TEST"])
    mv = re.search(r"^darkbloom ([0-9][0-9.]*)$", st, re.M)
    dbver = mv.group(1) if mv else ""
    # Autopilot's live state ("waiting (...)", later shadow/live). Remember when it last
    # changed so the dashboard can point out the switch.
    ap_line = status_line(st, "Autopilot - Experimental")
    ap_state = ap_line.split()[0] if ap_line.split() else ""
    AP = P("autopilot.json")
    if not text(AP).strip():
        _write_compact(AP, {"state": ap_state, "since": now})
    if not isinstance(read_json(AP), dict):
        _write_compact(AP, {"state": ap_state, "since": now})
    prev_state = g(read_json(AP), "state")
    prev_txt = prev_state if isinstance(prev_state, str) else json.dumps(prev_state)
    if ap_state and prev_txt != ap_state:
        _write_compact(AP, {"state": ap_state, "previous": prev_txt, "since": now})
    mr = re.search(r"^Requests served since the daemon started \([^)]*\): ([0-9]*)", st, re.M)
    reqs = int(mr.group(1)) if mr and mr.group(1) else 0
    therm = None
    for l in run_out(["pmset", "-g", "therm"], "pmset-therm.txt").splitlines():
        mt = re.search(r".*thermal warning level.* ([0-9][0-9]*)", l)
        if mt:
            therm = int(mt.group(1))
            break
    append_line(STATUS, {"t": now, "running": running, "eligible": eligible, "sandbox": sandbox_jobs,
                         "warm": warm_list(warm), "requests": reqs, "thermal_warning": therm})
    keep_last(STATUS, 10080)
    status_hist = dict_lines(tail_lines(STATUS, 600))

    # 2b. Watchdog: if Darkbloom is up and approved but no paid jobs (base rewards don't
    # count) have arrived for STALL_MIN, restart it, at most once per COOLDOWN_MIN. Also per
    # model: a loaded model with no jobs for MODEL_STALL_MIN (GEMMA_STALL_MIN for Gemma;
    # counted from its last job or from when it loaded) while at least MODEL_BUSY_MIN other
    # Macs serve it is stuck. The 18-hour Gemma stall looked like that: other models kept
    # earning, so the all-jobs check never fired. WATCHDOG_DRY_RUN=1 only prints the decision.
    STALL_MIN, COOLDOWN_MIN = 120, 360
    # Handover switch: when ~/darkbloom-dash/manager says "bloomgauge", BloomGauge's Manager
    # runs Darkbloom, and our watchdog restarts, model reloads and switcher stand down (they
    # still report what they see). Delete the file, or write "ours", to take control back.
    MANAGER = settings.manager()     # "off": this Mac only watches (settings.py), so nothing below acts
    BGMODE = _bloomgauge_mode()
    # The models the owner chose (Darkbloom's enabled list). Reloads put back exactly these and
    # nothing else (handover from BloomGauge, 2026-12-09); unreadable means don't reload.
    held = held_models(enabled)
    # Gemma normally gets jobs every few seconds, so 30 quiet minutes means stuck. Other
    # models (Qwen 3.8) come in bursts; give them 3 hours before blaming the Mac.
    MODEL_STALL_MIN = int(os.environ.get("MODEL_STALL_MIN", 180))
    GEMMA_STALL_MIN = int(os.environ.get("GEMMA_STALL_MIN", 30))
    MODEL_BUSY_MIN = int(os.environ.get("MODEL_BUSY_MIN", 5))
    WDLOG = P("watchdog.log")
    open(WDLOG, "a").close()
    stats_txt = http_get(API + "/v1/stats", 30, "stats.json")
    try:
        stats = json.loads(stats_txt) if stats_txt else None
    except ValueError:
        stats = None
    if not (isinstance(stats, dict) and isinstance(stats.get("providers"), list)):
        stats, stats_txt = {"providers": []}, '{"providers": []}\n'
    db_problem = None
    try:
        import macs                      # which Macs are on the account; before anything asks for this Mac's jobs
        macs.refresh(stats, now)
    except Exception as e:
        _err("macs: %r" % e)
    try:
        con = jobs_db.connect(this_mac=True)
        lastby = jobs_db.last(con, by_model=True, upto=now + 300)
        last_job = jobs_db.last(con, no_base_reward=True, upto=now + 300)
    except Exception as e:
        # A damaged database must not freeze the whole dashboard: carry on without it, and say so.
        db_problem = "The job history database can't be read (%s)" % str(e)[:100]
        _err(db_problem)
        con, lastby, last_job = None, {}, None
    r = status_hist[::-1]
    stalled = []
    for mod in (r[0].get("warm") or []) if r else []:
        k = warm_streak_start(r, mod)
        warm_since = r[k - 1]["t"]
        last = alt(lastby.get(mod), 0)
        busy = sum(1 for p in stats["providers"] if isinstance(p, dict) and p.get("current_model") == mod and p.get("status") == "serving")
        idle = math.floor((now - max(last, warm_since)) / 60)
        if idle >= (GEMMA_STALL_MIN if mod.startswith("gemma") else MODEL_STALL_MIN) and busy >= MODEL_BUSY_MIN:
            stalled.append({"model": mod, "idle_min": idle, "busy": busy})
    # Network view per model for the dashboard: Macs offering it, Macs serving it now, and
    # 7-day network earnings per offering Mac per day (a rough demand signal).
    network = _network(stats)
    cap = _capacity(http_get(API + "/v1/models/capacity", 15, "capacity.json"))
    with open(P("stats.json"), "w") as f:     # for advisor.py (exactly what the API sent)
        f.write(stats_txt)
    # Demand history for pattern analysis (demand-patterns.sh): every model's Macs serving,
    # Macs offering it and 7-day pay per Mac, every 5 minutes, kept 35 days.
    NETHIST = P("network-history.jsonl")
    if network:
        # [serving, offering, pay per offering Mac per day] and, from 2026-12-09, Darkbloom's live
        # [running, warm] Macs: the busy share Busy now uses, counted as its 24-hour figure is
        row = {"t": now, "m": {n["model"]: [n["serving"], n["providers"], r3(n["per_mac_day"])] + (_cap_for(cap, n["model"]) or [])
                               for n in network}}
        # Network-wide: Macs connected and Macs authorized for work (2026-11-17, for the
        # "Darkbloom network problem" check; per-model counts didn't move in that night's outage).
        S0 = stats if isinstance(stats, dict) else {}
        vc = S0.get("verification_counts") if isinstance(S0.get("verification_counts"), dict) else {}
        n = [S0.get("active_providers"), vc.get("authorized")]
        if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in n):
            row["n"] = [int(x) for x in n]
        append_line(NETHIST, row)
    if os.path.exists(NETHIST):
        keep_last(NETHIST, 10080)
    last_restart = last_t(WDLOG)
    # No paid job on record (a new install, or the database couldn't be read): not a stall.
    # It used to read as "no paid jobs for 29 million minutes" and restart every 6 hours.
    idle_min = (now - last_job) // 60 if last_job else 0
    if sandbox_jobs > 0:
        stalled = []
    busy_pct = held_busy_pct(network, held)
    wd_why, restart = watchdog_decision(now, MANAGER, sandbox_jobs, running, eligible, earn_ok, idle_min, stalled, last_restart,
                                     STALL_MIN, COOLDOWN_MIN, held_busy_pct=busy_pct, held_known=bool(held))
    # What our watchdog would do if it managed (a dry run beside BloomGauge, for the hand-over).
    if_ours_why, if_ours_restart = watchdog_decision(now, "ours", sandbox_jobs, running, eligible, earn_ok, idle_min, stalled,
                                                     last_restart, STALL_MIN, COOLDOWN_MIN, held_busy_pct=busy_pct,
                                                     held_known=bool(held))
    if os.environ.get("WATCHDOG_DRY_RUN") == "1":
        print("watchdog: " + wd_why)
        restart = False
    if restart:
        append_line(WDLOG, {"t": now, "reason": wd_why})
        keep_last(WDLOG, 200)

    # Repairs a restart can't be trusted with (a restart may load the second model first and
    # crowd out Gemma): if Gemma has been missing for the last 3 checks (~10 min), or Darkbloom is stuck
    # refusing work after a switch that didn't finish, reload the models in the safe order with
    # load-models.sh. At most once per REPAIR_COOLDOWN_MIN.
    REPAIR_COOLDOWN_MIN = 30
    REPAIRLOG = P("repair.log")
    open(REPAIRLOG, "a").close()
    last_repair = last_t(REPAIRLOG)
    last3 = dict_lines(tail_lines(STATUS, 3))
    switching = os.path.exists(P("switch.lock")) and pid_alive(P("switch.lock"))
    not_serving = refusing_work(lines)
    repair_why = repair_decision(MANAGER, sandbox_jobs, switching, running, not_serving, held, last3)
    if_ours_repair = repair_decision("ours", sandbox_jobs, switching, running, not_serving, held, last3)
    if repair_why and not restart:
        if (now - last_repair) // 60 < REPAIR_COOLDOWN_MIN:
            print("watchdog: %s, but a reload already ran within %d min" % (repair_why, REPAIR_COOLDOWN_MIN))
        elif os.environ.get("WATCHDOG_DRY_RUN") == "1":
            print("watchdog: would reload %s: %s" % (", ".join(held), repair_why))
        else:
            append_line(REPAIRLOG, {"t": now, "reason": repair_why})
            keep_last(REPAIRLOG, 200)
            spawn([P("load-models.sh"), "repair: " + repair_why] + held, "repair")

    # 2b2. Model switcher (replaces Darkbloom's Autopilot, which blocks `darkbloom switch`).
    # Gemma always stays loaded; the second slot goes to whichever candidate pays best across
    # the network (7-day earnings per offering Mac, averaged over the last hour of checks). It
    # switches only for a clear win: SWITCH_RATIO x the current model, after SWITCH_DWELL_MIN
    # on it, at most SWITCH_MAX_PER_DAY times a day. Switching unloads the old model first,
    # then loads the new one, so models never overlap in memory (the 2026-11-03 crash happened
    # that way). SWITCH_DRY_RUN=1 only logs what it would do.
    # Nemotron 3.5 Super was dropped 2026-11-16.
    CANDIDATES = ["EigenLabs/Qwen3.8-27B-4bit-mtp"]
    SWITCH_RATIO = float(os.environ.get("SWITCH_RATIO", 1.5))
    SWITCH_DWELL_MIN = float(os.environ.get("SWITCH_DWELL_MIN", 120))
    SWITCH_MAX_PER_DAY = 4
    SWLOG = os.environ.get("SWLOG", P("switcher.log"))
    SWSCORES = os.environ.get("SWSCORES", P("switcher-scores.jsonl"))
    open(SWLOG, "a").close(); open(SWSCORES, "a").close()
    append_line(SWSCORES, {"t": now, "scores": {n["model"]: n["per_mac_day"] for n in (network or []) if n["model"] in CANDIDATES}})
    keep_last(SWSCORES, 12)
    sw = _switcher(now, warm, CANDIDATES, SWITCH_RATIO, SWITCH_DWELL_MIN, SWITCH_MAX_PER_DAY,
                   read_jsonl(SWSCORES), read_jsonl(SWLOG), status_hist)
    # Off switch (2026-11-03): paused while deciding between one model and two.
    if os.environ.get("SWITCH_ENABLED", "0") != "1" and sw["action"] == "switch":
        sw.update(action="hold", why="switcher paused (would: %s)" % sw["why"])
    if MANAGER == "bloomgauge":
        sw.update(action="hold", why="standing down: BloomGauge picks the models")
    elif MANAGER != "ours":
        sw.update(action="hold", why="off: this Mac is only watched")
    if sw["action"] == "switch":
        if not running or not eligible or restart or not earn_ok:
            sw.update(action="hold", why="waiting: Darkbloom not ready or a restart is due")
        elif os.path.exists(P("switch.lock")) and pid_alive(P("switch.lock")):
            sw.update(action="hold", why="a switch is already running")
        else:
            dry = os.environ.get("SWITCH_DRY_RUN") == "1"
            append_line(SWLOG, {"t": now, "from": sw["current"], "to": sw["best"], "reason": sw["why"], "dry": dry})
            keep_last(SWLOG, 200)
            if dry:
                print("switcher (dry run): would switch %s -> %s" % (sw["current"], sw["best"]))
            else:
                # Unload the old model first, then load the new one, in the background.
                spawn([P("load-models.sh"), "switcher: " + sw["why"], GEMMA_ID, sw["best"]], "switch")
    if os.environ.get("SWITCH_DRY_RUN") == "1":
        print("switcher: %s: %s" % (sw["action"], sw["why"]))

    # 2c. Pay audit over RECENT work: every job Darkbloom logged locally (usage-history.json)
    # that finished between AUDIT_GRACE_MIN and AUDIT_GRACE_MIN + AUDIT_WINDOW_MIN ago should
    # have a paid record with the same job_id. Unpaid jobs are "expected" (not a warning) when
    # they finished within DISRUPT_MIN of Darkbloom starting, of a watchdog restart, model
    # reload or switch (incl. BloomGauge's), or inside a quiet window (owner using the Studio).
    # The rest are "unexplained"; only those count toward the warning.
    # window_min is the part actually checked (window_target_min the goal), so the page never
    # claims more than it saw: right after a long gap in collecting, our copy of Darkbloom's
    # history (below) may not reach back the full 2 hours yet. (2026-11-12)
    HIST = os.path.join(HOME, ".darkbloom/usage-history.json")
    AUDIT_WINDOW_MIN, AUDIT_GRACE_MIN, DISRUPT_MIN = 120, 30, 15
    QUIET = P("quiet.json")
    quiet, _ = load_state(QUIET, [], list)
    quiet = [q for q in quiet if isinstance(q, dict) and isinstance(q.get("from"), (int, float)) and isinstance(q.get("to"), (int, float))]
    events = _disruptions(WDLOG, REPAIRLOG, SWLOG, STATUS)
    hist = read_usage_history(HIST)
    # Darkbloom's history keeps only its last 4,096 jobs (~1.4 h), less than the audit's 2.5 h.
    # Keep our own copy in the job database (last SERVED_KEEP_H hours) and audit that, so the
    # whole 2-hour window gets checked. (2026-11-12)
    SERVED_KEEP_H = 6
    if not isinstance(hist, list):
        hist = None
    try:
        if con is not None:
            if hist is not None:
                jobs_db.import_served(con, [j for j in hist if isinstance(j, dict)], keep_since=now - SERVED_KEEP_H * 3600)
            merged = jobs_db.served(con, since=now - SERVED_KEEP_H * 3600)
            if merged:
                hist = merged
    except Exception as e:
        _err("served history: %r" % e)
    if hist is not None:
        hist = [j for j in hist if isinstance(j, dict) and isinstance(j.get("completedAt"), (int, float))]

    def why(j):
        started = j.get("sessionStartedAt")
        if isinstance(started, (int, float)) and (j["completedAt"] - started) < DISRUPT_MIN * 60:
            return "Darkbloom had just started"
        if any(abs(j["completedAt"] - e) <= DISRUPT_MIN * 60 for e in events):
            return "restart, reload or switch"
        if any(q["from"] <= j["completedAt"] <= q["to"] for q in quiet):
            return "own use (quiet window)"
        return None
    # Paid jobs with a job_id in the last 31 days, from SQL (was ~75% of the run's time).
    since, paid_n, paid_total, ids = now, 0, 0, set()
    try:
        if con is not None:
            t0, paid_n, paid_total, ids = jobs_db.paid_summary(con, now - 31 * 86400)
            since = int(t0) if t0 is not None else now
    except Exception as e:
        _err("paid summary: %r" % e)
    # Since Darkbloom 0.10.23 (2026-12-08) the served job's ID is Darkbloom's own hash, not the
    # pay record's UUID, so nothing matched and every job looked unpaid. Also count a job as paid when a pay record has
    # the same model and token counts within 3 s (jobs_db.shape_paid). 7 days covers every entry
    # whose ID can't match; older ones are UUIDs.
    shapes = {}
    try:
        if con is not None:
            shapes = jobs_db.paid_shapes(con, max(since, now - 7 * 86400))
    except Exception as e:
        _err("paid shapes: %r" % e)
    HEX_ID = re.compile(r"^[0-9a-f]{64}$")

    def is_paid(jid, model, t, tin, tout):
        return jid in ids or jobs_db.shape_paid(shapes, model, t, tin, tout)

    def served_paid(j):
        return is_paid(j.get("id"), j.get("model"), j.get("completedAt"), j.get("inputTokens"), j.get("outputTokens"))
    if con is not None:
        con.close()
    if hist is not None and earn_ok:
        try:
            lo = max(since, now - (AUDIT_WINDOW_MIN + AUDIT_GRACE_MIN) * 60)
            oldest = min((j["completedAt"] for j in hist if j.get("completedAt") is not None), default=lo)
            covered = max(0, jround((now - AUDIT_GRACE_MIN * 60 - max(lo, oldest)) / 60))
            # The 0.10.23 update re-saved its recent history under the new IDs, so the same job can
            # be in our copy twice (old ID and new): count each job once.
            seen, h = set(), []
            for j in hist:
                if not lo <= j["completedAt"] <= now - AUDIT_GRACE_MIN * 60:
                    continue
                k = (j.get("model"), round(j["completedAt"], 3), j.get("inputTokens"), j.get("outputTokens"))
                if k not in seen:
                    seen.add(k)
                    h.append(dict(j, why=why(j)))
            miss = [j for j in h if not served_paid(j)]
            u = [j for j in miss if j["why"] is None]
            # Share of ALL checked jobs. Dividing by only the jobs away from a model swap overstated it
            # ~10x once Sandbox jobs made models unload every 10-30 min. (2026-11-19)
            avg = (paid_total / paid_n / 1e6) if paid_n else 0
            exp = [j for j in miss if truthy(j["why"])]
            write_json_atomic(P("audit.json"), {
                "at": now, "window_min": min(covered, AUDIT_WINDOW_MIN), "window_target_min": AUDIT_WINDOW_MIN, "checked": len(h), "missing": len(miss), "expected": len(exp),
                "expected_by_reason": [{"reason": grp[0]["why"], "n": len(grp)} for grp in group_by(exp, lambda j: j["why"])],
                "unexplained": len(u), "unexplained_pct": r1(100 * len(u) / len(h)) if h else 0,
                "missing_usd": r4(len(miss) * avg),
                "missing_by_model": [{"model": grp[0].get("model"), "n": len(grp)} for grp in group_by(miss, lambda j: j.get("model"))]},
                pretty=True)
        except (KeyError, TypeError, ValueError) as e:     # incomplete history: skip this run
            _err("audit skipped: %r" % e)
    if not text(P("audit.json")).strip():
        _write_text(P("audit.json"), "{}\n")
    # Durable unpaid-jobs record (the Studio's own history keeps only its last 4,096 jobs).
    # Every job seen unpaid (30+ min old, after job_id tracking began) is kept with when we
    # first saw it; each run re-checks it against the paid records and marks it if it gets
    # paid late. agent-gate.sh's `unpaid` lists them for reporting to Darkbloom.
    UNPAID = P("unpaid-jobs.json")
    unpaid_old, unpaid_ok = load_state(UNPAID, [], list)
    # (The daily copies in backups/ were stopped 2026-12-09.)
    if hist is not None and earn_ok and unpaid_ok:
        old = [x for x in unpaid_old if isinstance(x, dict)]
        known = set(x.get("id") for x in old)
        new = [{"id": j.get("id"), "model": j.get("model"), "completed_at": math.floor(j["completedAt"]),
                "input_tokens": j.get("inputTokens"), "output_tokens": j.get("outputTokens"), "expected": why(j), "first_seen": now}
               for j in hist if since <= j["completedAt"] <= now - 1800 and not served_paid(j) and j.get("id") not in known]
        out = []
        for x in old + new:
            if x.get("paid_late_at") is None and is_paid(x.get("id"), x.get("model"), x.get("completed_at"),
                                                          x.get("input_tokens"), x.get("output_tokens")):
                if isinstance(x.get("id"), str) and HEX_ID.match(x["id"]) and x.get("id") not in ids:
                    continue     # a new-style ID that was paid all along (recorded by mistake on 2026-12-08): drop it
                x = dict(x, paid_late_at=now)
            ca = x.get("completed_at")
            if not isinstance(ca, (int, float)) or ca >= now - 30 * 86400:     # odd entries are kept, not dropped
                out.append(x)
        write_json_atomic(UNPAID, out, pretty=True)
    # ups.json is written every 30 s by ups-watch.sh (LaunchDaemon, as root).
    if not text(P("ups.json")).strip():
        _write_text(P("ups.json"), "{}\n")

    # 2d. Public leaderboard (accounts, top 50) for the last 24 h and 7 days: keep all 50 (the
    # page shows the top 10 plus any followed account) and the #50 cutoff. Falls back to the
    # last good copy if the fetch fails.
    LB = P("leaderboard.json")
    boards = []
    for w in ("24h", "7d"):
        b = _leaderboard(http_get(API + "/v1/leaderboard?window=" + w, 20, "leaderboard-%s.json" % w), w)
        if b:
            boards.append(b)
    if len(boards) == 2:
        _write_compact(LB, {b["window"]: b for b in boards})
    if not text(LB).strip():
        _write_text(LB, "{}\n")

    # 2e. The backups and helper add-ons (settings.py): the last backup of each kind received, and the
    # helper agent's last visit through the agent gate (~/darkbloom-dash/agent-gate.log).
    bk, hp = settings.addon("backups"), settings.addon("helper")
    homelab = _homelab(bk, tail_lines(bk["log"], 300) if bk else [], hp,
                       [l for l in tail_lines(P("agent-gate.log"), 500) if " [dashboard] " not in l] if hp else [])

    # 2e2. SSD writes: each drive and Darkbloom's processes (diskwrites.py). (2026-11-12)
    disk_writes = None
    if not REPLAY:
        try:
            import diskwrites
            diskwrites.record(now)
            disk_writes = diskwrites.summary(read_jsonl(diskwrites.LOG), now)
        except Exception as e:
            open(ERR, "a").write("collect.py: disk writes: %r\n" % e)

    # 2e3. Was every finished Sandbox job paid? (sandbox_pay.py; audit, 2026-12-23)
    if not REPLAY:
        try:
            import sandbox_pay
            con = jobs_db.connect()
            sandbox_pay.run(now, con)
            con.close()
        except Exception as e:
            open(ERR, "a").write("collect.py: Sandbox pay check: %r\n" % e)

    # 2f. Goals shared by the dashboard and a helper agent (Studio price, power cost, second-Mac price).
    GOALS = P("goals.json")
    goals, _ = load_state(GOALS, dict(settings.GOAL_DEFAULTS), dict)

    # 2g. Insights: expected pay per model, pulse, day replay, scores.
    helper(_helper_cmd("insights.py", "insights.sh"))
    if not text(P("insights.json")).strip():
        _write_text(P("insights.json"), "null\n")
    # 2h. Advisor: Right now, Why not earning?, shadow manager, Macs like mine.
    helper(["python3", P("advisor.py")])
    if not text(P("advisor.json")).strip():
        _write_text(P("advisor.json"), "null\n")

    # 3. data.json for the pages and agent-gate.sh: compact jobs (last 35 days), all-time
    # totals, recent status and everything above.
    cutoff = now - 35 * 86400
    tot = {"usd": 0, "jobs": 0, "first_job": None, "by_model": [], "models": []}
    cj, sb_all, since_sandbox, pay_gap = [], [], None, None
    many, cj_mine = None, None
    jobs_max = g(read_json(P("pipeline-health.json")), "jobs_max")
    jobs_max = jobs_max if isinstance(jobs_max, int) and not isinstance(jobs_max, bool) else 0
    try:
        con = jobs_db.connect()
        tot = jobs_db.totals(con)
        cj = jobs_db.export(con, since=cutoff, compact=True)
        # every Sandbox payment (small), so Sandbox stats don't drift once its history is older
        # than the 35-day job list (QA 2026-11-12); and pay since the first one
        sb_all = jobs_db.export(con, prefix="sandbox:", compact=True)
        try:
            many = macs.current(now, con)
            if many:
                mine = jobs_db.connect(this_mac=True)
                cj_mine = jobs_db.export(mine, since=cutoff, compact=True)
                mine.close()
        except Exception as e:
            _err("macs: %r" % e)
        if sb_all:
            n, micro = jobs_db.sum_since(con, sb_all[0][0])
            since_sandbox = {"since": sb_all[0][0], "jobs": n, "usd": micro / 1e6}
        # Darkbloom's own totals vs ours: a gap means rows were missed (collecting was down
        # longer than the newest 1,000 rows cover). Checked 2026-11-12 against the live API:
        # its `count` leaves out base rewards but `total_micro_usd` includes them, so the two
        # sides are counted differently on purpose.
        if api_totals:
            n_ours, micro_ours = ours_counted(con)
            gap_n = api_totals["count"] - n_ours - (before_install or {}).get("jobs", 0)
            gap_micro = api_totals["micro_usd"] - micro_ours - (before_install or {}).get("micro_usd", 0)
            if gap_n > 0 or gap_micro > 0:
                pay_gap = {"jobs": max(gap_n, 0), "usd": max(gap_micro, 0) / 1e6}
        # a database that holds far fewer jobs than the most it ever held was replaced or lost.
        # The high mark is kept in pipeline-health.json so the warning stays until the history is
        # back (it showed for one run only when compared with the last data.json; QA 2026-11-12).
        # To accept a smaller database on purpose, delete pipeline-health.json.
        jobs_max = max(jobs_max, tot["jobs"])
        if jobs_max > 1000 and tot["jobs"] < 0.9 * jobs_max:
            db_problem = db_problem or "The job history shrank from %d to %d jobs (was the database replaced?)" % (jobs_max, tot["jobs"])
        con.close()
    except Exception as e:
        db_problem = db_problem or "The job history database can't be read (%s)" % str(e)[:100]
        _err(db_problem)
    sl = read_jsonl(SWLOG)
    data = {"updated": now, "earnings_ok": earn_ok,
            "balance": alt(read_json(P("balance.json")), {}),
            "totals": {k: tot[k] for k in ("usd", "jobs", "first_job", "by_model")},
            "models": tot["models"], "jobs": cj, "status": status_hist,
            "watchdog": {"restarts": read_jsonl(WDLOG)[-10:], "stalled": stalled, "repairs": read_jsonl(REPAIRLOG)[-5:],
                         "decision": wd_why,
                         # what ours would do if it managed instead of BloomGauge (dry run)
                         "if_ours": {"why": if_ours_why, "restart": if_ours_restart, "repair": if_ours_repair or None,
                                     "cooldown_ok": (now - last_restart) // 60 >= COOLDOWN_MIN,
                                     "repair_cooldown_ok": (now - last_repair) // 60 >= REPAIR_COOLDOWN_MIN}},
            "audit": read_json(P("audit.json")), "ups": read_json(P("ups.json")), "network": network or [],
            "enabled": None if enabled == "" else enabled.split(", "),
            "autopilot": dict(alt(read_json(AP), {}), detail=ap_line),
            "leaderboard": read_json(LB), "homelab": homelab, "darkbloom_version": dbver, "goals": goals,
            "sandbox": sbjson, "manager": MANAGER, "bloomgauge_mode": None if BGMODE == "" else BGMODE,
            "quiet": [q for q in quiet if q.get("to", 0) > now], "insights": read_json(P("insights.json")),
            "advisor": read_json(P("advisor.json")),
            "switcher": dict(sw, log=[x for x in sl if x.get("dry") is not True][-5:]),
            "disk_writes": disk_writes,
            "sandbox_jobs_all": sb_all, "since_sandbox": since_sandbox,
            "api_totals": api_totals, "pay_gap": pay_gap, "db_problem": db_problem}
    if many:                             # several Macs: each one's pay, and this Mac's own jobs
        data.update(macs=many, jobs_mine=cj_mine)
    write_json_atomic(P("data.json"), data)
    # for the advisor (next run, and the live server): the pipeline's own problems
    write_json_atomic(P("pipeline-health.json"), {"at": now, "db_problem": db_problem, "pay_gap": pay_gap, "jobs_max": jobs_max, "earnings": earnings, "new_install": new_install, "before_install": before_install,
                                                 "unpaid_problem": None if unpaid_ok else "The unpaid-jobs record can't be read, so the Unpaid jobs list is out of date"})
    # The unpaid-jobs list for the dashboard's "Unpaid jobs" card (kept out of data.json; it's large).
    if os.path.isdir(WEB) and unpaid_ok:
        # (left as it was while unpaid-jobs.json is damaged, instead of showing "no unpaid jobs")
        rows = [[x.get("completed_at"), x.get("model"), x.get("input_tokens"), x.get("output_tokens"), x.get("expected"),
                 x.get("paid_late_at"), x.get("id")] for x in (read_json(UNPAID, []) or []) if isinstance(x, dict)]
        write_json_atomic(os.path.join(WEB, "unpaid.json"), sorted(rows, key=lambda r: -(r[0] if isinstance(r[0], (int, float)) else 0)))
    if os.path.isdir(WEB):
        # Pay data: only our own server, which runs as this user, needs to read it.
        if os.stat(WEB).st_mode & 0o077:
            os.chmod(WEB, 0o700)
        # The dashboard's page files (pages.py fetches what it needs, then builds them).
        helper(["python3", P("pages.py")])

    # Restart last, so the page already shows it. Drains in-flight jobs first. Then reload the
    # models in the safe order, since the restart may load them in any order.
    if restart:
        if NO_ACTIONS:
            print("would run: darkbloom restart --timeout 300, then load-models.sh %s" % " ".join(held))
        else:
            with open(P("watchdog.out"), "a") as out:
                subprocess.run([B, "restart", "--timeout", "300"], stdin=subprocess.DEVNULL, stdout=out, stderr=out)
            if held:
                spawn([P("load-models.sh"), "after watchdog restart"] + held, "after restart")
    return 0


# ---------- pieces ----------
def held_busy_pct(network, held):
    """% of the network's Macs offering a held model that are serving it now (the highest, if
    several are held), or None when unknown. Under DEMAND_DIP_PCT, quiet means low demand."""
    pcts = [100 * n["serving"] / n["providers"] for n in (network or [])
            if isinstance(n, dict) and n.get("model") in held and isinstance(n.get("providers"), (int, float)) and n["providers"] > 0]
    return round(max(pcts)) if pcts else None


DEMAND_DIP_PCT = 20   # the same rule advisor.py uses for "demand is low"


def watchdog_decision(now, manager, sandbox_jobs, running, eligible, earn_ok, idle_min, stalled, last_restart,
                      stall_min=120, cooldown_min=360, held_busy_pct=None, held_known=True):
    """The watchdog's call: (why, restart?). Restart when Darkbloom is up and approved but no paid
    jobs came for stall_min, or a loaded model is stuck while other Macs serve it, at most once
    per cooldown_min. Stands down for a Sandbox job and while BloomGauge manages."""
    if sandbox_jobs > 0:
        return "skip: %d Darkbloom Sandbox job(s) running; inference is paused on purpose" % sandbox_jobs, False
    if manager == "bloomgauge":
        return "standing down: BloomGauge manages Darkbloom", False
    if manager != "ours":
        return "off: this Mac is only watched", False
    if not held_known:
        # a restart could leave Darkbloom loading whatever it likes (review, 2026-12-09)
        return "skip: can't tell which models you chose (Darkbloom's enabled list is unreadable)", False
    if not running or not eligible:
        return "skip: not running or not approved (a restart won't fix that)", False
    if not earn_ok:
        return "skip: couldn't read earnings", False
    stall_why = ""
    if idle_min >= stall_min:
        stall_why = "no paid jobs for %d min" % idle_min
    elif stalled:
        stall_why = "; ".join("%s: no jobs for %s min while %s Macs serve it" % (s["model"], s["idle_min"], s["busy"]) for s in stalled)
    if not stall_why:
        return "ok: last paid job %d min ago, no stuck models" % idle_min, False
    if held_busy_pct is not None and held_busy_pct < DEMAND_DIP_PCT:
        # Low demand across the network, not a stuck Mac: a restart can't bring jobs back.
        # Applies to a stalled model too ("5 Macs serving it" can still be under 20%; review 2026-12-09).
        return ("skip: %s, but only %d%% of this model's Macs are busy (low demand; a restart won't help)"
                % (stall_why, held_busy_pct)), False
    if (now - last_restart) // 60 < cooldown_min:
        return "skip: %s, but already restarted within %d min" % (stall_why, cooldown_min), False
    return "restart: " + stall_why, True


SANDBOX_HOLD = "Not serving: held by add-on io.darkbloom.sandbox"


def sandbox_jobs_from(sbjson, lines):
    """Sandbox jobs running for the watchdog and repairs: jobs_running, or 1 for an active
    Sandbox or Darkbloom's hold on model work (that line alone, if `sandbox status` failed)."""
    held = any(l.startswith(SANDBOX_HOLD) for l in lines)
    n = alt(g(sbjson, "jobs_running"), 0) if sbjson is not None else 0
    n = n if isinstance(n, int) and not isinstance(n, bool) else 0
    if n == 0 and (held or (sbjson is not None and truthy(sbjson.get("active")))):
        return 1
    return n


def refusing_work(lines):
    """Darkbloom refusing new work for a reason a reload fixes (not the Sandbox hold)."""
    return any(l.startswith("Not serving:") and not l.startswith(SANDBOX_HOLD) for l in lines)


def held_models(enabled):
    """The models the owner chose to serve, from `darkbloom status`'s "Enabled model filter" line
    (comma-separated ids). [] when it's empty, "none", "auto-select" or doesn't look like ids:
    then nothing is reloaded, rather than guessing (Gemma used to be the guess)."""
    if not isinstance(enabled, str):
        return []
    ids = [x.strip() for x in enabled.replace("\n", ",").split(",") if x.strip()]
    if not ids or any(x in ("none", "none loaded", "auto-select") or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", x) for x in ids):
        return []
    return ids


def repair_decision(manager, sandbox_jobs, switching, running, not_serving, held, last3):
    """Why the held models need reloading (load-models.sh), or "". A restart may load models in
    any order, so these are fixed by a reload, not a restart. held: held_models(); with none
    known there's nothing safe to reload."""
    if sandbox_jobs > 0:
        return ""        # a Sandbox job runs; Darkbloom unloaded its models on purpose
    if manager == "bloomgauge":
        return ""        # BloomGauge loads and switches models now
    if manager != "ours":
        return ""        # only watching (settings.py, addons.control)
    if switching:
        return ""        # a switch is in progress; "Not serving" is expected while it drains
    if not held:
        return ""        # can't tell what the owner chose
    if running and not_serving:
        return "Darkbloom was refusing new work after an unfinished switch"
    if running and len(last3) == 3:
        # Only checks with Darkbloom up and no Sandbox job count: after a job or a restart
        # Darkbloom reloads the model itself for a few minutes (review, 2026-12-09).
        for m in held:
            if all(not x.get("sandbox") and x.get("running") and m not in (x.get("warm") or []) for x in last3):
                return "%s wasn't loaded for 10+ min" % dashlib.short(m)
    return ""


def model_loaded_at():
    """When Darkbloom last loaded a model (it hashes the weights on every load), or None."""
    hashes = run_out(["sh", "-c", 'grep "Weight hash for" "$1" | tail -1', "sh", os.path.join(HOME, ".darkbloom/provider.log")],
                     "weight-hash.txt").splitlines()
    if hashes:
        try:
            return int(datetime.datetime.strptime(hashes[-1][:24], "%Y-%m-%dT%H:%M:%S%z").timestamp())
        except ValueError:
            return None
    return None


def sandbox_now(lines, mloaded=None):
    """sandbox.json: `darkbloom sandbox status --json` plus what it leaves out (the hold on
    model work, an open agent session, when the last job ended, when the model came back).
    lines: `darkbloom status` output lines. mloaded: when the model last loaded, if the caller
    already knows it (the live server caches it). Shared by collect.py and server.py."""
    # Darkbloom Sandbox (paid CI jobs in VMs). While a job runs, inference is paused on purpose
    # (models unloaded), so the watchdog and repairs must leave it alone. Darkbloom holds model
    # work (and unloads the model) as soon as a job is assigned, about 30 s before the job
    # itself starts, so the hold counts as Sandbox being active too.
    sbheld = any(l.startswith("Not serving: held by add-on io.darkbloom.sandbox") for l in lines)
    # Agent sessions (add-on 1.3+) are interactive Sandbox VMs. They log
    # agent_session_worker_started/exited with no timestamps and don't show in jobs_running.
    # ended_at: last regular job_finished. model_loaded_at: Darkbloom hashes the weights on
    # every model load, so the newest hash line is when the model came back. (2026-11-09)
    alog = os.path.join(HOME, "DarkbloomSandbox/agent/agent.log")
    alines = text(alog).splitlines()
    open_sessions = set()
    for l in alines[-400:]:
        for ev, add in (("agent_session_worker_started allocation_id=", True), ("agent_session_worker_exited allocation_id=", False)):
            if ev in l:
                aid = l.rsplit("allocation_id=", 1)[1].split(" ", 1)[0]
                (open_sessions.add if add else open_sessions.discard)(aid)
    sbagent = bool(open_sessions)
    fin = [l for l in alines if '"event":"job_finished"' in l]
    m = re.search(r'.*"at":([0-9]*)', fin[-1]) if fin else None
    sbended = int(m.group(1)) if m and m.group(1) else None
    # provider.log is ~150 MB: let grep find the newest line
    if mloaded is None:
        mloaded = model_loaded_at()
    try:
        raw = json.loads(run_out([B, "sandbox", "status", "--json"], "sandbox-status.json") or "x")
    except ValueError:
        raw = None
    sbjson = None
    if isinstance(raw, dict):
        sbjson = {k: raw.get(k) for k in ("state", "jobs_running", "accepting", "version", "slots", "host_id", "detail")}
        # a count that isn't a whole number ("1" as text) used to stop the run
        jr = raw.get("jobs_running")
        jr = jr if isinstance(jr, int) and not isinstance(jr, bool) else int(jr) if isinstance(jr, str) and jr.isdigit() else 0
        sbjson["jobs_running"] = jr
        if not isinstance(sbjson.get("state"), (str, type(None))):
            sbjson["state"] = str(sbjson["state"])
        sbjson.update(held=sbheld, agent_session=sbagent, ended_at=sbended, model_loaded_at=mloaded,
                      active=(jr > 0 or raw.get("state") == "running" or sbheld or sbagent))
    return sbjson


def _helper_cmd(py, sh):
    """The Python port of a helper when it's deployed, else the old script."""
    return ["python3", P(py)] if os.path.exists(P(py)) else ["/bin/bash", P(sh)]


def _write_text(path, s):
    with open(path + ".new", "w") as f:
        f.write(s)
    os.replace(path + ".new", path)


def _write_compact(path, obj):
    _write_text(path, json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n")


def _bloomgauge_mode():
    """BloomGauge's own Manager mode (best = Manager, manual, ...), or "" when it isn't running."""
    if REPLAY:
        return (replay("bgmode.txt") or "").strip()
    import advisor
    running, mode, _ = advisor.bloomgauge()
    return mode if running else ""


def _capacity(txt):
    """Darkbloom's live capacity feed (/v1/models/capacity) as {id: [running, warm]} Macs, the
    counts its own 24-hour busy share uses. Anything unreadable is left out (2026-12-09)."""
    try:
        d = json.loads(txt) if txt else None
    except ValueError:
        return {}
    ms = d.get("models") if isinstance(d, dict) else None
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    return {m["id"]: [m["running_providers"], m["warm_providers"]] for m in (ms if isinstance(ms, list) else [])
            if isinstance(m, dict) and isinstance(m.get("id"), str) and num(m.get("running_providers")) and num(m.get("warm_providers"))}


def _cap_for(cap, model):
    """[running, warm] for a stats model id: its own entry, else the variant with the most warm Macs
    (a short id like gemma-4-26b covers gemma-4-26b-qat-4bit), as pages.py matches them."""
    if model in cap:
        return cap[model]
    vs = [v for k, v in cap.items() if k.startswith(model + "-")]
    return max(vs, key=lambda v: v[1]) if vs else None


def _network(stats):
    """Per model: Macs offering it, serving it now, 7-day pay per Mac per day. Entries that aren't
    objects, or counts that aren't numbers, are skipped or read as 0 (a text count once went into
    network-history.jsonl and stopped insights for 15 days; QA 2026-11-12)."""
    try:
        em = g(stats, "model_earnings", "models")
        earn = {}
        for m in em if isinstance(em, list) else []:
            try:
                earn[m["id"]] = float(m["earnings_micro_usd"])
            except (TypeError, KeyError, ValueError):
                continue
        serving = {}
        provs = [p for p in stats.get("providers") or [] if isinstance(p, dict) and p.get("status") == "serving"]
        for grp in group_by(provs, lambda p: p.get("current_model") if isinstance(p.get("current_model"), str) else None):
            serving[alt(grp[0].get("current_model"), "")] = len(grp)
        out = []
        for m in [m for m in alt(stats.get("models"), []) if isinstance(m, dict) and isinstance(m.get("id"), str)]:
            prov = m.get("providers")
            prov = prov if isinstance(prov, (int, float)) and not isinstance(prov, bool) else 0
            out.append({"model": m.get("id"), "providers": prov, "serving": alt(serving.get(m.get("id")), 0),
                        "per_mac_day": (alt(earn.get(m.get("id")), 0) / 1e6 / 7 / prov) if isinstance(prov, (int, float)) and prov > 0 else 0})
        return out
    except (TypeError, KeyError, ValueError, AttributeError):
        return None


def _switcher(now, warm, cands, ratio, dwell, maxday, scores, log, status_hist):
    w = warm_list(warm)
    cur = next((c for c in cands if c in w), "")
    avg = {}
    for c in cands:
        xs = [g(s, "scores", c) for s in scores]
        xs = [x for x in xs if truthy(x)]
        avg[c] = sum(xs) / len(xs) if xs else 0
    best = max_by(cands, lambda c: avg[c])
    real = [x for x in log if x.get("dry") is not True]
    last = real[-1] if real else None
    r = status_hist[::-1]
    if cur == "":
        loaded_min = 0
    else:
        k = warm_streak_start(r, cur)
        loaded_min = math.floor((now - r[k - 1]["t"]) / 60)
    today = sum(1 for x in real if x.get("t", 0) >= now - 86400)
    sw = {"current": cur, "best": best, "scores": avg, "loaded_min": loaded_min, "switches_24h": today, "last": last}
    n = lambda x: jtext(x)
    if cur == best:
        sw.update(action="hold", why="%s is already the best" % best)
    elif cur == "":
        sw.update(action="switch", why="no second model loaded")
    elif loaded_min < dwell:
        sw.update(action="hold", why="%s loaded %s min; minimum is %s" % (cur, n(loaded_min), n(dwell)))
    elif today >= maxday:
        sw.update(action="hold", why="already switched %d times in 24 h" % today)
    elif avg[best] < ratio * avg[cur]:
        sw.update(action="hold", why="%s isn't %sx better than %s" % (best, n(ratio), cur))
    else:
        sw.update(action="switch", why="%s pays %s/Mac/day vs %s %s" % (best, n(jround(avg[best] * 100) / 100), cur, n(jround(avg[cur] * 100) / 100)))
    return sw


def _disruptions(wdlog, repairlog, swlog, status):
    """Times of restarts, reloads, switches, model changes and the last boot (for the audit)."""
    vals = []
    for path, real_only in ((wdlog, False), (repairlog, False), (swlog, True)):
        for x in read_jsonl(path):
            if real_only and x.get("dry") is True:
                continue
            vals.append(jtext(x.get("t")) if x.get("t") is not None else "null")
    for path in (P("agent-switches.log"), P("agent-restart.t")):
        vals += text(path).splitlines()
    # any change in the loaded models (also catches switches by BloomGauge or by hand)
    st = read_jsonl(status)
    for i in range(1, len(st)):
        if sorted(alt(st[i].get("warm"), [])) != sorted(alt(st[i - 1].get("warm"), [])):
            if isinstance(st[i].get("t"), int) and not isinstance(st[i].get("t"), bool):
                vals.append(str(st[i]["t"]))
    bt = boot_time()
    if bt is not None:
        vals.append(str(bt))
    return [int(v) for v in vals if re.match(r"^[0-9]+$", v)]


def _leaderboard(body, w):
    try:
        d = json.loads(body) if body else None
        if not isinstance(d, dict) or not isinstance(d.get("entries"), list):
            return None
        e = [x for x in d["entries"] if isinstance(x, dict)]
        if not e:
            return None
        return {"window": w, "updated_at": d.get("updated_at"),
                "top": [{"rank": x.get("rank"), "name": x.get("pseudonym"), "usd": x["earnings_micro_usd"] / 1e6,
                         "work": x["work_earnings_micro_usd"] / 1e6, "reward": x["reward_earnings_micro_usd"] / 1e6} for x in e],
                "cutoff": {"rank": e[-1].get("rank"), "usd": e[-1]["earnings_micro_usd"] / 1e6}}
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        return None


def _homelab(backups, rx_lines, helper, gate_lines):
    """The backups and helper add-ons' rows for System; {} parts when an add-on is off."""
    rx = re.compile(r"^(?P<at>\S+ \S+) received (?P<file>\S+) +(?P<size>\S+)")

    def last_rx(prefix):
        caps = [m.groupdict() for m in (rx.search(l) for l in rx_lines if " received " + prefix in l) if m]
        return caps[-1] if caps else {}
    a = [m.groupdict() for m in (re.match(r"^(?P<at>\S+ \S+) (?P<what>.*)$", l) for l in gate_lines if l) if m]
    today = local("%Y-%m-%d", time.time())
    return {"backups": [dict({"name": b["name"]}, **last_rx(b["prefix"])) for b in backups["items"]] if backups else [],
            "helper": {"name": helper["name"], "last": a[-1] if a else None, "today": sum(1 for x in a if x["at"][:10] == today),
                       "refused_today": sum(1 for x in a if x["at"][:10] == today and x["what"].startswith("refused"))} if helper else None}


if __name__ == "__main__":
    sys.exit(main())
